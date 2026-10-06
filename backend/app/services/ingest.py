"""Transport-agnostic ingest of edge messages (JetStream consumer and ``POST /edge/ingest``).

Guarantees (architecture decision 3, at-least-once delivery):

* Ownership: the NATS subject's store must equal ``store_id`` and the device must be registered
  for that store; over HTTP the device token decides the store.
* Events upsert by ``event_id`` with precedence ``opened < updated < closed``: a closed event never
  regresses, newer non-null fields are merged, late lower-precedence messages only fill gaps,
  media statuses never go backwards (ready -> pending) and exact duplicates are no-ops.
* The first sight of an event (any action) creates alert deliveries + in-app notifications and a
  realtime push; the first ``closed`` creates "resolved" deliveries for ``notify_on_resolve``.
* Every other persisted kind is de-duplicated by ``msg_id`` (stored with the analytics rows in
  one transaction for the SQL backend; ClickHouse uses insert de-duplication tokens).
* ``live_state`` is kept in memory only; ``positions`` received over HTTP are republished on
  core NATS for PRD 2 consumers.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.messages import (
    CrossingsMessage,
    EventMessage,
    EventPayload,
    HealthMessage,
    HeatmapMessage,
    LiveStateMessage,
    MessageKind,
    MetricsMessage,
    PositionsMessage,
    SegmentsMessage,
    TablesMessage,
    VisitsMessage,
    parse_message,
)
from cctv_contracts.subjects import state_subject

from app.models import ACTION_RANK, Camera, EdgeDevice, Event, IngestedMessage, IngestFailure, Notification, Store, Zone, utcnow

from .alerts.planner import plan_alerts
from .bus import BusError
from .realtime import push_camera_status, push_events, push_notifications

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)

MEDIA_RANK = {"none": 0, "pending": 1, "failed": 1, "ready": 2}
_MERGE_FIELDS = (
    "camera_id",
    "zone_id",
    "zone_version",
    "rule_id",
    "rule_version",
    "rule_name",
    "track_id",
    "person_id",
    "value",
    "threshold",
    "peak_value",
    "bbox",
    "ended_at",
    "duration_seconds",
)


class IngestRejected(Exception):
    """A message that can never be processed (validation / ownership); not retried."""


@dataclass
class IngestContext:
    transport: str  # "nats" | "http"
    subject_store_id: uuid.UUID | None = None
    device: EdgeDevice | None = None
    subject: str | None = None


@dataclass
class IngestEffects:
    events: list[Event] = field(default_factory=list)
    notifications: list[Notification] = field(default_factory=list)
    cameras: list[Camera] = field(default_factory=list)
    wake_dispatcher: bool = False
    republish: list[tuple[str, bytes]] = field(default_factory=list)

    def add_event(self, ev: Event) -> None:
        if all(e.id != ev.id for e in self.events):
            self.events.append(ev)

    def add_camera(self, cam: Camera) -> None:
        if all(c.id != cam.id for c in self.cameras):
            self.cameras.append(cam)


def _dialect_insert(session: AsyncSession) -> Any:
    name = session.get_bind().dialect.name
    if name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def effective_media_status(edge_status: str, key: str | None, current: str, expired: bool) -> str:
    if expired:
        return "none"
    if key:
        return "ready"
    if current == "failed" and edge_status in ("ready", "pending"):
        return "failed"  # our upload attempt failed; waiting for the edge to retry
    if edge_status == "ready":
        return "pending"  # ready on the edge, upload not received yet
    return edge_status


def _media_max(current: str, incoming: str) -> str:
    return incoming if MEDIA_RANK.get(incoming, 0) > MEDIA_RANK.get(current, 0) else current


def merge_event(ev: Event, p: EventPayload) -> tuple[bool, bool]:
    """Merge an incoming payload into a stored event. Returns ``(changed, closed_now)``."""
    before = _snapshot(ev)
    incoming = ACTION_RANK[p.action.value]
    current = ACTION_RANK.get(ev.last_action, 1)
    newer = incoming >= current
    for name in _MERGE_FIELDS:
        value = getattr(p, name)
        if value is None:
            continue
        if newer or getattr(ev, name) is None:
            setattr(ev, name, value)
    if newer:
        ev.confidence = p.confidence
        ev.severity = p.severity.value
        if p.subject_role is not None:
            ev.subject_role = p.subject_role.value
        if p.attributes:
            ev.attributes = {**(ev.attributes or {}), **p.attributes}
    else:
        if ev.subject_role is None and p.subject_role is not None:
            ev.subject_role = p.subject_role.value
        if p.attributes:
            ev.attributes = {**p.attributes, **(ev.attributes or {})}
    closed_now = p.action.value == "closed" and current < ACTION_RANK["closed"]
    if incoming > current:
        ev.last_action = p.action.value
    if ev.media_expired_at is None:
        ev.edge_clip_status = _media_max(ev.edge_clip_status, p.clip_status.value)
        ev.edge_snapshot_status = _media_max(ev.edge_snapshot_status, p.snapshot_status.value)
    ev.clip_status = effective_media_status(ev.edge_clip_status, ev.clip_key, ev.clip_status, ev.media_expired_at is not None)
    ev.snapshot_status = effective_media_status(
        ev.edge_snapshot_status, ev.snapshot_key, ev.snapshot_status, ev.media_expired_at is not None
    )
    return _snapshot(ev) != before, closed_now


def _snapshot(ev: Event) -> tuple[Any, ...]:
    return (
        *(getattr(ev, f) for f in _MERGE_FIELDS),
        ev.confidence,
        ev.severity,
        ev.subject_role,
        repr(sorted((ev.attributes or {}).items(), key=lambda kv: kv[0])),
        ev.last_action,
        ev.clip_status,
        ev.snapshot_status,
        ev.edge_clip_status,
        ev.edge_snapshot_status,
    )


class IngestService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ entry points
    async def process(self, session: AsyncSession, msg: Any, ictx: IngestContext, effects: IngestEffects) -> str:
        """Process one parsed message inside the caller's transaction.

        Returns ``"accepted"`` or ``"duplicate"``; raises :class:`IngestRejected` for permanent
        problems (raised before anything is written).
        """
        kind = MessageKind(msg.kind)
        store, device = await self._authorize(session, msg, ictx)
        if kind is MessageKind.LIVE_STATE:
            assert isinstance(msg, LiveStateMessage)
            self.ctx.live_state.put(msg)
            if ictx.transport == "http":
                effects.republish.append((state_subject(store.id, MessageKind.LIVE_STATE), msg.model_dump_json().encode()))
            return "accepted"
        if kind is MessageKind.POSITIONS:
            assert isinstance(msg, PositionsMessage)
            if ictx.transport == "http":
                effects.republish.append((state_subject(store.id, MessageKind.POSITIONS), msg.model_dump_json().encode()))
            return "accepted"
        if kind is MessageKind.EVENT:
            assert isinstance(msg, EventMessage)
            created, changed = await self.upsert_event(session, store, msg, effects, device_id=msg.device_id)
            return "accepted" if (created or changed) else "duplicate"
        if not await self._claim_msg_id(session, msg, kind):
            return "duplicate"
        if kind is MessageKind.HEALTH:
            assert isinstance(msg, HealthMessage)
            await self._health(session, store, device, msg, effects)
            return "accepted"
        await self._analytics(session, store, msg, kind)
        return "accepted"

    async def after_commit(self, session: AsyncSession, effects: IngestEffects) -> None:
        if effects.events:
            await push_events(self.ctx, session, effects.events)
        if effects.notifications:
            await push_notifications(self.ctx, effects.notifications)
        if effects.cameras:
            await push_camera_status(self.ctx, effects.cameras)
        for subject, data in effects.republish:
            try:
                if self.ctx.bus.connected:
                    await self.ctx.bus.publish(subject, data)
            except BusError:
                log.debug("republish to %s failed", subject)
        if effects.wake_dispatcher:
            self.ctx.wake_dispatcher()

    async def record_failure(
        self,
        session: AsyncSession,
        *,
        transport: str,
        error: str,
        payload: bytes | str | None,
        subject: str | None = None,
        store_id: uuid.UUID | None = None,
        kind: str | None = None,
        msg_id: str | None = None,
        deliveries: int = 1,
    ) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else payload
        session.add(
            IngestFailure(
                id=uuid.uuid4(),
                store_id=store_id,
                transport=transport,
                subject=subject,
                kind=kind,
                msg_id=msg_id,
                error=error[:4000],
                payload=(text or "")[:65536] or None,
                deliveries=deliveries,
                received_at=utcnow(),
            )
        )
        try:
            from app.metrics import INGEST_FAILURES

            INGEST_FAILURES.labels(transport=transport).inc()
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------ ownership
    async def _authorize(self, session: AsyncSession, msg: Any, ictx: IngestContext) -> tuple[Store, EdgeDevice | None]:
        if ictx.transport == "http":
            device = ictx.device
            if device is None:
                raise IngestRejected("unauthenticated device")
            if msg.store_id != device.store_id:
                raise IngestRejected("store_id does not match the device's store")
            store = await session.get(Store, device.store_id)
            if store is None or store.deleted_at is not None:
                raise IngestRejected("unknown store")
            return store, device
        if ictx.subject_store_id is not None and msg.store_id != ictx.subject_store_id:
            raise IngestRejected("store_id does not match the NATS subject")
        store = await session.get(Store, msg.store_id)
        if store is None or store.deleted_at is not None:
            raise IngestRejected("unknown store")
        device = await self._resolve_device(session, store.id, msg.device_id)
        return store, device

    async def _resolve_device(self, session: AsyncSession, store_id: uuid.UUID, device_id: str) -> EdgeDevice:
        devices = (
            await session.execute(select(EdgeDevice).where(EdgeDevice.store_id == store_id, EdgeDevice.revoked_at.is_(None)))
        ).scalars().all()
        match = next(
            (d for d in devices if device_id in (d.device_id, d.token_prefix, d.reported_device_id)),
            None,
        )
        if match is None and len(devices) == 1:
            # One edge box per store: accept the box's self-reported id and remember it.
            match = devices[0]
            if match.reported_device_id != device_id:
                match.reported_device_id = device_id[:128]
        if match is None:
            raise IngestRejected(f"device {device_id!r} is not registered for store {store_id}")
        now = utcnow()
        if match.last_seen_at is None or (now - match.last_seen_at).total_seconds() > 5:
            match.last_seen_at = now
            match.offline_marked_at = None
        return match

    async def _claim_msg_id(self, session: AsyncSession, msg: Any, kind: MessageKind) -> bool:
        insert = _dialect_insert(session)
        stmt = (
            insert(IngestedMessage)
            .values(msg_id=msg.msg_id, store_id=msg.store_id, kind=kind.value, sent_at=msg.sent_at, received_at=utcnow())
            .on_conflict_do_nothing(index_elements=["msg_id"])
        )
        res = await session.execute(stmt)
        return (res.rowcount or 0) == 1

    # ------------------------------------------------------------------ events
    async def upsert_event(
        self, session: AsyncSession, store: Store, msg: EventMessage, effects: IngestEffects, device_id: str | None = None
    ) -> tuple[bool, bool]:
        """Insert or merge an event. Returns ``(created, changed)``."""
        p = msg.event
        now = utcnow()
        insert = _dialect_insert(session)
        values = {
            "id": p.event_id,
            "org_id": store.org_id,
            "store_id": store.id,
            "camera_id": p.camera_id,
            "zone_id": p.zone_id,
            "zone_version": p.zone_version,
            "rule_id": p.rule_id,
            "rule_version": p.rule_version,
            "rule_name": p.rule_name,
            "type": p.type,
            "severity": p.severity.value,
            "status": "new",
            "subject": p.subject.value,
            "subject_role": p.subject_role.value if p.subject_role else None,
            "track_id": p.track_id,
            "person_id": p.person_id,
            "started_at": p.started_at,
            "triggered_at": p.triggered_at,
            "ended_at": p.ended_at,
            "duration_seconds": p.duration_seconds,
            "confidence": p.confidence,
            "value": p.value,
            "threshold": p.threshold,
            "peak_value": p.peak_value,
            "bbox": p.bbox,
            "edge_clip_status": p.clip_status.value,
            "edge_snapshot_status": p.snapshot_status.value,
            "clip_status": effective_media_status(p.clip_status.value, None, "none", False),
            "snapshot_status": effective_media_status(p.snapshot_status.value, None, "none", False),
            "attributes": p.attributes or {},
            "last_action": p.action.value,
            "device_id": device_id,
            "received_at": now,
            "updated_at": now,
            "comment_count": 0,
        }
        res = await session.execute(insert(Event).values(**values).on_conflict_do_nothing(index_elements=["id"]))
        created = (res.rowcount or 0) == 1
        ev = (
            await session.execute(
                select(Event).where(Event.id == p.event_id).with_for_update().execution_options(populate_existing=True)
            )
        ).scalar_one()
        if ev.store_id != store.id:
            raise IngestRejected("event_id belongs to another store")
        if created:
            camera_name, zone_name = await self._names(session, ev)
            plan = await plan_alerts(
                session, self.ctx.settings, event=ev, store=store, kind="opened", camera_name=camera_name, zone_name=zone_name
            )
            effects.notifications.extend(plan.notifications)
            if p.action.value == "closed":
                resolved = await plan_alerts(
                    session, self.ctx.settings, event=ev, store=store, kind="resolved", camera_name=camera_name, zone_name=zone_name
                )
                effects.notifications.extend(resolved.notifications)
            effects.wake_dispatcher = True
            effects.add_event(ev)
            return True, True
        changed, closed_now = merge_event(ev, p)
        if changed:
            ev.updated_at = now
            effects.add_event(ev)
        if closed_now:
            camera_name, zone_name = await self._names(session, ev)
            plan = await plan_alerts(
                session, self.ctx.settings, event=ev, store=store, kind="resolved", camera_name=camera_name, zone_name=zone_name
            )
            effects.notifications.extend(plan.notifications)
            if plan.deliveries:
                effects.wake_dispatcher = True
        return False, changed

    async def _names(self, session: AsyncSession, ev: Event) -> tuple[str | None, str | None]:
        camera = await session.get(Camera, ev.camera_id) if ev.camera_id else None
        zone = await session.get(Zone, ev.zone_id) if ev.zone_id else None
        return (camera.name if camera else None), (zone.name if zone else None)

    # ------------------------------------------------------------------ health
    async def _health(self, session: AsyncSession, store: Store, device: EdgeDevice | None, msg: HealthMessage, effects: IngestEffects) -> None:
        if device is not None:
            if device.last_health_at is not None and msg.sent_at < device.last_health_at:
                return  # stale (delivered late from the outbox)
            device.version = msg.device.version
            device.config_version = msg.device.config_version
            device.health = msg.device.model_dump(mode="json")
            device.last_health_at = msg.sent_at
        cams = {
            c.id: c
            for c in (
                await session.execute(select(Camera).where(Camera.store_id == store.id, Camera.deleted_at.is_(None)))
            ).scalars()
        }
        now = utcnow()
        for ch in msg.cameras:
            cam = cams.get(ch.camera_id)
            if cam is None:
                continue
            before = (cam.status, tuple(cam.health_flags or []))
            cam.status = ch.status.value if cam.enabled else "disabled"
            cam.input_fps = ch.input_fps
            cam.analysis_fps_actual = ch.analysis_fps
            cam.width = ch.width
            cam.height = ch.height
            cam.codec = ch.codec
            cam.last_frame_at = ch.last_frame_at
            cam.health_flags = [f.value for f in ch.flags]
            cam.health = {
                "brightness": ch.brightness,
                "sharpness": ch.sharpness,
                "drift_score": ch.drift_score,
                "reconnects": ch.reconnects,
                "error": ch.error,
            }
            cam.health_updated_at = now
            if (cam.status, tuple(cam.health_flags)) != before:
                effects.add_camera(cam)

    # ------------------------------------------------------------------ analytics
    async def _analytics(self, session: AsyncSession, store: Store, msg: Any, kind: MessageKind) -> None:
        store_api = self.ctx.analytics
        conn = session if store_api.name == "sql" else None
        if isinstance(msg, MetricsMessage):
            await store_api.insert_metrics(store.id, msg.bucket_seconds, msg.points, msg.msg_id, conn=conn)
        elif isinstance(msg, VisitsMessage):
            await store_api.insert_visits(store.id, msg.visits, msg.msg_id, conn=conn)
        elif isinstance(msg, SegmentsMessage):
            await store_api.insert_segments(store.id, msg.segments, msg.msg_id, conn=conn)
        elif isinstance(msg, CrossingsMessage):
            await store_api.insert_crossings(store.id, msg.crossings, msg.msg_id, conn=conn)
        elif isinstance(msg, HeatmapMessage):
            await store_api.insert_heatmaps(store.id, msg.grids, msg.msg_id, conn=conn)
        elif isinstance(msg, TablesMessage):
            await store_api.insert_tables(store.id, msg.sessions, msg.msg_id, conn=conn)
        else:  # pragma: no cover - exhaustive
            raise IngestRejected(f"unsupported message kind {kind.value}")


def parse_item(raw: Any) -> Any:
    """Validate one raw message; raises ``IngestRejected`` with a readable reason."""
    try:
        return parse_message(raw)
    except ValidationError as exc:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise IngestRejected(f"invalid message: {loc + ': ' if loc else ''}{first.get('msg', 'validation error')}") from exc
    except (ValueError, TypeError) as exc:
        raise IngestRejected(f"invalid message: {exc}") from exc


def message_time(msg: Any) -> datetime | None:
    return getattr(msg, "sent_at", None)
