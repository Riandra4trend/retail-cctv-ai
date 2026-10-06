"""Zones with versioning (CV-FR-10..15), zone templates and shifts (CV-FR-12)."""

from __future__ import annotations

import uuid
from datetime import time
from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from cctv_contracts.geometry import GeometryError, validate_line, validate_polygon

from app.auth.permissions import Perm
from app.errors import BadRequest, Forbidden, InvalidGeometry, NotFound
from app.models import Camera, Shift, Zone, ZoneTemplate, ZoneVersion, utcnow
from app.schemas.zones import (
    ShiftCreate,
    ShiftOut,
    ShiftUpdate,
    ZoneCreate,
    ZoneOut,
    ZoneTemplateApply,
    ZoneTemplateCreate,
    ZoneTemplateOut,
    ZoneUpdate,
    ZoneVersionOut,
)
from app.services import audit
from app.services.edge_config import project_zone
from app.services.org_settings import parse_local_time
from app.services.views import shift_view, zone_view

from .deps import CtxDep, PrincipalDep, SessionDep, load_store

router = APIRouter(tags=["zones"])

DEFAULT_COLORS = {
    "work": "#10b981",
    "counter": "#14b8a6",
    "queue": "#f59e0b",
    "seating": "#8b5cf6",
    "entrance_line": "#0ea5e9",
    "staff_only": "#ef4444",
    "restricted": "#dc2626",
    "break_room": "#64748b",
    "device": "#6366f1",
}
GEOMETRY_FIELDS = ("points", "type", "in_side")


def validate_zone_geometry(zone_type: str, points: list[Any]) -> list[list[float]]:
    try:
        pts = validate_line(points) if zone_type == "entrance_line" else validate_polygon(points)
    except GeometryError as exc:
        raise InvalidGeometry(str(exc)) from exc
    return [[round(x, 6), round(y, 6)] for x, y in pts]


def _check_semantics(zone_type: str, is_table: bool, seats: int | None) -> None:
    if is_table and zone_type != "seating":
        raise BadRequest("only seating zones can be marked as a table")
    if seats is not None and zone_type != "seating":
        raise BadRequest("seats only apply to seating zones")


async def _camera(session: SessionDep, principal: PrincipalDep, camera_id: uuid.UUID, *perms: str) -> Camera:
    cam = await session.get(Camera, camera_id)
    if cam is None or cam.deleted_at is not None:
        raise NotFound("camera not found")
    await load_store(session, principal, cam.store_id, *perms)
    return cam


async def _zone(session: SessionDep, principal: PrincipalDep, zone_id: uuid.UUID, *perms: str, active_only: bool = False) -> Zone:
    zone = await session.get(Zone, zone_id)
    if zone is None or (active_only and not zone.active):
        raise NotFound("zone not found")
    await load_store(session, principal, zone.store_id, *perms)
    return zone


def build_zone(cam: Camera, item: dict[str, Any], created_by: str | None) -> tuple[Zone, ZoneVersion]:
    ztype = item["type"]
    points = validate_zone_geometry(ztype, item["points"])
    _check_semantics(ztype, bool(item.get("is_table")), item.get("seats"))
    floor_points, area = project_zone(points, ztype, cam.calibration)
    now = utcnow()
    zone = Zone(
        id=uuid.uuid4(),
        store_id=cam.store_id,
        camera_id=cam.id,
        name=item["name"].strip(),
        type=ztype,
        version=1,
        points=points,
        in_side=item.get("in_side") or "right",
        counting_group=item.get("counting_group"),
        capacity=item.get("capacity"),
        role=item.get("role"),
        is_table=bool(item.get("is_table")),
        seats=item.get("seats"),
        phone_exempt=True if ztype == "break_room" else bool(item.get("phone_exempt")),
        color=item.get("color") or DEFAULT_COLORS.get(ztype, "#3b82f6"),
        floor_points=floor_points,
        area_m2=area,
        active=True,
        created_at=now,
        updated_at=now,
    )
    version = ZoneVersion(
        id=uuid.uuid4(),
        zone_id=zone.id,
        version=1,
        type=ztype,
        points=points,
        in_side=zone.in_side,
        floor_points=floor_points,
        valid_from=now,
        created_by=created_by,
    )
    return zone, version


async def _close_versions(session: SessionDep, zone: Zone, now: Any) -> None:
    for v in (await session.execute(select(ZoneVersion).where(ZoneVersion.zone_id == zone.id, ZoneVersion.valid_to.is_(None)))).scalars():
        v.valid_to = now


# ------------------------------------------------------------------ zones
@router.get("/zones", response_model=list[ZoneOut])
async def list_zones(
    session: SessionDep,
    principal: PrincipalDep,
    store_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    stmt = select(Zone)
    if camera_id is not None:
        cam = await session.get(Camera, camera_id)
        if cam is None:
            raise NotFound("camera not found")
        await load_store(session, principal, cam.store_id)
        stmt = stmt.where(Zone.camera_id == camera_id)
    if store_id is not None:
        await load_store(session, principal, store_id)
        stmt = stmt.where(Zone.store_id == store_id)
    elif camera_id is None:
        if not principal.store_ids:
            return []
        stmt = stmt.where(Zone.store_id.in_(principal.store_ids))
    if not include_inactive:
        stmt = stmt.where(Zone.active.is_(True))
    zones = (await session.execute(stmt.order_by(Zone.name, Zone.created_at))).scalars()
    return [zone_view(z) for z in zones]


@router.post("/zones", response_model=ZoneOut, status_code=201)
async def create_zone(body: ZoneCreate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await _camera(session, principal, body.camera_id, Perm.ZONES_MANAGE)
    zone, version = build_zone(cam, body.model_dump(), principal.user.email)
    session.add(zone)
    await session.flush()
    session.add(version)
    audit.record(session, principal=principal, action="zone.create", resource_type="zone", resource_id=zone.id, store_id=zone.store_id, details={"name": zone.name, "type": zone.type}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([zone.store_id])
    return zone_view(zone)


@router.get("/zones/{zone_id}", response_model=ZoneOut)
async def read_zone(zone_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    return zone_view(await _zone(session, principal, zone_id))


@router.patch("/zones/{zone_id}", response_model=ZoneOut)
async def update_zone(zone_id: uuid.UUID, body: ZoneUpdate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    zone = await _zone(session, principal, zone_id, Perm.ZONES_MANAGE, active_only=True)
    data = body.model_dump(exclude_unset=True)
    new_type = data.get("type") or zone.type
    new_points = data.get("points") if data.get("points") is not None else zone.points
    new_side = data.get("in_side") or zone.in_side
    points = validate_zone_geometry(new_type, new_points)
    is_table = data["is_table"] if data.get("is_table") is not None else zone.is_table
    seats = data["seats"] if "seats" in data else zone.seats
    if new_type != "seating":
        # Moving away from "seating" clears table attributes unless they are explicitly sent.
        if data.get("is_table") is None:
            is_table = False
        if "seats" not in data:
            seats = None
    _check_semantics(new_type, is_table, seats)
    geometry_changed = new_type != zone.type or points != [list(p) for p in zone.points] or new_side != zone.in_side
    now = utcnow()
    if geometry_changed:
        cam = await session.get(Camera, zone.camera_id)
        await _close_versions(session, zone, now)
        zone.version += 1
        zone.type, zone.points, zone.in_side = new_type, points, new_side
        zone.floor_points, zone.area_m2 = project_zone(points, new_type, cam.calibration if cam else None)
        session.add(
            ZoneVersion(
                id=uuid.uuid4(),
                zone_id=zone.id,
                version=zone.version,
                type=new_type,
                points=points,
                in_side=new_side,
                floor_points=zone.floor_points,
                valid_from=now,
                created_by=principal.user.email,
            )
        )
    for key in ("name", "counting_group", "capacity", "role", "color"):
        if key in data:
            value = data[key]
            if key in ("name", "color") and value is None:
                continue
            setattr(zone, key, value.strip() if key == "name" else value)
    zone.is_table, zone.seats = is_table, seats
    if data.get("phone_exempt") is not None:
        zone.phone_exempt = data["phone_exempt"]
    if zone.type == "break_room":
        zone.phone_exempt = True
    zone.updated_at = now
    audit.record(
        session,
        principal=principal,
        action="zone.update",
        resource_type="zone",
        resource_id=zone.id,
        store_id=zone.store_id,
        details={"fields": sorted(data), "new_version": zone.version if geometry_changed else None},
        request=request,
    )
    await session.commit()
    ctx.config_notifier.schedule([zone.store_id])
    return zone_view(zone)


@router.delete("/zones/{zone_id}", status_code=204)
async def delete_zone(zone_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> Response:
    zone = await _zone(session, principal, zone_id, Perm.ZONES_MANAGE, active_only=True)
    now = utcnow()
    zone.active = False
    zone.updated_at = now
    await _close_versions(session, zone, now)
    audit.record(session, principal=principal, action="zone.delete", resource_type="zone", resource_id=zone.id, store_id=zone.store_id, request=request)
    await session.commit()
    ctx.config_notifier.schedule([zone.store_id])
    return Response(status_code=204)


@router.get("/zones/{zone_id}/versions", response_model=list[ZoneVersionOut])
async def zone_versions(zone_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    zone = await _zone(session, principal, zone_id)
    rows = (await session.execute(select(ZoneVersion).where(ZoneVersion.zone_id == zone.id).order_by(ZoneVersion.version.desc()))).scalars()
    return [{"version": v.version, "points": v.points, "valid_from": v.valid_from, "valid_to": v.valid_to, "created_by": v.created_by} for v in rows]


# ------------------------------------------------------------------ templates (CV-FR-15)
TEMPLATE_KEYS = ("name", "type", "points", "in_side", "counting_group", "capacity", "role", "is_table", "seats", "phone_exempt", "color")


def template_view(t: ZoneTemplate) -> dict[str, Any]:
    return {"id": t.id, "name": t.name, "source_camera_id": t.source_camera_id, "zones": t.zones or [], "created_at": t.created_at}


@router.get("/zone-templates", response_model=list[ZoneTemplateOut])
async def list_templates(session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    principal.require_any_store(Perm.ZONES_MANAGE)
    rows = (await session.execute(select(ZoneTemplate).where(ZoneTemplate.org_id == principal.org_id).order_by(ZoneTemplate.created_at.desc()))).scalars()
    return [template_view(t) for t in rows]


@router.post("/zone-templates", response_model=ZoneTemplateOut, status_code=201)
async def create_template(body: ZoneTemplateCreate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await _camera(session, principal, body.camera_id, Perm.ZONES_MANAGE)
    zones = (await session.execute(select(Zone).where(Zone.camera_id == cam.id, Zone.active.is_(True)).order_by(Zone.created_at))).scalars().all()
    items = [{k: getattr(z, k) for k in TEMPLATE_KEYS} for z in zones]
    tpl = ZoneTemplate(
        id=uuid.uuid4(), org_id=principal.org_id, name=body.name.strip(), source_camera_id=cam.id, source_store_id=cam.store_id, zones=items, created_by=principal.user.email
    )
    session.add(tpl)
    audit.record(session, principal=principal, action="zone_template.create", resource_type="zone_template", resource_id=tpl.id, store_id=cam.store_id, details={"zones": len(items)}, request=request)
    await session.commit()
    return template_view(tpl)


async def _template(session: SessionDep, principal: PrincipalDep, template_id: uuid.UUID) -> ZoneTemplate:
    tpl = await session.get(ZoneTemplate, template_id)
    if tpl is None or tpl.org_id != principal.org_id:
        raise NotFound("zone template not found")
    return tpl


@router.post("/zone-templates/{template_id}/apply", response_model=list[ZoneOut])
async def apply_template(template_id: uuid.UUID, body: ZoneTemplateApply, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    tpl = await _template(session, principal, template_id)
    cam = await _camera(session, principal, body.camera_id, Perm.ZONES_MANAGE)
    now = utcnow()
    replaced = 0
    if body.replace_existing:
        for z in (await session.execute(select(Zone).where(Zone.camera_id == cam.id, Zone.active.is_(True)))).scalars().all():
            z.active = False
            z.updated_at = now
            await _close_versions(session, z, now)
            replaced += 1
    created: list[Zone] = []
    for i, item in enumerate(tpl.zones or []):
        try:
            zone, version = build_zone(cam, item, principal.user.email)
        except (InvalidGeometry, BadRequest) as exc:
            raise InvalidGeometry(f"template zone {i + 1} ({item.get('name')}): {exc.message}") from exc
        session.add(zone)
        await session.flush()
        session.add(version)
        created.append(zone)
    audit.record(
        session,
        principal=principal,
        action="zone_template.apply",
        resource_type="zone_template",
        resource_id=tpl.id,
        store_id=cam.store_id,
        details={"camera_id": str(cam.id), "created": len(created), "replaced": replaced},
        request=request,
    )
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return [zone_view(z) for z in created]


@router.delete("/zone-templates/{template_id}", status_code=204)
async def delete_template(template_id: uuid.UUID, request: Request, session: SessionDep, principal: PrincipalDep) -> Response:
    tpl = await _template(session, principal, template_id)
    if tpl.source_store_id is not None and tpl.source_store_id in principal.store_permissions:
        principal.require_store(tpl.source_store_id, Perm.ZONES_MANAGE)
    elif not principal.can(Perm.ZONES_MANAGE):
        principal.require_any_store(Perm.ZONES_MANAGE)
        if tpl.source_store_id is not None:
            raise Forbidden()
    await session.delete(tpl)
    audit.record(session, principal=principal, action="zone_template.delete", resource_type="zone_template", resource_id=template_id, request=request)
    await session.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ shifts (CV-FR-12)
def _t(value: str) -> time:
    return parse_local_time(value)


def _in_window(t: time, start: time, end: time) -> bool:
    if start == end:
        return True
    if start < end:
        return start <= t <= end
    return t >= start or t <= end


def validate_breaks(start: str, end: str, breaks: list[dict[str, str]]) -> None:
    s, e = _t(start), _t(end)
    for i, b in enumerate(breaks):
        bs, be = _t(b["start"]), _t(b["end"])
        if bs == be:
            raise BadRequest(f"break {i + 1} has zero length")
        if not (_in_window(bs, s, e) and _in_window(be, s, e)):
            raise BadRequest(f"break {i + 1} ({b['start']}-{b['end']}) must lie within the shift {start}-{end}")


async def validate_shift_zones(session: SessionDep, store_id: uuid.UUID, zone_ids: list[uuid.UUID]) -> list[str]:
    zones = (await session.execute(select(Zone).where(Zone.id.in_(zone_ids)))).scalars().all()
    by_id = {z.id: z for z in zones}
    for zid in zone_ids:
        z = by_id.get(zid)
        if z is None or z.store_id != store_id or not z.active:
            raise BadRequest(f"zone {zid} is not an active zone of this store")
        if z.type not in ("work", "counter"):
            raise BadRequest(f"zone {z.name!r} is a {z.type} zone; shifts can only use work or counter zones")
    return [str(z) for z in dict.fromkeys(zone_ids)]


@router.get("/shifts", response_model=list[ShiftOut])
async def list_shifts(session: SessionDep, principal: PrincipalDep, store_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    if store_id is not None:
        await load_store(session, principal, store_id)
        ids = [store_id]
    else:
        ids = list(principal.store_ids)
    if not ids:
        return []
    rows = (await session.execute(select(Shift).where(Shift.store_id.in_(ids), Shift.deleted_at.is_(None)).order_by(Shift.start, Shift.name))).scalars()
    return [shift_view(s) for s in rows]


@router.post("/shifts", response_model=ShiftOut, status_code=201)
async def create_shift(body: ShiftCreate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, body.store_id, Perm.SHIFTS_MANAGE)
    zone_ids = await validate_shift_zones(session, body.store_id, body.zone_ids)
    breaks = [b.model_dump() for b in body.breaks]
    validate_breaks(body.start, body.end, breaks)
    shift = Shift(
        id=uuid.uuid4(),
        store_id=body.store_id,
        name=body.name.strip(),
        role=body.role,
        zone_ids=zone_ids,
        days=body.days,
        start=body.start,
        end=body.end,
        breaks=breaks,
        required_staff=body.required_staff,
        active=body.active,
    )
    session.add(shift)
    audit.record(session, principal=principal, action="shift.create", resource_type="shift", resource_id=shift.id, store_id=shift.store_id, details={"name": shift.name}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([shift.store_id])
    return shift_view(shift)


async def _shift(session: SessionDep, principal: PrincipalDep, shift_id: uuid.UUID) -> Shift:
    shift = await session.get(Shift, shift_id)
    if shift is None or shift.deleted_at is not None:
        raise NotFound("shift not found")
    await load_store(session, principal, shift.store_id, Perm.SHIFTS_MANAGE)
    return shift


@router.patch("/shifts/{shift_id}", response_model=ShiftOut)
async def update_shift(shift_id: uuid.UUID, body: ShiftUpdate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    shift = await _shift(session, principal, shift_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("zone_ids") is not None:
        shift.zone_ids = await validate_shift_zones(session, shift.store_id, data["zone_ids"])
    for key in ("name", "role", "days", "start", "end", "required_staff", "active"):
        if data.get(key) is not None:
            setattr(shift, key, data[key].strip() if key == "name" else data[key])
    if data.get("breaks") is not None:
        shift.breaks = [dict(b) for b in data["breaks"]]
    validate_breaks(shift.start, shift.end, shift.breaks or [])
    audit.record(session, principal=principal, action="shift.update", resource_type="shift", resource_id=shift.id, store_id=shift.store_id, details={"fields": sorted(data)}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([shift.store_id])
    return shift_view(shift)


@router.delete("/shifts/{shift_id}", status_code=204)
async def delete_shift(shift_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> Response:
    shift = await _shift(session, principal, shift_id)
    shift.deleted_at = utcnow()
    shift.active = False
    audit.record(session, principal=principal, action="shift.delete", resource_type="shift", resource_id=shift.id, store_id=shift.store_id, request=request)
    await session.commit()
    ctx.config_notifier.schedule([shift.store_id])
    return Response(status_code=204)
