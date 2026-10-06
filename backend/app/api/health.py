"""Health overview (CV-FR-01/05, availability NFR) and the dataset (CV-FR-85)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import and_, or_, select

from app.auth.permissions import Perm
from app.errors import NotFound
from app.models import Camera, DatasetItem, EdgeDevice, Event, IngestedMessage, Store, utcnow
from app.schemas.admin import CameraHealthRow, DatasetExportIn, DatasetItemOut, DatasetItemPatch, HealthOverview
from app.schemas.common import Page
from app.schemas.events import SignedExport
from app.services import audit, dataset
from app.services.analytics.base import percentile
from app.services.analytics_service import alert_latency_p95
from app.services.dashboard import camera_counts
from app.services.views import edge_device_view

from .deps import CtxDep, PrincipalDep, SessionDep, csv_uuids, decode_cursor, encode_cursor, load_store

router = APIRouter(tags=["health"])


async def _health_stores(session: SessionDep, principal: PrincipalDep, store_ids: str | None) -> list[Store]:
    principal.require_any_store(Perm.HEALTH_VIEW)
    ids = principal.filter_stores(csv_uuids(store_ids, "store_ids"), Perm.HEALTH_VIEW)
    if not ids:
        return []
    return list((await session.execute(select(Store).where(Store.id.in_(ids), Store.deleted_at.is_(None)).order_by(Store.name))).scalars())


@router.get("/health/overview", response_model=HealthOverview)
async def overview(session: SessionDep, principal: PrincipalDep, store_ids: str | None = None) -> dict[str, Any]:
    stores = await _health_stores(session, principal, store_ids)
    ids = [s.id for s in stores]
    devices: dict[uuid.UUID, list[EdgeDevice]] = {}
    cams: dict[uuid.UUID, list[Camera]] = {}
    if ids:
        for d in (await session.execute(select(EdgeDevice).where(EdgeDevice.store_id.in_(ids), EdgeDevice.revoked_at.is_(None)))).scalars():
            devices.setdefault(d.store_id, []).append(d)
        for c in (await session.execute(select(Camera).where(Camera.store_id.in_(ids), Camera.deleted_at.is_(None)))).scalars():
            cams.setdefault(c.store_id, []).append(c)
    rows = []
    for s in stores:
        devs = sorted(devices.get(s.id, []), key=lambda d: (d.last_seen_at is None, -(d.last_seen_at.timestamp() if d.last_seen_at else 0)))
        edge = devs[0] if devs else None
        health = (edge.health or {}) if edge else {}
        rows.append(
            {
                "store_id": s.id,
                "store_name": s.name,
                "edge": edge_device_view(edge) if edge else None,
                "cameras": camera_counts(cams.get(s.id, [])),
                "outbox_depth": health.get("outbox_depth") if edge and edge.health else None,
                "outbox_oldest_age_seconds": health.get("outbox_oldest_age_seconds") if edge and edge.health else None,
                "last_seen_at": edge.last_seen_at if edge else None,
            }
        )
    now = utcnow()
    lag = None
    if ids:
        recent = (
            await session.execute(
                select(IngestedMessage.sent_at, IngestedMessage.received_at)
                .where(IngestedMessage.store_id.in_(ids), IngestedMessage.received_at >= now - timedelta(minutes=15), IngestedMessage.sent_at.is_not(None))
                .order_by(IngestedMessage.received_at.desc())
                .limit(500)
            )
        ).all()
        lags = [max(0.0, (r - s).total_seconds()) for s, r in recent]
        p = percentile(lags, 0.5)
        lag = round(p, 2) if p is not None else None
    return {
        "stores": rows,
        "alert_latency_p95_ms": await alert_latency_p95(session, ids, now - timedelta(hours=24), now) if ids else None,
        "ingest_lag_seconds": lag,
    }


@router.get("/health/cameras", response_model=list[CameraHealthRow])
async def cameras(session: SessionDep, principal: PrincipalDep, store_ids: str | None = None) -> list[dict[str, Any]]:
    stores = await _health_stores(session, principal, store_ids)
    names = {s.id: s.name for s in stores}
    if not names:
        return []
    out = []
    for c in (await session.execute(select(Camera).where(Camera.store_id.in_(list(names)), Camera.deleted_at.is_(None)).order_by(Camera.name))).scalars():
        h = c.health or {}
        out.append(
            {
                "camera_id": c.id,
                "camera_name": c.name,
                "store_id": c.store_id,
                "store_name": names[c.store_id],
                "status": c.status if c.enabled else "disabled",
                "input_fps": c.input_fps,
                "analysis_fps": c.analysis_fps_actual,
                "width": c.width,
                "height": c.height,
                "last_frame_at": c.last_frame_at,
                "flags": list(c.health_flags or []),
                "brightness": h.get("brightness"),
                "sharpness": h.get("sharpness"),
                "drift_score": h.get("drift_score"),
                "reconnects": int(h.get("reconnects") or 0),
                "error": h.get("error"),
            }
        )
    return out


# ------------------------------------------------------------------ dataset
@router.get("/dataset/items", response_model=Page[DatasetItemOut], tags=["dataset"])
async def list_items(
    session: SessionDep,
    principal: PrincipalDep,
    status: str | None = None,
    source: str | None = None,
    store_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
) -> dict[str, Any]:
    principal.require_any_store(Perm.DATASET_MANAGE)
    stores = principal.filter_stores([store_id] if store_id else None, Perm.DATASET_MANAGE)
    if store_id is not None and not stores:
        await load_store(session, principal, store_id, Perm.DATASET_MANAGE)
    if not stores:
        return {"items": [], "next_cursor": None}
    stmt = select(DatasetItem).where(DatasetItem.store_id.in_(stores))
    if status:
        stmt = stmt.where(DatasetItem.status == status)
    if source:
        stmt = stmt.where(DatasetItem.source == source)
    if (cur := decode_cursor(cursor)) is not None:
        ts, last_id = cur
        stmt = stmt.where(or_(DatasetItem.created_at < ts, and_(DatasetItem.created_at == ts, DatasetItem.id < last_id)))
    rows = list((await session.execute(stmt.order_by(DatasetItem.created_at.desc(), DatasetItem.id.desc()).limit(limit + 1))).scalars())
    next_cursor = encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
    return {"items": [dataset.item_view(i) for i in rows[:limit]], "next_cursor": next_cursor}


@router.patch("/dataset/items/{item_id}", response_model=DatasetItemOut, tags=["dataset"])
async def patch_item(item_id: uuid.UUID, body: DatasetItemPatch, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    item = await session.get(DatasetItem, item_id)
    if item is None:
        raise NotFound("dataset item not found")
    await load_store(session, principal, item.store_id, Perm.DATASET_MANAGE)
    data = body.model_dump(exclude_unset=True)
    if data.get("status"):
        item.status = data["status"]
        if item.status == "exported" and item.exported_at is None:
            item.exported_at = utcnow()
    if data.get("label"):
        item.label = data["label"].strip()
    if "notes" in data:
        item.notes = data["notes"]
    await session.commit()
    return dataset.item_view(item)


@router.post("/dataset/export", response_model=SignedExport, tags=["dataset"])
async def export_dataset(body: DatasetExportIn, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_any_store(Perm.DATASET_MANAGE)
    stores = principal.filter_stores(None, Perm.DATASET_MANAGE)
    stmt = select(DatasetItem).where(DatasetItem.store_id.in_(stores))
    if body.item_ids:
        stmt = stmt.where(DatasetItem.id.in_(body.item_ids))
    else:
        stmt = stmt.where(DatasetItem.status == "pending")
    items = list((await session.execute(stmt.order_by(DatasetItem.created_at))).scalars())
    if body.item_ids:
        missing = set(body.item_ids) - {i.id for i in items}
        if missing:
            raise NotFound(f"{len(missing)} dataset item(s) not found or not accessible")
    event_ids = [i.event_id for i in items if i.event_id]
    events = {e.id: e for e in (await session.execute(select(Event).where(Event.id.in_(event_ids)))).scalars()} if event_ids else {}
    data = await dataset.build_dataset_zip(ctx, items, events, body.format)
    key, _ = await dataset.store_export(ctx, session, data=data, kind=f"dataset_{body.format}", org_id=principal.org_id, created_by=principal.user.email)
    now = utcnow()
    for i in items:
        i.status = "exported"
        i.exported_at = now
    token, tok = ctx.media.issue(
        key, content_type="application/zip", uid=str(principal.id), purpose="export", disposition="attachment", filename=f"dataset-{body.format}-{now:%Y%m%d-%H%M}.zip"
    )
    audit.record(session, principal=principal, action="dataset.export", resource_type="dataset", details={"format": body.format, "count": len(items)}, request=request)
    await session.commit()
    return {"url": ctx.media.url_for(token), "expires_at": tok.expires_at, "count": len(items)}

