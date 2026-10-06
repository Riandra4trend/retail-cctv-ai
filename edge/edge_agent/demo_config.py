"""Demo store configuration built from :data:`cctv_contracts.demo.DEMO_SCENE`.

Used by ``simulate``, the tests and standalone demo runs (``EDGE_DEMO_STORE``). Ids are stable
(``uuid5``) so repeated runs produce the same store/camera/zone/rule ids. Cameras use
``sim://<camera_key>`` stream URLs and the pinhole calibration (``PinholeCamera.homography()``);
zones are the scene's floor polygons projected into each responsible camera
(``DEMO_SCENE.zone_image_points``).

Two details are derived from geometry rather than copied from the scene:

* an entrance line's ``in_side`` is the side of A->B (on screen) where the store interior
  projects – the demo scene's default ``"right"`` is wrong for ``cam_entrance`` (see
  ``edge/CONTRACT_NOTES.md``);
* a ``device`` zone around the cashier's POS tablet (CV-FR-42) is added on the camera covering
  the counter, from the tablet's projected 3D box.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time

import numpy as np
from cctv_contracts.config import EdgeConfig, EdgeSettings
from cctv_contracts.demo import DEMO_SCENE, DEMO_STORES, DemoScene
from cctv_contracts.enums import OccupancyMode, ZoneType
from cctv_contracts.geometry import line_side, polygon_area
from cctv_contracts.rules import RULE_TEMPLATES, RuleDefinition

DEMO_NAMESPACE = uuid.UUID("0b4f7a52-3c1e-4f39-9d2b-6a7e1c5d8f10")
ORG_KEY = "kopi-senja"

DEMO_RULE_KEYS: tuple[str, ...] = (
    "employee_outside_zone",
    "employee_phone_use",
    "store_occupancy_high",
    "outside_food",
    "queue_long",
    "work_zone_unstaffed",
    "customer_in_staff_area",
    "camera_offline",
    "camera_blocked",
    "camera_moved",
    "camera_low_light",
)

# Inside reference points (floor metres) used to orient entrance lines per camera.
_INTERIOR_POINT = (2.0, 7.0)
_POS_TABLET_BOX = ((7.15, 7.45), (2.0, 2.08), (1.05, 1.27))


def demo_id(*parts: str) -> uuid.UUID:
    return uuid.uuid5(DEMO_NAMESPACE, ":".join(parts))


def _store_meta(store_key: str) -> dict[str, object]:
    for s in DEMO_STORES:
        if s["key"] == store_key:
            return s
    raise KeyError(f"unknown demo store {store_key!r}; choose from {[s['key'] for s in DEMO_STORES]}")


def _device_zone_points(scene: DemoScene, camera_key: str) -> list[tuple[float, float]] | None:
    cam = scene.camera(camera_key).camera
    (x0, x1), (y0, y1), (z0, z1) = _POS_TABLET_BOX
    corners = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
    uv, valid = cam.project(corners)
    if not valid.all():
        return None
    u1, v1 = uv.min(axis=0)
    u2, v2 = uv.max(axis=0)
    pad_u = max(0.01, (u2 - u1) * 0.6)
    pad_v = max(0.01, (v2 - v1) * 0.6)
    u1, u2 = max(0.0, u1 - pad_u), min(1.0, u2 + pad_u)
    v1, v2 = max(0.0, v1 - pad_v), min(1.0, v2 + pad_v)
    if u2 - u1 < 0.005 or v2 - v1 < 0.005 or u1 >= 1.0 or v1 >= 1.0 or u2 <= 0.0 or v2 <= 0.0:
        return None
    return [(round(u1, 5), round(v1, 5)), (round(u2, 5), round(v1, 5)), (round(u2, 5), round(v2, 5)), (round(u1, 5), round(v2, 5))]


def build_demo_config(
    store_key: str = "kemang",
    *,
    scene: DemoScene = DEMO_SCENE,
    analysis_fps: float = 5.0,
    settings: EdgeSettings | None = None,
    privacy_mask: bool = True,
    rule_keys: tuple[str, ...] = DEMO_RULE_KEYS,
    generated_at: datetime | None = None,
) -> EdgeConfig:
    meta = _store_meta(store_key)
    store_id = demo_id("store", store_key)
    floor_id = demo_id("floor", store_key, "ground")
    cameras = []
    zones = []
    zone_ids: dict[str, uuid.UUID] = {}
    cam_ids = {c.key: demo_id("camera", store_key, c.key) for c in scene.cameras}
    # Overlap hints: cameras that see a meaningful common floor area.
    xs = np.arange(0.25, scene.width_m, 0.5)
    ys = np.arange(0.25, scene.height_m, 0.5)
    grid = np.array([(x, y) for x in xs for y in ys])
    visible = {}
    for c in scene.cameras:
        uv, valid = c.camera.floor_to_image(grid)
        visible[c.key] = valid & (uv[:, 0] >= 0) & (uv[:, 0] <= 1) & (uv[:, 1] >= 0) & (uv[:, 1] <= 1)
    for c in scene.cameras:
        overlaps = [cam_ids[o.key] for o in scene.cameras if o.key != c.key and int((visible[c.key] & visible[o.key]).sum()) >= 20]
        masks = []
        if privacy_mask and c.key == "cam_seating":
            masks = [[(0.0, 0.0), (0.12, 0.0), (0.12, 0.08), (0.0, 0.08)]]  # window glare / neighbour's sign
        cameras.append(
            {
                "id": cam_ids[c.key],
                "name": c.name,
                "stream_url": f"sim://{c.key}",
                "enabled": True,
                "analysis_fps": analysis_fps,
                "floor_id": floor_id,
                "homography": c.camera.homography(),
                "privacy_masks": masks,
                "overlaps_with": overlaps,
            }
        )
        for zkey in c.zone_keys:
            dz = scene.zone(zkey)
            pts = scene.zone_image_points(c.key, zkey)
            if pts is None:
                continue
            zid = demo_id("zone", store_key, c.key, zkey)
            zone_ids[zkey] = zid
            item: dict[str, object] = {
                "id": zid,
                "version": 1,
                "camera_id": cam_ids[c.key],
                "name": dz.name,
                "type": dz.type,
                "points": pts,
                "counting_group": dz.counting_group,
                "capacity": dz.capacity,
                "floor_points": list(dz.floor_points),
                "role": dz.role,
                "is_table": dz.is_table,
                "seats": dz.seats,
            }
            if dz.type.is_line:
                inside_uv, ok = c.camera.floor_to_image([_INTERIOR_POINT])
                side = line_side(pts[0], pts[1], (float(inside_uv[0][0]), float(inside_uv[0][1]))) if ok.all() else 1
                item["in_side"] = "left" if side < 0 else "right"
                item["floor_points"] = list(dz.floor_points)
            else:
                item["area_m2"] = round(polygon_area(dz.floor_points), 3)
            zones.append(item)
        if "counter" in c.zone_keys:
            dev = _device_zone_points(scene, c.key)
            if dev is not None:
                zones.append(
                    {
                        "id": demo_id("zone", store_key, c.key, "pos_tablet"),
                        "version": 1,
                        "camera_id": cam_ids[c.key],
                        "name": "POS tablet",
                        "type": ZoneType.DEVICE,
                        "points": dev,
                    }
                )
    shifts = []
    for s in scene.shifts:
        zids = [zone_ids[k] for k in s.zone_keys if k in zone_ids]
        if not zids:
            continue
        shifts.append(
            {
                "id": demo_id("shift", store_key, s.key),
                "name": s.name,
                "role": s.role,
                "zone_ids": zids,
                "days": list(s.days),
                "start": s.start,
                "end": s.end,
                "breaks": [{"start": a, "end": b} for a, b in s.breaks],
                "required_staff": s.required_staff,
            }
        )
    rules = []
    for key in rule_keys:
        tpl = RULE_TEMPLATES[key]
        rules.append(RuleDefinition(id=demo_id("rule", store_key, key), version=1, **tpl.spec.model_dump()))
    cfg = EdgeConfig(
        generated_at=generated_at or datetime.now(UTC),
        store={
            "id": store_id,
            "org_id": demo_id("org", ORG_KEY),
            "name": str(meta["name"]),
            "timezone": scene.timezone,
            "opening_hours": [{"days": [0, 1, 2, 3, 4, 5, 6], "start": scene.opening[0], "end": scene.opening[1]}],
            "capacity": int(meta.get("capacity", scene.capacity)),  # type: ignore[call-overload]
            "occupancy_mode": OccupancyMode.HYBRID,
            "day_reset_time": time(4, 0),
            "floors": [{"id": floor_id, "name": "Ground floor", "level": 0, "width_m": scene.width_m, "height_m": scene.height_m}],
            "staff_roles": ["barista", "cashier"],
        },
        cameras=cameras,
        zones=zones,
        shifts=shifts,
        rules=rules,
        settings=settings or EdgeSettings(),
    )
    return cfg.with_version()
