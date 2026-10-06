"""Demo café scene shared by the edge simulator and the backend demo seeder.

The simulator renders synthetic camera frames from this scene and the seeder creates cameras,
zones, calibration and shifts from the very same definition, so in demo mode the zones drawn in
the UI line up exactly with what the cameras "see" and the full pipeline (detection -> tracking
-> zones -> rules -> events -> dashboards) can run without real cameras.

World coordinates: floor-plan metres, ``x`` to the right (east), ``y`` downwards on the plan
(towards the street), ``z`` up. Cameras are ideal pinhole cameras.

Layout (14 m x 9 m)::

    y=0  +-------------------------------------------------------------+
         |  BAR (barista)            | COUNTER (cashier)|   . table .  |
    y=2  |---------------------------+------------------|   .       .  |
         | STAFF  |      pickup      |      QUEUE       |   seating    |
         | ONLY   |                  |       |          |   (6 tables) |
         |--------|                  |       v          |              |
         | BREAK  |                  |                  |              |
    y=8.2| -----entrance line----    |                  |              |
    y=9  +--door--+--------------------------------------------------- +
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import time

import numpy as np

from .enums import ZoneType
from .geometry import Point, compute_homography, homography_to_list, line_side, polygon_area

IMAGE_W = 1280
IMAGE_H = 720


@dataclass(frozen=True)
class PinholeCamera:
    """Ideal pinhole camera. ``yaw_deg`` is the viewing direction on the plan (0 = +x, 90 = +y),
    ``pitch_deg`` the downward tilt, ``hfov_deg`` the horizontal field of view."""

    x: float
    y: float
    height: float
    yaw_deg: float
    pitch_deg: float
    hfov_deg: float = 95.0
    width: int = IMAGE_W
    height_px: int = IMAGE_H

    @property
    def _basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        th = math.radians(self.yaw_deg)
        p = math.radians(self.pitch_deg)
        forward = np.array([math.cos(p) * math.cos(th), math.cos(p) * math.sin(th), -math.sin(p)])
        right = np.array([-math.sin(th), math.cos(th), 0.0])
        up = np.array([math.sin(p) * math.cos(th), math.sin(p) * math.sin(th), math.cos(p)])
        return forward, right, up

    @property
    def focal_px(self) -> float:
        return (self.width / 2.0) / math.tan(math.radians(self.hfov_deg) / 2.0)

    def project(self, pts3d: np.ndarray | list[tuple[float, float, float]]) -> tuple[np.ndarray, np.ndarray]:
        """Project world points to normalized image coordinates.

        Returns ``(uv, valid)`` where ``uv`` is ``(N, 2)`` and ``valid`` marks points in front of
        the camera (they may still be outside ``[0, 1]``).
        """
        pts = np.asarray(pts3d, dtype=float).reshape(-1, 3)
        forward, right, up = self._basis
        v = pts - np.array([self.x, self.y, self.height])
        zc = v @ forward
        xc = v @ right
        yc = -(v @ up)
        valid = zc > 0.05
        f = self.focal_px
        safe = np.where(valid, zc, 1.0)
        u = (self.width / 2.0 + f * xc / safe) / self.width
        w = (self.height_px / 2.0 + f * yc / safe) / self.height_px
        return np.stack([u, w], axis=1), valid

    def floor_to_image(self, xy: list[Point] | np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        arr = np.asarray(xy, dtype=float).reshape(-1, 2)
        return self.project(np.c_[arr, np.zeros(len(arr))])

    def calibration_points(self) -> tuple[list[Point], list[Point]]:
        """Image/floor point pairs a user would click for CV-FR-04 (well spread, in view)."""
        image_pts: list[Point] = []
        floor_pts: list[Point] = []
        for u, v in ((0.15, 0.55), (0.85, 0.55), (0.9, 0.92), (0.1, 0.92), (0.5, 0.7)):
            fp = self.image_to_floor_exact((u, v))
            if fp is not None:
                image_pts.append((u, v))
                floor_pts.append(fp)
        return image_pts, floor_pts

    def image_to_floor_exact(self, uv: Point) -> Point | None:
        """Intersect the viewing ray through ``uv`` with the floor plane."""
        forward, right, up = self._basis
        f = self.focal_px
        xc = (uv[0] * self.width - self.width / 2.0) / f
        yc = (uv[1] * self.height_px - self.height_px / 2.0) / f
        ray = forward + xc * right - yc * up
        if ray[2] >= -1e-9:
            return None
        t = -self.height / ray[2]
        return (float(self.x + t * ray[0]), float(self.y + t * ray[1]))

    def homography(self) -> list[list[float]]:
        img, flr = self.calibration_points()
        return homography_to_list(compute_homography(img, flr))


def clip_polygon_to_unit(poly: list[Point] | np.ndarray) -> list[Point]:
    """Sutherland-Hodgman clipping of a polygon against the unit square."""
    pts = [(float(p[0]), float(p[1])) for p in poly]

    def clip(points: list[Point], inside, intersect) -> list[Point]:
        out: list[Point] = []
        if not points:
            return out
        prev = points[-1]
        for cur in points:
            if inside(cur):
                if not inside(prev):
                    out.append(intersect(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(intersect(prev, cur))
            prev = cur
        return out

    def ix(a: Point, b: Point, x: float) -> Point:
        t = (x - a[0]) / (b[0] - a[0])
        return (x, a[1] + t * (b[1] - a[1]))

    def iy(a: Point, b: Point, y: float) -> Point:
        t = (y - a[1]) / (b[1] - a[1])
        return (a[0] + t * (b[0] - a[0]), y)

    pts = clip(pts, lambda p: p[0] >= 0.0, lambda a, b: ix(a, b, 0.0))
    pts = clip(pts, lambda p: p[0] <= 1.0, lambda a, b: ix(a, b, 1.0))
    pts = clip(pts, lambda p: p[1] >= 0.0, lambda a, b: iy(a, b, 0.0))
    pts = clip(pts, lambda p: p[1] <= 1.0, lambda a, b: iy(a, b, 1.0))
    # Drop consecutive duplicates produced by clipping.
    cleaned: list[Point] = []
    for p in pts:
        if not cleaned or math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > 1e-6:
            cleaned.append(p)
    if len(cleaned) > 1 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= 1e-6:
        cleaned.pop()
    return cleaned


def _rect(x1: float, y1: float, x2: float, y2: float) -> list[Point]:
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


@dataclass(frozen=True)
class DemoZone:
    key: str
    name: str
    type: ZoneType
    floor_points: list[Point]  # polygon, or [A, B] for lines (floor metres)
    role: str | None = None
    capacity: int | None = None
    is_table: bool = False
    seats: int | None = None
    in_side: str = "right"
    counting_group: str | None = None
    color: str = "#3b82f6"
    # Lines only: a floor point inside the store, used to derive the image-space ``in_side``.
    inside_point: Point | None = None


@dataclass(frozen=True)
class DemoCamera:
    key: str
    name: str
    camera: PinholeCamera
    zone_keys: tuple[str, ...]  # zones this camera is responsible for (seeded on it)


@dataclass(frozen=True)
class DemoShift:
    key: str
    name: str
    role: str
    zone_keys: tuple[str, ...]
    start: time
    end: time
    days: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
    breaks: tuple[tuple[time, time], ...] = ()
    required_staff: int = 1


TABLE_CENTERS: tuple[Point, ...] = ((10.0, 2.0), (12.4, 2.0), (10.0, 4.6), (12.4, 4.6), (10.0, 7.0), (12.4, 7.0))


def _table_zones() -> list[DemoZone]:
    zones = []
    for i, (cx, cy) in enumerate(TABLE_CENTERS, start=1):
        zones.append(
            DemoZone(
                key=f"table_{i}",
                name=f"Table {i}",
                type=ZoneType.SEATING,
                floor_points=_rect(cx - 0.9, cy - 0.9, cx + 0.9, cy + 0.9),
                is_table=True,
                seats=4,
                capacity=4,
                color="#a855f7",
            )
        )
    return zones


@dataclass(frozen=True)
class DemoScene:
    width_m: float = 14.0
    height_m: float = 9.0
    capacity: int = 45
    door_x: tuple[float, float] = (1.0, 3.0)  # door opening on the front wall (y = height_m)
    timezone: str = "Asia/Jakarta"
    opening: tuple[time, time] = (time(7, 0), time(22, 0))
    zones: tuple[DemoZone, ...] = field(
        default_factory=lambda: (
            DemoZone("bar", "Bar", ZoneType.WORK, _rect(0.5, 0.4, 6.0, 2.0), role="barista", capacity=4, color="#10b981"),
            DemoZone("counter", "Cashier counter", ZoneType.COUNTER, _rect(6.0, 0.4, 8.6, 2.0), role="cashier", capacity=2, color="#14b8a6"),
            DemoZone("queue", "Order queue", ZoneType.QUEUE, _rect(6.1, 2.2, 8.5, 6.4), capacity=10, color="#f59e0b"),
            DemoZone("seating", "Seating area", ZoneType.SEATING, _rect(8.9, 0.6, 13.6, 8.4), capacity=24, color="#8b5cf6"),
            DemoZone("staff_only", "Storage (staff only)", ZoneType.STAFF_ONLY, _rect(0.3, 2.4, 1.6, 5.0), color="#ef4444"),
            DemoZone("break_room", "Break corner", ZoneType.BREAK_ROOM, _rect(0.3, 5.4, 1.6, 7.2), color="#64748b"),
            DemoZone(
                "entrance",
                "Main entrance",
                ZoneType.ENTRANCE_LINE,
                [(0.7, 8.2), (3.3, 8.2)],
                in_side="left",
                counting_group="main-door",
                color="#0ea5e9",
                inside_point=(2.0, 7.0),
            ),
            *_table_zones(),
        )
    )
    cameras: tuple[DemoCamera, ...] = field(
        default_factory=lambda: (
            DemoCamera(
                "cam_entrance",
                "CAM-01 Entrance",
                PinholeCamera(x=2.0, y=6.2, height=3.0, yaw_deg=90.0, pitch_deg=58.0, hfov_deg=100.0),
                ("entrance", "break_room"),
            ),
            DemoCamera(
                "cam_bar",
                "CAM-02 Bar & Queue",
                PinholeCamera(x=6.0, y=8.4, height=3.2, yaw_deg=-95.0, pitch_deg=33.0, hfov_deg=100.0),
                ("bar", "counter", "queue", "staff_only"),
            ),
            DemoCamera(
                "cam_seating",
                "CAM-03 Seating",
                PinholeCamera(x=8.6, y=8.7, height=3.0, yaw_deg=-55.0, pitch_deg=30.0, hfov_deg=95.0),
                ("seating", "table_1", "table_2", "table_3", "table_4", "table_5", "table_6"),
            ),
        )
    )
    shifts: tuple[DemoShift, ...] = (
        DemoShift("bar_am", "Bar - morning", "barista", ("bar",), time(7, 0), time(15, 0), breaks=((time(11, 0), time(11, 30)),), required_staff=2),
        DemoShift("bar_pm", "Bar - evening", "barista", ("bar",), time(15, 0), time(22, 0), breaks=((time(18, 30), time(19, 0)),), required_staff=2),
        DemoShift("cashier_am", "Cashier - morning", "cashier", ("counter",), time(7, 0), time(15, 0), breaks=((time(12, 30), time(13, 0)),)),
        DemoShift("cashier_pm", "Cashier - evening", "cashier", ("counter",), time(15, 0), time(22, 0), breaks=((time(19, 0), time(19, 30)),)),
    )

    def zone(self, key: str) -> DemoZone:
        for z in self.zones:
            if z.key == key:
                return z
        raise KeyError(key)

    def camera(self, key: str) -> DemoCamera:
        for c in self.cameras:
            if c.key == key:
                return c
        raise KeyError(key)

    def line_in_side(self, camera_key: str, zone_key: str) -> str:
        """Image-space ``in_side`` of a counting line for one camera.

        ``in_side`` is defined on screen ("left"/"right" of A->B), so it depends on how the
        camera sees the line: project the zone's interior reference point and test its side.
        Falls back to the zone's static ``in_side`` when it cannot be derived.
        """
        z = self.zone(zone_key)
        if not z.type.is_line or z.inside_point is None:
            return z.in_side
        pts = self.zone_image_points(camera_key, zone_key)
        if pts is None:
            return z.in_side
        uv, valid = self.camera(camera_key).camera.floor_to_image([z.inside_point])
        if not valid.all():
            return z.in_side
        side = line_side(pts[0], pts[1], (float(uv[0][0]), float(uv[0][1])))
        if side == 0:
            return z.in_side
        return "right" if side > 0 else "left"

    def zone_image_points(self, camera_key: str, zone_key: str) -> list[Point] | None:
        """Zone geometry in a camera's normalized image space, clipped to the frame.

        Polygons are densified before projection so clipped edges stay accurate. Returns
        ``None`` when the zone is not (sufficiently) visible in that camera.
        """
        cam = self.camera(camera_key).camera
        z = self.zone(zone_key)
        if z.type.is_line:
            uv, valid = cam.floor_to_image(z.floor_points)
            if not valid.all():
                return None
            pts = [(float(u), float(v)) for u, v in uv]
            if not all(0.0 <= p[0] <= 1.0 and 0.0 <= p[1] <= 1.0 for p in pts):
                return None
            return pts
        dense: list[Point] = []
        n = len(z.floor_points)
        for i in range(n):
            a = z.floor_points[i]
            b = z.floor_points[(i + 1) % n]
            for t in np.linspace(0.0, 1.0, 12, endpoint=False):
                dense.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        uv, valid = cam.floor_to_image(dense)
        if not valid.all():
            return None
        clipped = clip_polygon_to_unit(uv)
        if len(clipped) < 3 or polygon_area(clipped) < 0.002:
            return None
        return _simplify(clipped, max_points=24)


def _simplify(poly: list[Point], max_points: int) -> list[Point]:
    """Drop nearly collinear vertices until the polygon fits ``max_points``."""
    pts = list(poly)

    def area(a: Point, b: Point, c: Point) -> float:
        return abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2.0

    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if area(a, b, c) < 1e-6:
                pts.pop(i)
                changed = True
                break
    while len(pts) > max_points:
        n = len(pts)
        idx = min(range(n), key=lambda i: area(pts[i - 1], pts[i], pts[(i + 1) % n]))
        pts.pop(idx)
    return [(round(p[0], 5), round(p[1], 5)) for p in pts]


DEMO_SCENE = DemoScene()

# Two pilot stores share the layout (CV-FR-15 zone templates are demonstrated by this).
DEMO_STORES: tuple[dict[str, object], ...] = (
    {"key": "kemang", "name": "Kopi Senja - Kemang", "code": "JKT-KMG", "capacity": 45},
    {"key": "senopati", "name": "Kopi Senja - Senopati", "code": "JKT-SNP", "capacity": 40},
)
