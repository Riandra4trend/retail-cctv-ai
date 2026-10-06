"""Build the ``EdgeConfig`` document for a store and notify edges after changes.

The version is the content hash from ``EdgeConfig.with_version()``; ``GET /edge/config`` answers
304 when the edge already has it. After any relevant write a debounced (about 2 s)
``config_changed`` command is sent to the store's edge so it reloads immediately instead of
waiting for its 30 s poll.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable
from datetime import time
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.commands import CommandType, ConfigChangedPayload
from cctv_contracts.config import CameraConfig, EdgeConfig, FloorConfig, ShiftConfig, StoreConfig, ZoneConfig
from cctv_contracts.geometry import polygon_area, polygon_to_floor
from cctv_contracts.rules import METRICS, RuleDefinition, RuleMetric

from app.models import Camera, Floor, Organization, Rule, Shift, Store, Zone, utcnow

from . import secrets
from .org_settings import feature_flags, merged_edge_settings, org_settings, parse_local_time
from .rule_store import rule_applies_to_store, rule_to_spec

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)


def project_zone(points: list[Any], zone_type: str, calibration: dict[str, Any] | None) -> tuple[list[list[float]] | None, float | None]:
    """Floor projection (metres) and area of a zone through its camera's homography."""
    if not calibration or not calibration.get("homography"):
        return None, None
    try:
        projected = polygon_to_floor(calibration["homography"], [tuple(p) for p in points])
    except Exception:
        return None, None
    if projected is None:
        return None, None
    floor_pts = [[round(x, 4), round(y, 4)] for x, y in projected]
    if zone_type == "entrance_line" or len(floor_pts) < 3:
        return floor_pts, None
    area = polygon_area(projected)
    return floor_pts, (round(area, 3) if area > 0 else None)


def store_windows(store: Store) -> list[dict[str, Any]]:
    return list(store.opening_hours or [])


def _time(value: str) -> time:
    return parse_local_time(value)


async def build_edge_config(session: AsyncSession, store: Store) -> EdgeConfig:
    org = await session.get(Organization, store.org_id)
    org_raw = org.settings if org else {}
    org_cfg = org_settings(org_raw)
    floors = (
        await session.execute(select(Floor).where(Floor.store_id == store.id, Floor.deleted_at.is_(None)).order_by(Floor.level, Floor.name))
    ).scalars().all()
    floor_ids = {f.id for f in floors}
    cameras = (
        await session.execute(
            select(Camera)
            .where(Camera.store_id == store.id, Camera.deleted_at.is_(None), Camera.enabled.is_(True))
            .order_by(Camera.name)
        )
    ).scalars().all()
    camera_ids = {c.id for c in cameras}
    zones = (
        await session.execute(
            select(Zone).where(Zone.store_id == store.id, Zone.active.is_(True)).order_by(Zone.created_at, Zone.id)
        )
    ).scalars().all()
    zones = [z for z in zones if z.camera_id in camera_ids]
    zone_ids = {z.id for z in zones}
    shifts = (
        await session.execute(
            select(Shift).where(Shift.store_id == store.id, Shift.active.is_(True), Shift.deleted_at.is_(None)).order_by(Shift.start, Shift.name)
        )
    ).scalars().all()
    rules = (
        await session.execute(
            select(Rule)
            .where(Rule.org_id == store.org_id, Rule.deleted_at.is_(None), Rule.enabled.is_(True))
            .where((Rule.store_id == store.id) | (Rule.store_id.is_(None)))
            .order_by(Rule.created_at, Rule.id)
        )
    ).scalars().all()
    flags = feature_flags(org_raw)

    camera_cfgs: list[CameraConfig] = []
    for cam in cameras:
        try:
            url = secrets.decrypt(cam.stream_url_enc)
        except ValueError:
            log.error("camera %s stream URL cannot be decrypted; skipping it in the edge config", cam.id)
            continue
        homography = (cam.calibration or {}).get("homography") if cam.calibration else None
        calib_floor = (cam.calibration or {}).get("floor_id") if cam.calibration else None
        floor_id = cam.floor_id if cam.floor_id in floor_ids else None
        if homography and calib_floor and floor_id and str(floor_id) != str(calib_floor):
            homography = None  # calibration belongs to another floor
        camera_cfgs.append(
            CameraConfig(
                id=cam.id,
                name=cam.name,
                stream_url=url,
                enabled=cam.enabled,
                analysis_fps=cam.analysis_fps,
                floor_id=floor_id,
                homography=homography if floor_id else None,
                privacy_masks=[[tuple(p) for p in poly] for poly in (cam.privacy_masks or [])],
                ptz=cam.ptz,
                overlaps_with=[uuid.UUID(str(o)) for o in (cam.overlaps_with or []) if _is_uuid(o) and uuid.UUID(str(o)) in camera_ids],
            )
        )
    included_cameras = {c.id for c in camera_cfgs}

    zone_cfgs: list[ZoneConfig] = []
    for z in zones:
        if z.camera_id not in included_cameras:
            continue
        try:
            zone_cfgs.append(
                ZoneConfig(
                    id=z.id,
                    version=z.version,
                    camera_id=z.camera_id,
                    name=z.name,
                    type=z.type,
                    points=[tuple(p) for p in z.points],
                    in_side=z.in_side,  # type: ignore[arg-type]
                    counting_group=z.counting_group,
                    capacity=z.capacity,
                    floor_points=[tuple(p) for p in z.floor_points] if z.floor_points else None,
                    area_m2=z.area_m2,
                    role=z.role,
                    is_table=z.is_table,
                    seats=z.seats,
                    phone_exempt=z.phone_exempt,
                )
            )
        except Exception:
            log.exception("zone %s is invalid; skipping it in the edge config", z.id)
    included_zones = {z.id for z in zone_cfgs}

    shift_cfgs: list[ShiftConfig] = []
    for s in shifts:
        zids = [uuid.UUID(str(z)) for z in s.zone_ids if _is_uuid(z) and uuid.UUID(str(z)) in included_zones]
        if not zids:
            continue
        shift_cfgs.append(
            ShiftConfig(
                id=s.id,
                name=s.name,
                role=s.role,
                zone_ids=zids,
                days=s.days,
                start=_time(s.start),
                end=_time(s.end),
                breaks=[{"start": _time(b["start"]), "end": _time(b["end"])} for b in (s.breaks or [])],
                required_staff=s.required_staff,
            )
        )

    rule_defs: list[RuleDefinition] = []
    for r in rules:
        if not rule_applies_to_store(r, store.id):
            continue
        spec = rule_to_spec(r)
        if spec is None:
            continue
        flag = METRICS[RuleMetric(spec.metric)].feature_flag
        if flag and not flags.get(flag, False):
            continue
        rule_defs.append(RuleDefinition(id=r.id, version=r.version, **spec.model_dump()))

    store_cfg = StoreConfig(
        id=store.id,
        org_id=store.org_id,
        name=store.name,
        timezone=store.timezone,
        opening_hours=store_windows(store),
        capacity=store.capacity,
        occupancy_mode=store.occupancy_mode,  # type: ignore[arg-type]
        day_reset_time=_time(store.day_reset_time),
        floors=[FloorConfig(id=f.id, name=f.name, level=f.level, width_m=f.width_m, height_m=f.height_m) for f in floors],
        staff_roles=store.staff_roles or org_cfg.staff_roles,
    )
    config = EdgeConfig(
        generated_at=utcnow(),
        store=store_cfg,
        cameras=camera_cfgs,
        zones=zone_cfgs,
        shifts=shift_cfgs,
        rules=rule_defs,
        settings=merged_edge_settings(org_raw, store.edge_settings),
    )
    return config.with_version()


def _is_uuid(value: object) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def etag_matches(if_none_match: str | None, version: str) -> bool:
    if not if_none_match:
        return False
    for part in if_none_match.split(","):
        tag = part.strip()
        if tag == "*":
            return True
        if tag.startswith("W/"):
            tag = tag[2:]
        if tag.strip('"') == version:
            return True
    return False


class ConfigNotifier:
    """Debounced ``config_changed`` notifications per store."""

    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self._timers: dict[uuid.UUID, asyncio.TimerHandle] = {}
        self._inflight: set[asyncio.Task[None]] = set()

    def schedule(self, store_ids: Iterable[uuid.UUID]) -> None:
        delay = max(0.0, self.ctx.settings.config_changed_debounce_seconds)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - called outside a loop (CLI)
            return
        for sid in set(store_ids):
            old = self._timers.pop(sid, None)
            if old is not None:
                old.cancel()
            self._timers[sid] = loop.call_later(delay, self._fire, sid)

    async def schedule_org(self, session: AsyncSession, org_id: uuid.UUID) -> None:
        ids = (await session.execute(select(Store.id).where(Store.org_id == org_id, Store.deleted_at.is_(None)))).scalars().all()
        self.schedule(ids)

    def _fire(self, store_id: uuid.UUID) -> None:
        self._timers.pop(store_id, None)
        task = asyncio.create_task(self._notify(store_id), name=f"config-changed-{store_id}")
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)

    async def _notify(self, store_id: uuid.UUID) -> None:
        try:
            async with self.ctx.db.session() as session:
                store = await session.get(Store, store_id)
                if store is None or store.deleted_at is not None:
                    return
                version = (await build_edge_config(session, store)).version
            await self.ctx.commands.notify(
                store_id, CommandType.CONFIG_CHANGED, ConfigChangedPayload(version=version).model_dump(mode="json")
            )
        except Exception:
            log.exception("config_changed notification for store %s failed", store_id)

    @property
    def pending(self) -> int:
        return len(self._timers) + len(self._inflight)

    async def flush(self) -> None:
        """Fire pending notifications now (tests, shutdown)."""
        for sid, handle in list(self._timers.items()):
            handle.cancel()
            self._fire(sid)
        if self._inflight:
            await asyncio.gather(*list(self._inflight), return_exceptions=True)

    def cancel_all(self) -> None:
        for handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
