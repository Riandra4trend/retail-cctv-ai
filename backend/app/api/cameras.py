"""Cameras (CV-FR-01..05; docs/api.md section 4)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import select

from cctv_contracts.commands import CameraRefPayload, CommandType, DiscoverPayload, DiscoverResult, ProbeCameraPayload, ProbeResult
from cctv_contracts.geometry import GeometryError, validate_polygon

from app.auth.permissions import Perm
from app.errors import BadRequest, EdgeError, InvalidGeometry, NotFound
from app.messages import EDGE_INVALID_DISCOVERY, EDGE_INVALID_PROBE, edge_failure_message
from app.models import Camera, Floor, Zone, ZoneVersion, utcnow
from app.schemas.cameras import CalibrationIn, CalibrationOut, CameraCreate, CameraOut, CameraUpdate, DiscoverIn, PrivacyMasksIn, ProbeIn
from app.schemas.common import OkOut
from app.services import audit, secrets
from app.services.calibration import calibration_json, compute_calibration
from app.services.edge_config import project_zone
from app.services.views import camera_view

from .deps import CtxDep, LocaleDep, PrincipalDep, SessionDep, load_store

log = logging.getLogger(__name__)
router = APIRouter(tags=["cameras"])


async def get_camera(session: SessionDep, principal: PrincipalDep, camera_id: uuid.UUID, *perms: str) -> Camera:
    cam = await session.get(Camera, camera_id)
    if cam is None or cam.deleted_at is not None:
        raise NotFound("camera not found")
    await load_store(session, principal, cam.store_id, *perms)
    return cam


async def _floor_of_store(session: SessionDep, floor_id: uuid.UUID, store_id: uuid.UUID) -> Floor:
    floor = await session.get(Floor, floor_id)
    if floor is None or floor.deleted_at is not None or floor.store_id != store_id:
        raise BadRequest("floor_id must reference a floor of the camera's store")
    return floor


async def _reproject_zones(session: SessionDep, cam: Camera) -> None:
    zones = (await session.execute(select(Zone).where(Zone.camera_id == cam.id, Zone.active.is_(True)))).scalars().all()
    for z in zones:
        z.floor_points, z.area_m2 = project_zone(z.points, z.type, cam.calibration)
        ver = (
            await session.execute(select(ZoneVersion).where(ZoneVersion.zone_id == z.id, ZoneVersion.version == z.version))
        ).scalar_one_or_none()
        if ver is not None:
            ver.floor_points = z.floor_points


@router.get("/cameras", response_model=list[CameraOut])
async def list_cameras(session: SessionDep, principal: PrincipalDep, store_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    if store_id is not None:
        await load_store(session, principal, store_id)
        store_ids = [store_id]
    else:
        store_ids = list(principal.store_ids)
    if not store_ids:
        return []
    cams = (
        await session.execute(select(Camera).where(Camera.store_id.in_(store_ids), Camera.deleted_at.is_(None)).order_by(Camera.name))
    ).scalars()
    return [camera_view(c) for c in cams]


@router.post("/cameras", response_model=CameraOut, status_code=201)
async def create_camera(body: CameraCreate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, body.store_id, Perm.CAMERAS_MANAGE)
    if body.floor_id is not None:
        await _floor_of_store(session, body.floor_id, body.store_id)
    cam = Camera(
        id=uuid.uuid4(),
        store_id=body.store_id,
        floor_id=body.floor_id,
        name=body.name.strip(),
        stream_url_enc=secrets.encrypt(body.stream_url),
        stream_url_masked=secrets.mask_url(body.stream_url),
        enabled=body.enabled,
        analysis_fps=body.analysis_fps,
        ptz=body.ptz,
        onvif_xaddr=body.onvif_xaddr,
        status="unknown" if body.enabled else "disabled",
        health_flags=[],
        privacy_masks=[],
        overlaps_with=[],
    )
    session.add(cam)
    audit.record(session, principal=principal, action="camera.create", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"name": cam.name, "stream_url": cam.stream_url_masked}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return camera_view(cam)


@router.get("/cameras/{camera_id}", response_model=CameraOut)
async def read_camera(camera_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    return camera_view(await get_camera(session, principal, camera_id))


@router.patch("/cameras/{camera_id}", response_model=CameraOut)
async def update_camera(camera_id: uuid.UUID, body: CameraUpdate, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    data = body.model_dump(exclude_unset=True)
    if "stream_url" in data and data["stream_url"]:
        cam.stream_url_enc = secrets.encrypt(data["stream_url"])
        cam.stream_url_masked = secrets.mask_url(data["stream_url"])
        cam.status = "unknown" if cam.enabled else "disabled"
    if data.get("name"):
        cam.name = data["name"].strip()
    if "floor_id" in data:
        new_floor = data["floor_id"]
        if new_floor is not None:
            await _floor_of_store(session, new_floor, cam.store_id)
        if cam.calibration and str(cam.calibration.get("floor_id")) != str(new_floor):
            cam.calibration = None
            await _reproject_zones(session, cam)
        cam.floor_id = new_floor
    if "enabled" in data and data["enabled"] is not None:
        cam.enabled = data["enabled"]
        cam.status = "disabled" if not cam.enabled else ("unknown" if cam.status == "disabled" else cam.status)
    for key in ("analysis_fps", "ptz"):
        if data.get(key) is not None:
            setattr(cam, key, data[key])
    if "onvif_xaddr" in data:
        cam.onvif_xaddr = data["onvif_xaddr"]
    if "overlaps_with" in data and data["overlaps_with"] is not None:
        ids = [i for i in dict.fromkeys(data["overlaps_with"]) if i != cam.id]
        if ids:
            found = set(
                (await session.execute(select(Camera.id).where(Camera.id.in_(ids), Camera.store_id == cam.store_id, Camera.deleted_at.is_(None)))).scalars()
            )
            missing = [str(i) for i in ids if i not in found]
            if missing:
                raise BadRequest(f"overlaps_with must reference cameras of the same store: {', '.join(missing)}")
        cam.overlaps_with = [str(i) for i in ids]
    cam.updated_at = utcnow()
    details = {k: (secrets.mask_url(v) if k == "stream_url" and v else v) for k, v in data.items() if k != "overlaps_with"}
    audit.record(session, principal=principal, action="camera.update", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"fields": sorted(data), "values": {k: str(v) for k, v in details.items()}}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return camera_view(cam)


@router.delete("/cameras/{camera_id}", status_code=204)
async def delete_camera(camera_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> Response:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    now = utcnow()
    cam.deleted_at = now
    cam.enabled = False
    cam.status = "disabled"
    zones = (await session.execute(select(Zone).where(Zone.camera_id == cam.id, Zone.active.is_(True)))).scalars().all()
    for z in zones:
        z.active = False
        ver = (await session.execute(select(ZoneVersion).where(ZoneVersion.zone_id == z.id, ZoneVersion.valid_to.is_(None)))).scalars().all()
        for v in ver:
            v.valid_to = now
    audit.record(session, principal=principal, action="camera.delete", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"zones_deactivated": len(zones)}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return Response(status_code=204)


# ------------------------------------------------------------------ via the edge box
@router.post("/stores/{store_id}/cameras/discover", response_model=list[dict[str, Any]])
async def discover(store_id: uuid.UUID, body: DiscoverIn, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    await load_store(session, principal, store_id, Perm.CAMERAS_MANAGE)
    payload = DiscoverPayload(timeout_seconds=body.timeout_seconds or 4.0, username=body.username, password=body.password)
    data = await ctx.commands.call(
        store_id, CommandType.DISCOVER_ONVIF, payload.model_dump(mode="json"), timeout=payload.timeout_seconds + ctx.settings.discover_extra_timeout_seconds
    )
    try:
        result = DiscoverResult.model_validate(data)
    except Exception as exc:
        log.warning("invalid discovery result from the edge box", exc_info=True, extra={"store_id": str(store_id)})
        raise EdgeError(EDGE_INVALID_DISCOVERY) from exc
    return [c.model_dump(mode="json") for c in result.cameras]


@router.post("/stores/{store_id}/cameras/probe", response_model=ProbeResult)
async def probe(store_id: uuid.UUID, body: ProbeIn, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, store_id, Perm.CAMERAS_MANAGE)
    payload = ProbeCameraPayload(url=body.url)
    reply = await ctx.commands.send(store_id, CommandType.PROBE_CAMERA, payload.model_dump(mode="json"), timeout=payload.timeout_seconds + 4)
    if not reply.ok and not reply.data:
        log.warning("camera probe failed on the edge box", extra={"store_id": str(store_id), "edge_code": reply.code, "edge_error": reply.error})
        return ProbeResult(ok=False, error=edge_failure_message(reply.code)).model_dump()
    try:
        return ProbeResult.model_validate(reply.data).model_dump()
    except Exception as exc:
        log.warning("invalid probe result from the edge box", exc_info=True, extra={"store_id": str(store_id)})
        raise EdgeError(EDGE_INVALID_PROBE) from exc


@router.get("/cameras/{camera_id}/snapshot", response_class=Response, responses={200: {"content": {"image/jpeg": {}}}})
async def snapshot(
    camera_id: uuid.UUID,
    request: Request,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    masked: bool = True,
    width: int = Query(1280, ge=160, le=3840),
) -> Response:
    cam = await get_camera(session, principal, camera_id)
    if masked:
        principal.require_store(cam.store_id, Perm.LIVE_VIEW, Perm.CAMERAS_MANAGE)
    else:
        principal.require_store(cam.store_id, Perm.CAMERAS_MANAGE)
    jpeg, _ = await ctx.commands.snapshot(cam.store_id, cam.id, width=width, masked=masked)
    audit.record(session, principal=principal, action="snapshot.live", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"masked": masked, "width": width}, request=request)
    await session.commit()
    return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.put("/cameras/{camera_id}/privacy-masks", response_model=CameraOut)
async def put_privacy_masks(camera_id: uuid.UUID, body: PrivacyMasksIn, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    masks = []
    for i, poly in enumerate(body.masks):
        try:
            masks.append([list(p) for p in validate_polygon(poly, min_area=1e-5)])
        except GeometryError as exc:
            raise InvalidGeometry(f"mask {i + 1}: {exc}", details={"index": i}) from exc
    cam.privacy_masks = masks
    cam.updated_at = utcnow()
    audit.record(session, principal=principal, action="privacy_masks.update", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"masks": len(masks)}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return camera_view(cam)


async def _calibration(session: SessionDep, cam: Camera, body: CalibrationIn, by: str | None, locale: str, save: bool) -> dict[str, Any]:
    floor = await _floor_of_store(session, body.floor_id, cam.store_id)
    return compute_calibration(
        floor_id=floor.id,
        floor_width_m=floor.width_m,
        floor_height_m=floor.height_m,
        image_points=body.image_points,
        floor_points=body.floor_points,
        calibrated_at=utcnow() if save else None,
        calibrated_by=by if save else None,
        locale=locale,
    )


@router.post("/cameras/{camera_id}/calibration/preview", response_model=CalibrationOut)
async def preview_calibration(camera_id: uuid.UUID, body: CalibrationIn, locale: LocaleDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    return await _calibration(session, cam, body, None, locale, save=False)


@router.put("/cameras/{camera_id}/calibration", response_model=CameraOut)
async def save_calibration(camera_id: uuid.UUID, body: CalibrationIn, request: Request, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    calib = await _calibration(session, cam, body, principal.user.email, locale, save=True)
    cam.calibration = calibration_json(calib)
    cam.floor_id = body.floor_id
    cam.updated_at = utcnow()
    await _reproject_zones(session, cam)
    audit.record(session, principal=principal, action="calibration.update", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"floor_id": str(body.floor_id), "points": len(body.image_points), "rmse_m": calib["rmse_m"]}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return camera_view(cam)


@router.delete("/cameras/{camera_id}/calibration", response_model=CameraOut)
async def delete_calibration(camera_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    cam.calibration = None
    cam.updated_at = utcnow()
    await _reproject_zones(session, cam)
    audit.record(session, principal=principal, action="calibration.update", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"removed": True}, request=request)
    await session.commit()
    ctx.config_notifier.schedule([cam.store_id])
    return camera_view(cam)


@router.post("/cameras/{camera_id}/reset-reference", response_model=OkOut)
async def reset_reference(camera_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    cam = await get_camera(session, principal, camera_id, Perm.CAMERAS_MANAGE)
    reply = await ctx.commands.send(cam.store_id, CommandType.RESET_CAMERA_REFERENCE, CameraRefPayload(camera_id=cam.id).model_dump(mode="json"))
    audit.record(session, principal=principal, action="camera.update", resource_type="camera", resource_id=cam.id, store_id=cam.store_id, details={"reset_reference": reply.ok}, request=request)
    await session.commit()
    return {"ok": reply.ok}
