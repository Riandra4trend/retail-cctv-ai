"""Organization, regions, stores, floors and edge devices (docs/api.md section 3)."""

from __future__ import annotations

import io
import logging
import uuid
from typing import Any

from fastapi import APIRouter, File, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.auth.permissions import Perm
from app.errors import (
    BadRequest,
    Conflict,
    Duplicate,
    NotFound,
    PayloadTooLarge,
    ValidationFailed,
    validation_failed_from,
)
from app.messages import UNKNOWN_EDGE_SETTING
from app.models import Camera, EdgeDevice, Floor, Organization, Region, Store, utcnow
from app.schemas.auth import OrganizationOut
from app.schemas.org import (
    EdgeDeviceCreate,
    EdgeDeviceOut,
    EdgeDeviceWithToken,
    FloorCreate,
    FloorOut,
    FloorUpdate,
    OrgPatch,
    RegionIn,
    RegionOut,
    StoreCreate,
    StoreOut,
    StoreUpdate,
)
from app.services import audit, edge_tokens
from app.services.org_settings import (
    OrgSettingsModel,
    UnknownEdgeSettings,
    feature_flags,
    validate_edge_overrides,
)
from app.services.rule_store import add_template_rules
from app.services.views import edge_device_view, floor_view, org_view, store_views

from .deps import CtxDep, PrincipalDep, SessionDep, load_store

log = logging.getLogger(__name__)
router = APIRouter(tags=["organization"])

ORG_EDGE_SETTINGS_LOC = ("body", "settings", "edge_settings")
STORE_EDGE_SETTINGS_LOC = ("body", "edge_settings")
CONFIG_FIELDS = {"name", "timezone", "opening_hours", "capacity", "occupancy_mode", "day_reset_time", "staff_roles", "edge_settings"}
PLAN_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


def _checked_edge_settings(overrides: dict[str, Any], loc: tuple[str, ...]) -> dict[str, Any]:
    """Validated edge setting overrides, or a 422 whose details point at each bad key."""
    try:
        return validate_edge_overrides(overrides)
    except UnknownEdgeSettings as exc:
        details = [{"loc": [*loc, key], "msg": UNKNOWN_EDGE_SETTING} for key in exc.keys]
        raise ValidationFailed(UNKNOWN_EDGE_SETTING, details=details) from exc
    except ValidationError as exc:
        raise validation_failed_from(exc, loc) from exc


async def _org(session: SessionDep, principal: PrincipalDep) -> Organization:
    if principal.org_id is None:
        raise NotFound("you are not a member of an organization")
    org = await session.get(Organization, principal.org_id)
    if org is None:
        raise NotFound("organization not found")
    return org


# ------------------------------------------------------------------ organization
@router.get("/org", response_model=OrganizationOut)
async def get_org(session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    return org_view(await _org(session, principal))


@router.patch("/org", response_model=OrganizationOut)
async def patch_org(body: OrgPatch, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.ORG_MANAGE)
    org = await _org(session, principal)
    data = body.model_dump(exclude_unset=True)
    changed: dict[str, Any] = {}
    if "name" in data and data["name"]:
        org.name = data["name"].strip()
        changed["name"] = org.name
    if data.get("default_locale"):
        org.default_locale = data["default_locale"]
        changed["default_locale"] = org.default_locale
    notify_edges = False
    if body.settings is not None:
        patch = body.settings.model_dump(exclude_unset=True)
        current = dict(org.settings or {})
        edge_overrides = patch.pop("edge_settings", None)
        flags = patch.pop("feature_flags", None)
        merged = {**current, **{k: v for k, v in patch.items() if v is not None}}
        try:
            validated = OrgSettingsModel.model_validate(merged).model_dump()
        except ValidationError as exc:
            raise validation_failed_from(exc, ("body", "settings")) from exc
        new_settings = {**current, **validated}
        if edge_overrides is not None:
            new_settings["edge_settings"] = _checked_edge_settings(edge_overrides, ORG_EDGE_SETTINGS_LOC)
            notify_edges = True
        if flags is not None:
            known = feature_flags(None)
            unknown = sorted(set(flags) - set(known))
            if unknown:
                raise BadRequest(f"unknown feature flags: {', '.join(unknown)}")
            new_settings["feature_flags"] = {**(current.get("feature_flags") or {}), **flags}
            notify_edges = True
        if "staff_roles" in patch:
            notify_edges = True
        org.settings = new_settings
        changed["settings"] = patch | ({"edge_settings": edge_overrides} if edge_overrides is not None else {}) | ({"feature_flags": flags} if flags is not None else {})
    audit.record(session, principal=principal, action="org.update", resource_type="organization", resource_id=org.id, details=changed, request=request)
    await session.commit()
    if notify_edges:
        await ctx.config_notifier.schedule_org(session, org.id)
    return org_view(org)


# ------------------------------------------------------------------ regions
async def _region_out(session: SessionDep, regions: list[Region]) -> list[dict[str, Any]]:
    counts = dict(
        (
            await session.execute(
                select(Store.region_id, func.count()).where(Store.region_id.in_([r.id for r in regions]), Store.deleted_at.is_(None)).group_by(Store.region_id)
            )
        ).all()
    ) if regions else {}
    return [{"id": r.id, "name": r.name, "store_count": int(counts.get(r.id, 0))} for r in regions]


@router.get("/regions", response_model=list[RegionOut])
async def list_regions(session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    if principal.org_id is None:
        return []
    regions = list((await session.execute(select(Region).where(Region.org_id == principal.org_id).order_by(Region.name))).scalars())
    return await _region_out(session, regions)


@router.post("/regions", response_model=RegionOut, status_code=201)
async def create_region(body: RegionIn, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.STORES_MANAGE)
    region = Region(id=uuid.uuid4(), org_id=principal.org_id, name=body.name.strip())
    session.add(region)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise Duplicate("a region with this name already exists") from exc
    return {"id": region.id, "name": region.name, "store_count": 0}


async def _region(session: SessionDep, principal: PrincipalDep, region_id: uuid.UUID) -> Region:
    region = await session.get(Region, region_id)
    if region is None or region.org_id != principal.org_id:
        raise NotFound("region not found")
    return region


@router.patch("/regions/{region_id}", response_model=RegionOut)
async def update_region(region_id: uuid.UUID, body: RegionIn, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.STORES_MANAGE)
    region = await _region(session, principal, region_id)
    region.name = body.name.strip()
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise Duplicate("a region with this name already exists") from exc
    return (await _region_out(session, [region]))[0]


@router.delete("/regions/{region_id}", status_code=204)
async def delete_region(region_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> Response:
    principal.require_org(Perm.STORES_MANAGE)
    region = await _region(session, principal, region_id)
    attached = (await session.execute(select(func.count()).select_from(Store).where(Store.region_id == region.id, Store.deleted_at.is_(None)))).scalar_one()
    if attached:
        raise Conflict(f"{attached} store(s) are still attached to this region")
    await session.delete(region)
    await session.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ stores
@router.get("/stores", response_model=list[StoreOut])
async def list_stores(session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    if not principal.store_ids:
        return []
    stores = list(
        (await session.execute(select(Store).where(Store.id.in_(principal.store_ids), Store.deleted_at.is_(None)).order_by(Store.name))).scalars()
    )
    return await store_views(session, stores)


def _store_values(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    if "opening_hours" in out and out["opening_hours"] is not None:
        out["opening_hours"] = [dict(w) for w in out["opening_hours"]]
    if "edge_settings" in out and out["edge_settings"] is not None:
        out["edge_settings"] = _checked_edge_settings(out["edge_settings"], STORE_EDGE_SETTINGS_LOC)
    return out


@router.post("/stores", response_model=StoreOut, status_code=201)
async def create_store(body: StoreCreate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    if body.region_id is not None:
        await _region(session, principal, body.region_id)
        if not principal.can_region(Perm.STORES_MANAGE, body.region_id):
            principal.require_org(Perm.STORES_MANAGE)
    else:
        principal.require_org(Perm.STORES_MANAGE)
    org = await _org(session, principal)
    data = _store_values(body.model_dump(exclude_unset=True))
    store = Store(
        id=uuid.uuid4(),
        org_id=org.id,
        region_id=data.get("region_id"),
        name=data["name"].strip(),
        code=data["code"].strip(),
        address=data.get("address"),
        timezone=data.get("timezone") or (org.settings or {}).get("default_timezone") or "Asia/Jakarta",
        opening_hours=data.get("opening_hours") or [],
        capacity=data.get("capacity"),
        occupancy_mode=data.get("occupancy_mode") or "hybrid",
        day_reset_time=data.get("day_reset_time") or "04:00",
        staff_roles=data.get("staff_roles") or [],
        edge_settings=data.get("edge_settings") or {},
    )
    session.add(store)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Duplicate(f"a store with code {body.code!r} already exists") from exc
    add_template_rules(session, org_id=org.id, store_id=store.id, created_by="system", locale=org.default_locale or "id")
    audit.record(session, principal=principal, action="store.create", resource_type="store", resource_id=store.id, store_id=store.id, details={"name": store.name, "code": store.code}, request=request)
    await session.commit()
    return (await store_views(session, [store]))[0]


@router.get("/stores/{store_id}", response_model=StoreOut)
async def get_store(store_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    store = await load_store(session, principal, store_id)
    return (await store_views(session, [store]))[0]


@router.patch("/stores/{store_id}", response_model=StoreOut)
async def update_store(store_id: uuid.UUID, body: StoreUpdate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.STORES_MANAGE)
    data = _store_values(body.model_dump(exclude_unset=True))
    if "region_id" in data and data["region_id"] is not None:
        await _region(session, principal, data["region_id"])
    for key, value in data.items():
        if key in ("name", "code") and value is None:
            continue
        if key == "timezone" and value is None:
            continue
        if key in ("opening_hours", "staff_roles", "edge_settings") and value is None:
            value = [] if key != "edge_settings" else {}
        if key == "occupancy_mode" and value is None:
            continue
        if key == "day_reset_time" and value is None:
            continue
        setattr(store, key, value)
    audit.record(session, principal=principal, action="store.update", resource_type="store", resource_id=store.id, store_id=store.id, details={"fields": sorted(data)}, request=request)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise Duplicate("a store with this code already exists") from exc
    if CONFIG_FIELDS & set(data):
        ctx.config_notifier.schedule([store.id])
    return (await store_views(session, [store]))[0]


@router.delete("/stores/{store_id}", status_code=204)
async def delete_store(store_id: uuid.UUID, request: Request, session: SessionDep, principal: PrincipalDep) -> Response:
    store = await load_store(session, principal, store_id, Perm.STORES_MANAGE)
    store.deleted_at = utcnow()
    for device in (await session.execute(select(EdgeDevice).where(EdgeDevice.store_id == store.id, EdgeDevice.revoked_at.is_(None)))).scalars():
        device.revoked_at = utcnow()
    audit.record(session, principal=principal, action="store.delete", resource_type="store", resource_id=store.id, store_id=store.id, request=request)
    await session.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ floors
def plan_url(ctx: CtxDep, floor: Floor, uid: uuid.UUID | None) -> str | None:
    if not floor.plan_key:
        return None
    token, _ = ctx.media.issue(
        floor.plan_key,
        content_type=floor.plan_content_type or "image/png",
        ttl_seconds=ctx.settings.plan_url_ttl_seconds,
        uid=str(uid) if uid else None,
        purpose="plan",
    )
    return ctx.media.url_for(token)


async def _floor(session: SessionDep, principal: PrincipalDep, floor_id: uuid.UUID, *perms: str) -> tuple[Floor, Store]:
    floor = await session.get(Floor, floor_id)
    if floor is None or floor.deleted_at is not None:
        raise NotFound("floor not found")
    store = await load_store(session, principal, floor.store_id, *perms)
    return floor, store


@router.get("/stores/{store_id}/floors", response_model=list[FloorOut])
async def list_floors(store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    await load_store(session, principal, store_id)
    floors = (await session.execute(select(Floor).where(Floor.store_id == store_id, Floor.deleted_at.is_(None)).order_by(Floor.level, Floor.name))).scalars()
    return [floor_view(f, plan_url(ctx, f, principal.id)) for f in floors]


@router.post("/stores/{store_id}/floors", response_model=FloorOut, status_code=201)
async def create_floor(store_id: uuid.UUID, body: FloorCreate, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, store_id, Perm.STORES_MANAGE)
    floor = Floor(id=uuid.uuid4(), store_id=store_id, **body.model_dump())
    session.add(floor)
    await session.commit()
    ctx.config_notifier.schedule([store_id])
    return floor_view(floor, None)


@router.patch("/floors/{floor_id}", response_model=FloorOut)
async def update_floor(floor_id: uuid.UUID, body: FloorUpdate, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    floor, store = await _floor(session, principal, floor_id, Perm.STORES_MANAGE)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(floor, key, value)
    await session.commit()
    ctx.config_notifier.schedule([store.id])
    return floor_view(floor, plan_url(ctx, floor, principal.id))


@router.delete("/floors/{floor_id}", status_code=204)
async def delete_floor(floor_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> Response:
    floor, store = await _floor(session, principal, floor_id, Perm.STORES_MANAGE)
    floor.deleted_at = utcnow()
    from app.services.edge_config import project_zone
    from app.models import Zone

    cams = (await session.execute(select(Camera).where(Camera.floor_id == floor.id))).scalars().all()
    for cam in cams:
        cam.floor_id = None
        if cam.calibration and str(cam.calibration.get("floor_id")) == str(floor.id):
            cam.calibration = None
            for z in (await session.execute(select(Zone).where(Zone.camera_id == cam.id))).scalars():
                z.floor_points, z.area_m2 = project_zone(z.points, z.type, None)
    await session.commit()
    ctx.config_notifier.schedule([store.id])
    return Response(status_code=204)


@router.put("/floors/{floor_id}/plan", response_model=FloorOut)
async def upload_plan(floor_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep, file: UploadFile = File(...)) -> dict[str, Any]:
    floor, _ = await _floor(session, principal, floor_id, Perm.STORES_MANAGE)
    data = await _read_limited(file, ctx.settings.max_plan_bytes)
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "").upper()
            width, height = im.size
    except (UnidentifiedImageError, OSError) as exc:
        raise BadRequest("the floor plan must be a PNG, JPEG or WebP image") from exc
    content_type = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(fmt)
    if content_type is None:
        raise BadRequest("the floor plan must be a PNG, JPEG or WebP image")
    old_key = floor.plan_key
    key = f"floors/{floor.id}/plan-{uuid.uuid4().hex[:12]}.{PLAN_TYPES[content_type]}"
    await ctx.storage.put(key, data, content_type)
    floor.plan_key, floor.plan_content_type = key, content_type
    floor.plan_width_px, floor.plan_height_px = width, height
    await session.commit()
    if old_key and old_key != key:
        try:
            await ctx.storage.delete(old_key)
        except Exception:
            log.warning("could not delete the replaced floor plan", exc_info=True, extra={"floor_id": str(floor.id)})
    return floor_view(floor, plan_url(ctx, floor, principal.id))


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise PayloadTooLarge(f"the file exceeds the {limit // (1024 * 1024)} MB limit")
        chunks.append(chunk)
    return b"".join(chunks)


# ------------------------------------------------------------------ edge devices
@router.get("/stores/{store_id}/edge-devices", response_model=list[EdgeDeviceOut])
async def list_edge_devices(store_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    await load_store(session, principal, store_id, Perm.STORES_MANAGE, Perm.HEALTH_VIEW)
    devices = (
        await session.execute(select(EdgeDevice).where(EdgeDevice.store_id == store_id, EdgeDevice.revoked_at.is_(None)).order_by(EdgeDevice.created_at))
    ).scalars()
    return [edge_device_view(d) for d in devices]


@router.post("/stores/{store_id}/edge-devices", response_model=EdgeDeviceWithToken, status_code=201)
async def create_edge_device(store_id: uuid.UUID, body: EdgeDeviceCreate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, store_id, Perm.STORES_MANAGE)
    tok = edge_tokens.generate_token()
    device = EdgeDevice(
        id=uuid.uuid4(),
        store_id=store_id,
        name=body.name.strip(),
        device_id=f"edge-{tok.prefix}",
        token_prefix=tok.prefix,
        token_hash=tok.token_hash,
    )
    session.add(device)
    audit.record(session, principal=principal, action="edge_device.create", resource_type="edge_device", resource_id=device.id, store_id=store_id, request=request)
    await session.commit()
    return {**edge_device_view(device), "token": tok.token}


async def _device(session: SessionDep, principal: PrincipalDep, device_id: uuid.UUID) -> EdgeDevice:
    device = await session.get(EdgeDevice, device_id)
    if device is None or device.revoked_at is not None:
        raise NotFound("edge device not found")
    await load_store(session, principal, device.store_id, Perm.STORES_MANAGE)
    return device


@router.post("/edge-devices/{device_id}/rotate-token", response_model=EdgeDeviceWithToken)
async def rotate_token(device_id: uuid.UUID, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    device = await _device(session, principal, device_id)
    tok = edge_tokens.generate_token()
    device.token_prefix, device.token_hash, device.token_rotated_at = tok.prefix, tok.token_hash, utcnow()
    audit.record(session, principal=principal, action="edge_device.rotate_token", resource_type="edge_device", resource_id=device.id, store_id=device.store_id, request=request)
    await session.commit()
    return {**edge_device_view(device), "token": tok.token}


@router.delete("/edge-devices/{device_id}", status_code=204)
async def delete_edge_device(device_id: uuid.UUID, request: Request, session: SessionDep, principal: PrincipalDep) -> Response:
    device = await _device(session, principal, device_id)
    device.revoked_at = utcnow()
    audit.record(session, principal=principal, action="edge_device.delete", resource_type="edge_device", resource_id=device.id, store_id=device.store_id, request=request)
    await session.commit()
    return Response(status_code=204)
