"""ORM -> API dictionaries shared by routers, the realtime hub and the ingest path."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    AlertDelivery,
    Camera,
    EdgeDevice,
    Event,
    Floor,
    Region,
    RoleAssignment,
    Rule,
    Shift,
    Store,
    User,
    Zone,
    utcnow,
)

from .event_text import event_title
from .org_settings import org_settings


# ------------------------------------------------------------------ users / org
def user_view(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name or user.email,
        "locale": user.locale if user.locale in ("id", "en") else "id",
        "is_active": user.is_active,
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }


async def scope_names(session: AsyncSession, assignments: Iterable[RoleAssignment], org_name: str | None) -> dict[uuid.UUID, str]:
    region_ids = {a.scope_id for a in assignments if a.scope_type == "region"}
    store_ids = {a.scope_id for a in assignments if a.scope_type == "store"}
    names: dict[uuid.UUID, str] = {}
    if region_ids:
        for rid, name in (await session.execute(select(Region.id, Region.name).where(Region.id.in_(region_ids)))).all():
            names[rid] = name
    if store_ids:
        for sid, name in (await session.execute(select(Store.id, Store.name).where(Store.id.in_(store_ids)))).all():
            names[sid] = name
    for a in assignments:
        if a.scope_type == "org":
            names[a.scope_id] = org_name or "Organization"
    return names


def assignment_view(a: RoleAssignment, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "id": a.id,
        "role": a.role,
        "scope_type": a.scope_type,
        "scope_id": a.scope_id,
        "scope_name": names.get(a.scope_id, "(deleted)"),
    }


def org_view(org: Any) -> dict[str, Any]:
    settings = org_settings(org.settings).model_dump()
    return {
        "id": org.id,
        "name": org.name,
        "default_locale": org.default_locale if org.default_locale in ("id", "en") else "id",
        "settings": settings,
    }


# ------------------------------------------------------------------ stores / devices
def device_status(last_seen_at: datetime | None) -> str:
    if last_seen_at is None:
        return "never"
    if utcnow() - last_seen_at <= timedelta(seconds=get_settings().edge_offline_after_seconds):
        return "online"
    return "offline"


def combined_edge_status(devices: Sequence[EdgeDevice]) -> str:
    statuses = {device_status(d.last_seen_at) for d in devices if d.revoked_at is None}
    if "online" in statuses:
        return "online"
    if "offline" in statuses:
        return "offline"
    return "never"


async def store_views(session: AsyncSession, stores: Sequence[Store]) -> list[dict[str, Any]]:
    ids = [s.id for s in stores]
    devices: dict[uuid.UUID, list[EdgeDevice]] = {}
    counts: dict[uuid.UUID, int] = {}
    if ids:
        for d in (await session.execute(select(EdgeDevice).where(EdgeDevice.store_id.in_(ids), EdgeDevice.revoked_at.is_(None)))).scalars():
            devices.setdefault(d.store_id, []).append(d)
        for sid, n in (
            await session.execute(
                select(Camera.store_id, func.count()).where(Camera.store_id.in_(ids), Camera.deleted_at.is_(None)).group_by(Camera.store_id)
            )
        ).all():
            counts[sid] = int(n)
    return [store_view(s, devices.get(s.id, []), counts.get(s.id, 0)) for s in stores]


def store_view(s: Store, devices: Sequence[EdgeDevice], camera_count: int) -> dict[str, Any]:
    return {
        "id": s.id,
        "org_id": s.org_id,
        "region_id": s.region_id,
        "name": s.name,
        "code": s.code,
        "address": s.address,
        "timezone": s.timezone,
        "opening_hours": s.opening_hours or [],
        "capacity": s.capacity,
        "occupancy_mode": s.occupancy_mode,
        "day_reset_time": s.day_reset_time,
        "staff_roles": s.staff_roles or [],
        "edge_status": combined_edge_status(devices),
        "camera_count": camera_count,
        "created_at": s.created_at,
    }


def store_summary(s: Store) -> dict[str, Any]:
    return {"id": s.id, "name": s.name, "code": s.code, "region_id": s.region_id, "timezone": s.timezone}


def edge_device_view(d: EdgeDevice) -> dict[str, Any]:
    return {
        "id": d.id,
        "store_id": d.store_id,
        "name": d.name,
        "device_id": d.device_id,
        "status": device_status(d.last_seen_at),
        "last_seen_at": d.last_seen_at,
        "version": d.version,
        "config_version": d.config_version,
        "health": d.health,
        "created_at": d.created_at,
    }


def floor_view(f: Floor, plan_url: str | None) -> dict[str, Any]:
    return {
        "id": f.id,
        "store_id": f.store_id,
        "name": f.name,
        "level": f.level,
        "width_m": f.width_m,
        "height_m": f.height_m,
        "plan_url": plan_url,
        "plan_width_px": f.plan_width_px,
        "plan_height_px": f.plan_height_px,
    }


# ------------------------------------------------------------------ cameras / zones / shifts
def camera_view(c: Camera) -> dict[str, Any]:
    status = c.status if c.enabled else "disabled"
    return {
        "id": c.id,
        "store_id": c.store_id,
        "floor_id": c.floor_id,
        "name": c.name,
        "stream_url_masked": c.stream_url_masked,
        "enabled": c.enabled,
        "analysis_fps": c.analysis_fps,
        "ptz": c.ptz,
        "onvif_xaddr": c.onvif_xaddr,
        "status": status,
        "input_fps": c.input_fps,
        "analysis_fps_actual": c.analysis_fps_actual,
        "width": c.width,
        "height": c.height,
        "codec": c.codec,
        "last_frame_at": c.last_frame_at,
        "health_flags": [f for f in (c.health_flags or []) if f in ("blocked", "moved", "low_light", "low_fps")],
        "privacy_masks": c.privacy_masks or [],
        "calibration": c.calibration,
        "overlaps_with": c.overlaps_with or [],
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


def zone_view(z: Zone) -> dict[str, Any]:
    return {
        "id": z.id,
        "store_id": z.store_id,
        "camera_id": z.camera_id,
        "name": z.name,
        "type": z.type,
        "version": z.version,
        "points": z.points,
        "in_side": z.in_side,
        "counting_group": z.counting_group,
        "capacity": z.capacity,
        "role": z.role,
        "is_table": z.is_table,
        "seats": z.seats,
        "phone_exempt": z.phone_exempt,
        "color": z.color,
        "floor_points": z.floor_points,
        "area_m2": z.area_m2,
        "active": z.active,
        "created_at": z.created_at,
        "updated_at": z.updated_at,
    }


def shift_view(s: Shift) -> dict[str, Any]:
    return {
        "id": s.id,
        "store_id": s.store_id,
        "name": s.name,
        "role": s.role,
        "zone_ids": s.zone_ids or [],
        "days": s.days or [],
        "start": s.start,
        "end": s.end,
        "breaks": s.breaks or [],
        "required_staff": s.required_staff,
        "active": s.active,
    }


# ------------------------------------------------------------------ events
async def event_name_maps(session: AsyncSession, events: Sequence[Event]) -> dict[str, dict[uuid.UUID, Any]]:
    store_ids = {e.store_id for e in events}
    camera_ids = {e.camera_id for e in events if e.camera_id}
    zone_ids = {e.zone_id for e in events if e.zone_id}
    rule_ids = {e.rule_id for e in events if e.rule_id}
    maps: dict[str, dict[uuid.UUID, Any]] = {"store": {}, "camera": {}, "zone": {}, "rule": {}}
    if store_ids:
        for sid, name, tz in (await session.execute(select(Store.id, Store.name, Store.timezone).where(Store.id.in_(store_ids)))).all():
            maps["store"][sid] = (name, tz)
    if camera_ids:
        for cid, name in (await session.execute(select(Camera.id, Camera.name).where(Camera.id.in_(camera_ids)))).all():
            maps["camera"][cid] = name
    if zone_ids:
        for zid, name in (await session.execute(select(Zone.id, Zone.name).where(Zone.id.in_(zone_ids)))).all():
            maps["zone"][zid] = name
    if rule_ids:
        for rid, name in (await session.execute(select(Rule.id, Rule.name).where(Rule.id.in_(rule_ids)))).all():
            maps["rule"][rid] = name
    return maps


def event_view(e: Event, maps: dict[str, dict[uuid.UUID, Any]], locale: str) -> dict[str, Any]:
    store_name = maps["store"].get(e.store_id, ("", None))[0]
    camera_name = maps["camera"].get(e.camera_id) if e.camera_id else None
    zone_name = maps["zone"].get(e.zone_id) if e.zone_id else None
    rule_name = (maps["rule"].get(e.rule_id) if e.rule_id else None) or e.rule_name
    place = zone_name or camera_name or store_name
    bbox = e.bbox if isinstance(e.bbox, list) and len(e.bbox) == 4 else None
    return {
        "id": e.id,
        "store_id": e.store_id,
        "store_name": store_name,
        "camera_id": e.camera_id,
        "camera_name": camera_name,
        "zone_id": e.zone_id,
        "zone_name": zone_name,
        "zone_version": e.zone_version,
        "rule_id": e.rule_id,
        "rule_name": rule_name,
        "type": e.type,
        "title": event_title(
            ev_type=e.type,
            value=e.value,
            peak_value=e.peak_value,
            started_at=e.started_at,
            triggered_at=e.triggered_at,
            ended_at=e.ended_at,
            duration_seconds=e.duration_seconds,
            place=place,
            locale=locale,
        ),
        "severity": e.severity,
        "status": e.status,
        "subject": e.subject,
        "subject_role": e.subject_role,
        "track_id": e.track_id,
        "person_id": e.person_id,
        "started_at": e.started_at,
        "triggered_at": e.triggered_at,
        "ended_at": e.ended_at,
        "duration_seconds": e.duration_seconds,
        "confidence": e.confidence,
        "value": e.value,
        "threshold": e.threshold,
        "peak_value": e.peak_value,
        "bbox": bbox,
        "clip_status": e.clip_status,
        "snapshot_status": e.snapshot_status,
        "attributes": e.attributes or {},
        "received_at": e.received_at,
        "acknowledged_at": e.acknowledged_at,
        "acknowledged_by": e.acknowledged_by,
        "resolved_at": e.resolved_at,
        "resolved_by": e.resolved_by,
        "false_positive_reason": e.false_positive_reason,
        "comment_count": e.comment_count,
    }


async def event_views(session: AsyncSession, events: Sequence[Event], locale: str) -> list[dict[str, Any]]:
    maps = await event_name_maps(session, events)
    return [event_view(e, maps, locale) for e in events]


def delivery_view(d: AlertDelivery) -> dict[str, Any]:
    return {
        "id": d.id,
        "event_id": d.event_id,
        "kind": d.kind,
        "channel": d.channel,
        "target_masked": d.target_masked,
        "status": d.status,
        "attempts": d.attempts,
        "last_error": d.last_error,
        "sent_at": d.sent_at,
        "latency_ms": d.latency_ms,
        "created_at": d.created_at,
    }
