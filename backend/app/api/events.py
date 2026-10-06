"""Events, workflow, media, notifications and track labels (docs/api.md section 7)."""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_, select, update

from cctv_contracts.enums import EventStatus, can_transition
from cctv_contracts.rules import METRICS

from app.auth.permissions import Perm
from app.errors import AppError, BadRequest, InvalidTransition, NotFound
from app.models import AlertDelivery, Camera, Event, EventComment, EventHistory, Notification, TrackLabel, Zone, utcnow
from app.schemas.common import Page, SignedUrl
from app.schemas.events import (
    CommentIn,
    EventCommentOut,
    EventDetail,
    EventOut,
    EventStats,
    NotificationOut,
    TrackLabelIn,
    TrackLabelOut,
    TransitionIn,
)
from app.schemas.common import CountOut
from app.services import audit, dataset
from app.services.analytics_service import alert_latency_p95
from app.services.realtime import push_events
from app.services.storage import ObjectNotFound
from app.services.views import delivery_view, event_name_maps, event_view, event_views

from .deps import CtxDep, LocaleDep, PrincipalDep, SessionDep, csv_uuids, csv_values, decode_cursor, encode_cursor, load_store, resolve_range

router = APIRouter(tags=["events"])

STATUSES = [s.value for s in EventStatus]


def _like(value: str) -> str:
    return "%" + re.sub(r"([%_\\])", r"\\\1", value.lower()) + "%"


def _types_matching(q: str) -> list[str]:
    ql = q.lower()
    return [m.key.value for m in METRICS.values() if ql in m.label_en.lower() or ql in m.label_id.lower()]


async def get_event(session: SessionDep, principal: PrincipalDep, event_id: uuid.UUID, *perms: str) -> Event:
    ev = await session.get(Event, event_id)
    if ev is None:
        raise NotFound("event not found")
    await load_store(session, principal, ev.store_id, *perms)
    return ev


@router.get("/events", response_model=Page[EventOut])
async def list_events(
    locale: LocaleDep,
    session: SessionDep,
    principal: PrincipalDep,
    store_ids: str | None = None,
    camera_id: uuid.UUID | None = None,
    zone_id: uuid.UUID | None = None,
    type: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    q: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
) -> dict[str, Any]:
    stores = principal.filter_stores(csv_uuids(store_ids, "store_ids"), Perm.EVENTS_VIEW)
    if not stores:
        return {"items": [], "next_cursor": None}
    start, end = resolve_range(from_, to)
    stmt = select(Event).where(Event.store_id.in_(stores), Event.triggered_at >= start, Event.triggered_at < end)
    if camera_id:
        stmt = stmt.where(Event.camera_id == camera_id)
    if zone_id:
        stmt = stmt.where(Event.zone_id == zone_id)
    if types := csv_values(type):
        stmt = stmt.where(Event.type.in_(types))
    if sev := csv_values(severity):
        stmt = stmt.where(Event.severity.in_(sev))
    if sts := csv_values(status):
        bad = [s for s in sts if s not in STATUSES]
        if bad:
            raise BadRequest(f"unknown status: {', '.join(bad)}")
        stmt = stmt.where(Event.status.in_(sts))
    if q and q.strip():
        pattern = _like(q.strip())
        stmt = stmt.outerjoin(Zone, Zone.id == Event.zone_id).outerjoin(Camera, Camera.id == Event.camera_id)
        conds = [
            func.lower(Zone.name).like(pattern, escape="\\"),
            func.lower(Camera.name).like(pattern, escape="\\"),
            func.lower(Event.rule_name).like(pattern, escape="\\"),
            func.lower(Event.type).like(pattern, escape="\\"),
        ]
        matching = _types_matching(q.strip())
        if matching:
            conds.append(Event.type.in_(matching))
        stmt = stmt.where(or_(*conds))
    if (cur := decode_cursor(cursor)) is not None:
        ts, last_id = cur
        stmt = stmt.where(or_(Event.triggered_at < ts, and_(Event.triggered_at == ts, Event.id < last_id)))
    rows = list((await session.execute(stmt.order_by(Event.triggered_at.desc(), Event.id.desc()).limit(limit + 1))).scalars())
    next_cursor = encode_cursor(rows[limit - 1].triggered_at, rows[limit - 1].id) if len(rows) > limit else None
    return {"items": await event_views(session, rows[:limit], locale), "next_cursor": next_cursor}


@router.get("/events/stats", response_model=EventStats)
async def event_stats(
    session: SessionDep,
    principal: PrincipalDep,
    store_ids: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
) -> dict[str, Any]:
    stores = principal.filter_stores(csv_uuids(store_ids, "store_ids"), Perm.EVENTS_VIEW)
    start, end = resolve_range(from_, to)
    empty = {"total": 0, "by_status": {s: 0 for s in STATUSES}, "by_type": {}, "by_severity": {}, "reviewed": 0, "false_positives": 0, "precision": None, "mean_ack_seconds": None, "alert_latency_p95_ms": None}
    if not stores:
        return empty
    rows = (
        await session.execute(
            select(Event.status, Event.type, Event.severity, func.count())
            .where(Event.store_id.in_(stores), Event.triggered_at >= start, Event.triggered_at < end)
            .group_by(Event.status, Event.type, Event.severity)
        )
    ).all()
    by_status = {s: 0 for s in STATUSES}
    by_type: dict[str, int] = {}
    by_sev: dict[str, int] = {}
    for st, t, sev, n in rows:
        by_status[st] = by_status.get(st, 0) + int(n)
        by_type[t] = by_type.get(t, 0) + int(n)
        by_sev[sev] = by_sev.get(sev, 0) + int(n)
    acks = (
        await session.execute(
            select(Event.triggered_at, Event.acknowledged_at).where(
                Event.store_id.in_(stores), Event.triggered_at >= start, Event.triggered_at < end, Event.acknowledged_at.is_not(None)
            )
        )
    ).all()
    ack_secs = [max(0.0, (a - t).total_seconds()) for t, a in acks]
    resolved, fp = by_status.get("resolved", 0), by_status.get("false_positive", 0)
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "by_type": by_type,
        "by_severity": by_sev,
        "reviewed": resolved + fp,
        "false_positives": fp,
        "precision": round(resolved / (resolved + fp), 4) if resolved + fp else None,
        "mean_ack_seconds": round(sum(ack_secs) / len(ack_secs), 1) if ack_secs else None,
        "alert_latency_p95_ms": await alert_latency_p95(session, stores, start, end),
    }


async def event_detail(session: SessionDep, ev: Event, locale: str) -> dict[str, Any]:
    maps = await event_name_maps(session, [ev])
    comments = (await session.execute(select(EventComment).where(EventComment.event_id == ev.id).order_by(EventComment.created_at))).scalars()
    deliveries = (await session.execute(select(AlertDelivery).where(AlertDelivery.event_id == ev.id).order_by(AlertDelivery.created_at))).scalars()
    history = (await session.execute(select(EventHistory).where(EventHistory.event_id == ev.id).order_by(EventHistory.at))).scalars()
    return {
        **event_view(ev, maps, locale),
        "comments": [
            {"id": c.id, "event_id": c.event_id, "user_id": c.user_id, "user_name": c.user_name, "body": c.body, "created_at": c.created_at}
            for c in comments
            if c.user_id is not None
        ],
        "alerts": [delivery_view(d) for d in deliveries],
        "history": [
            {"at": h.at, "user_name": h.user_name, "from_status": h.from_status, "to_status": h.to_status, "note": h.note} for h in history
        ],
    }


@router.get("/events/{event_id}", response_model=EventDetail)
async def read_event(event_id: uuid.UUID, locale: LocaleDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ev = await get_event(session, principal, event_id, Perm.EVENTS_VIEW)
    return await event_detail(session, ev, locale)


@router.post("/events/{event_id}/transition", response_model=EventOut)
async def transition(event_id: uuid.UUID, body: TransitionIn, request: Request, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ev = await get_event(session, principal, event_id, Perm.EVENTS_MANAGE)
    current = EventStatus(ev.status)
    target = EventStatus(body.to)
    if not can_transition(current, target):
        raise InvalidTransition(f"cannot change status from {current.value} to {target.value}", details={"from": current.value, "to": target.value})
    now = utcnow()
    who = principal.display_name
    if target is EventStatus.ACKNOWLEDGED:
        if ev.acknowledged_at is None:
            ev.acknowledged_at, ev.acknowledged_by = now, who
        if current in (EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE):
            ev.resolved_at = ev.resolved_by = ev.false_positive_reason = None
    elif target in (EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE):
        ev.resolved_at, ev.resolved_by = now, who
        if ev.acknowledged_at is None:
            ev.acknowledged_at, ev.acknowledged_by = now, who
        if target is EventStatus.FALSE_POSITIVE:
            ev.false_positive_reason = (body.false_positive_reason or body.comment or "").strip() or None
    ev.status = target.value
    ev.updated_at = now
    session.add(EventHistory(id=uuid.uuid4(), event_id=ev.id, at=now, user_id=principal.id, user_name=who, from_status=current.value, to_status=target.value, note=body.comment))
    if body.comment and body.comment.strip():
        session.add(EventComment(id=uuid.uuid4(), event_id=ev.id, user_id=principal.id, user_name=who, body=body.comment.strip(), created_at=now))
        ev.comment_count += 1
    if target is EventStatus.FALSE_POSITIVE:
        await dataset.from_false_positive(ctx, session, ev, principal, ev.false_positive_reason)
    audit.record(session, principal=principal, action="event.transition", resource_type="event", resource_id=ev.id, store_id=ev.store_id, details={"from": current.value, "to": target.value}, request=request)
    await session.commit()
    await push_events(ctx, session, [ev])
    maps = await event_name_maps(session, [ev])
    return event_view(ev, maps, locale)


@router.post("/events/{event_id}/comments", response_model=EventCommentOut, status_code=201)
async def add_comment(event_id: uuid.UUID, body: CommentIn, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ev = await get_event(session, principal, event_id, Perm.EVENTS_MANAGE)
    text = body.body.strip()
    if not text:
        raise BadRequest("the comment must not be empty")
    comment = EventComment(id=uuid.uuid4(), event_id=ev.id, user_id=principal.id, user_name=principal.display_name, body=text, created_at=utcnow())
    session.add(comment)
    await session.execute(update(Event).where(Event.id == ev.id).values(comment_count=Event.comment_count + 1))
    await session.commit()
    return {"id": comment.id, "event_id": ev.id, "user_id": principal.id, "user_name": comment.user_name, "body": comment.body, "created_at": comment.created_at}


MEDIA = {"clip": ("clip_key", "video/mp4", "clip.view", "mp4"), "snapshot": ("snapshot_key", "image/jpeg", "snapshot.view", "jpg")}


@router.get("/events/{event_id}/media/{kind}", response_model=SignedUrl)
async def media_url(event_id: uuid.UUID, kind: str, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    if kind not in MEDIA:
        raise NotFound("unknown media kind")
    ev = await get_event(session, principal, event_id, Perm.CLIPS_VIEW)
    attr, ctype, action, ext = MEDIA[kind]
    key = getattr(ev, attr)
    if not key:
        raise NotFound(f"the {kind} is not available")
    token, tok = ctx.media.issue(key, content_type=ctype, uid=str(principal.id), purpose=kind, filename=f"event-{ev.id}-{kind}.{ext}")
    audit.record(session, principal=principal, action=action, resource_type="event", resource_id=ev.id, store_id=ev.store_id, details={"kind": kind}, request=request)
    await session.commit()
    return {"url": ctx.media.url_for(token), "expires_at": tok.expires_at}


@router.post("/events/{event_id}/export", response_model=SignedUrl)
async def export_event(event_id: uuid.UUID, request: Request, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ev = await get_event(session, principal, event_id, Perm.CLIPS_EXPORT)
    buf = io.BytesIO()
    included = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for kind, (attr, _, _, ext) in MEDIA.items():
            key = getattr(ev, attr)
            if not key:
                continue
            try:
                data = await ctx.storage.get(key)
            except ObjectNotFound:
                continue
            zf.writestr(f"{kind}.{ext}", data, compress_type=zipfile.ZIP_STORED)
            included.append(kind)
        detail = EventDetail.model_validate(await event_detail(session, ev, locale)).model_dump(mode="json")
        zf.writestr("event.json", json.dumps(detail, ensure_ascii=False, indent=2))
    key, expires = await dataset.store_export(ctx, session, data=buf.getvalue(), kind="event", org_id=ev.org_id, created_by=principal.user.email)
    token, tok = ctx.media.issue(
        key, content_type="application/zip", ttl_seconds=ctx.settings.media_token_ttl_seconds, uid=str(principal.id), purpose="export", disposition="attachment", filename=f"event-{ev.id}.zip"
    )
    audit.record(session, principal=principal, action="clip.export", resource_type="event", resource_id=ev.id, store_id=ev.store_id, details={"included": included}, request=request)
    await session.commit()
    return {"url": ctx.media.url_for(token), "expires_at": tok.expires_at}


_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


@router.get("/media/stream/{token}", response_class=Response, responses={200: {"content": {"application/octet-stream": {}}}, 206: {"description": "Partial content"}})
async def stream_media(token: str, request: Request, ctx: CtxDep) -> Response:
    tok = ctx.media.verify(token)
    info = await ctx.storage.stat(tok.key)
    if info is None:
        raise NotFound("media not found")
    size = info.size
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=300",
        "Content-Type": tok.content_type,
    }
    if tok.filename:
        headers["Content-Disposition"] = f'{tok.disposition}; filename="{tok.filename}"'
    range_header = request.headers.get("range")
    start, end, status = 0, size - 1, 200
    if range_header:
        m = _RANGE.match(range_header.strip())
        if not m or (not m.group(1) and not m.group(2)):
            raise AppError("invalid Range header", code="range_not_satisfiable", status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        else:
            suffix = int(m.group(2))
            start = max(0, size - suffix)
        end = min(end, size - 1)
        if start > end or start >= size:
            raise AppError("requested range not satisfiable", code="range_not_satisfiable", status_code=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(end - start + 1 if size else 0)
    if size == 0:
        return Response(content=b"", status_code=200, headers=headers)
    return StreamingResponse(ctx.storage.iter_range(tok.key, start, end), status_code=status, headers=headers, media_type=tok.content_type)


# ------------------------------------------------------------------ notifications
def notification_out(n: Notification) -> dict[str, Any]:
    return {"id": n.id, "event_id": n.event_id, "store_id": n.store_id, "title": n.title, "body": n.body, "severity": n.severity, "created_at": n.created_at, "read_at": n.read_at}


@router.get("/notifications", response_model=Page[NotificationOut])
async def list_notifications(
    session: SessionDep, principal: PrincipalDep, unread_only: bool = False, limit: int = Query(50, ge=1, le=200), cursor: str | None = None
) -> dict[str, Any]:
    stmt = select(Notification).where(Notification.user_id == principal.id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    if (cur := decode_cursor(cursor)) is not None:
        ts, last_id = cur
        stmt = stmt.where(or_(Notification.created_at < ts, and_(Notification.created_at == ts, Notification.id < last_id)))
    rows = list((await session.execute(stmt.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1))).scalars())
    next_cursor = encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
    return {"items": [notification_out(n) for n in rows[:limit]], "next_cursor": next_cursor}


@router.get("/notifications/unread-count", response_model=CountOut)
async def unread_count(session: SessionDep, principal: PrincipalDep) -> dict[str, int]:
    n = (await session.execute(select(func.count()).select_from(Notification).where(Notification.user_id == principal.id, Notification.read_at.is_(None)))).scalar_one()
    return {"count": int(n)}


@router.post("/notifications/{notification_id}/read", status_code=204)
async def mark_read(notification_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> Response:
    n = await session.get(Notification, notification_id)
    if n is None or n.user_id != principal.id:
        raise NotFound("notification not found")
    if n.read_at is None:
        n.read_at = utcnow()
        await session.commit()
    return Response(status_code=204)


@router.post("/notifications/read-all", status_code=204)
async def mark_all_read(session: SessionDep, principal: PrincipalDep) -> Response:
    await session.execute(update(Notification).where(Notification.user_id == principal.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    await session.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ track labels (CV-FR-21)
@router.post("/tracks/label", response_model=TrackLabelOut)
async def label_track(body: TrackLabelIn, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    store = await load_store(session, principal, body.store_id, Perm.EVENTS_MANAGE)
    cam = await session.get(Camera, body.camera_id)
    if cam is None or cam.store_id != store.id:
        raise BadRequest("camera_id must reference a camera of the store")
    event = None
    if body.event_id is not None:
        event = await session.get(Event, body.event_id)
        if event is None or event.store_id != store.id:
            raise BadRequest("event_id must reference an event of the store")
    item, applied = await dataset.from_label_correction(
        ctx, session, store=store, camera_id=cam.id, track_id=body.track_id, role=body.role, event=event, principal=principal
    )
    session.add(
        TrackLabel(
            id=uuid.uuid4(),
            store_id=store.id,
            camera_id=cam.id,
            track_id=body.track_id,
            role=body.role,
            event_id=body.event_id,
            user_id=principal.id,
            applied_on_edge=applied,
            dataset_item_id=item.id,
        )
    )
    audit.record(
        session,
        principal=principal,
        action="track.label",
        resource_type="track",
        resource_id=f"{cam.id}:{body.track_id}",
        store_id=store.id,
        details={"role": body.role, "applied_on_edge": applied, "event_id": str(body.event_id) if body.event_id else None},
        request=request,
    )
    await session.commit()
    return {"applied_on_edge": applied, "dataset_item_id": item.id}
