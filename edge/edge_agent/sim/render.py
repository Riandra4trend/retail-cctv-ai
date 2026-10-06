"""Synthetic camera frames for the demo café, rendered through the demo pinhole cameras.

Per camera a background is precomputed once (projected floor tiles, walls with textured
decorations, the glass shop front). Furniture (counters, tables, chairs) is drawn per frame
together with the people, back to front, so counters and tables occlude the people behind
them. People are drawn from a 3D skeleton: legs, shirt (employees wear the dark green uniform
``#1f5f3f`` with a charcoal apron; customers random colours), arms, skin-tone head with hair,
and the object they hold (phone / cup / food).

Ground truth returned with every frame (``meta["gt"]``):

* ``persons`` – amodal person boxes (clipped to the frame) with the 17 COCO keypoints projected
  from the skeleton; people hidden behind closer people are dropped and occluded keypoints get a
  low confidence ("occlusion aware").
* ``objects`` – phone / cup / food / tablet boxes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import ClassVar

import cv2
import numpy as np
from cctv_contracts.demo import DEMO_SCENE, TABLE_CENTERS, DemoScene

from .world import (
    COUNTER_X,
    COUNTER_Y,
    STORE_H,
    STORE_W,
    Agent,
    SimWorld,
    _seat_positions,
)

NEAR = 0.15


@dataclass
class _Box3D:
    """Axis-aligned furniture box."""

    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float
    color: tuple[int, int, int]
    top: tuple[int, int, int] | None = None
    depth_bias: float = 0.0
    items: tuple[int, ...] = ()  # table index for drawing table items


def _shade(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return (int(min(255, c[0] * k)), int(min(255, c[1] * k)), int(min(255, c[2] * k)))


def world_skeleton(world: SimWorld, a: Agent) -> np.ndarray:
    """Skeleton of ``a`` at the world's current step, cached so every camera shares it."""
    cache = world.skeleton_cache
    if cache.get("_step") != world.step_count:
        cache.clear()
        cache["_step"] = world.step_count
    sk = cache.get(a.aid)
    if sk is None:
        sk = SceneRenderer.skeleton(a, world.t)
        cache[a.aid] = sk
    return sk  # type: ignore[return-value]


class SceneRenderer:
    """Renders one demo camera at ``width`` pixels (aspect from the pinhole camera)."""

    def __init__(self, camera_key: str, width: int = 1280, scene: DemoScene = DEMO_SCENE) -> None:
        self.scene = scene
        self.camera_key = camera_key
        self.cam = scene.camera(camera_key).camera
        self.width = int(width)
        self.height = int(round(width * self.cam.height_px / self.cam.width))
        self.f = self.cam.focal_px * self.width / self.cam.width
        fwd, right, up = self.cam._basis
        self._fwd = np.asarray(fwd, dtype=float)
        self._right = np.asarray(right, dtype=float)
        self._up = np.asarray(up, dtype=float)
        self._origin = np.array([self.cam.x, self.cam.y, self.cam.height], dtype=float)
        # Rows: camera x (right), y (down), z (forward) axes in world coordinates.
        self._rot_t = np.stack([self._right, -self._up, self._fwd], axis=0).T.copy()
        self._furniture = self._build_furniture()
        self._furniture_draw = [self._prepare_box(b) for b in self._furniture]
        self._furniture_draw.sort(key=lambda e: -e[0])
        # Screen-space bounds of every furniture item (for the occlusion test per frame).
        bounds = []
        for _d, faces, _b in self._furniture_draw:
            if faces:
                allp = np.concatenate([f[0] for f in faces])
                bounds.append((allp[:, 0].min(), allp[:, 1].min(), allp[:, 0].max(), allp[:, 1].max()))
            else:
                bounds.append((1e9, 1e9, -1e9, -1e9))
        self._furniture_bounds = np.asarray(bounds, dtype=float).reshape(-1, 4)
        self._furniture_depth = np.asarray([e[0] for e in self._furniture_draw], dtype=float)
        fbnd = self._furniture_bounds
        self._furniture_onscreen = (
            (fbnd[:, 2] >= 0) & (fbnd[:, 0] <= self.width) & (fbnd[:, 3] >= 0) & (fbnd[:, 1] <= self.height)
        ).tolist()
        tab = np.array([(x, y, z) for x in (7.15, 7.45) for y in (2.0, 2.08) for z in (1.05, 1.27)])
        self._tablet_box = self._box_of(tab)
        # Furniture is baked into the background; items that occlude someone are redrawn per frame.
        self.background = self._render_background()
        for _d, faces, _b in self._furniture_draw:
            for px, color in faces:
                cv2.fillPoly(self.background, [px], color)

    # ------------------------------------------------------------------ projection

    def to_cam(self, pts: np.ndarray) -> np.ndarray:
        return (np.asarray(pts, dtype=float).reshape(-1, 3) - self._origin) @ self._rot_t

    def project_cam(self, pc: np.ndarray) -> np.ndarray:
        z = np.maximum(pc[:, 2:3], 1e-6)
        uv = pc[:, 0:2] * (self.f / z)
        uv[:, 0] += self.width / 2.0
        uv[:, 1] += self.height / 2.0
        return uv

    def _clip_poly(self, pc: np.ndarray) -> np.ndarray | None:
        """Sutherland-Hodgman clipping of a camera-space polygon against ``z >= NEAR``."""
        out: list[np.ndarray] = []
        n = len(pc)
        for i in range(n):
            a = pc[i]
            b = pc[(i + 1) % n]
            ain = a[2] >= NEAR
            bin_ = b[2] >= NEAR
            if ain:
                out.append(a)
            if ain != bin_:
                t = (NEAR - a[2]) / (b[2] - a[2])
                out.append(a + t * (b - a))
        if len(out) < 3:
            return None
        return np.asarray(out)

    def _poly_px(self, world_pts: list[tuple[float, float, float]]) -> np.ndarray | None:
        pc = self._clip_poly(self.to_cam(np.asarray(world_pts, dtype=float)))
        if pc is None:
            return None
        px = self.project_cam(pc)
        if not np.all(np.isfinite(px)):
            return None
        # Avoid int overflow for points projected extremely far away.
        px = np.clip(px, -20 * self.width, 20 * self.width)
        return np.round(px).astype(np.int32)

    def _fill(self, img: np.ndarray, world_pts: list[tuple[float, float, float]], color: tuple[int, int, int]) -> None:
        px = self._poly_px(world_pts)
        if px is not None:
            cv2.fillPoly(img, [px], color, lineType=cv2.LINE_8)

    # ------------------------------------------------------------------ background

    def _render_background(self) -> np.ndarray:
        img = np.full((self.height, self.width, 3), (150, 165, 175), dtype=np.uint8)
        # Street & pavement outside the glass front.
        self._fill(img, [(-30, 13.5, 0), (40, 13.5, 0), (40, 40, 0), (-30, 40, 0)], (72, 72, 75))
        for ix in range(-8, 22):
            for iy in range(9, 14):
                c = (152, 152, 147) if (ix + iy) % 2 else (140, 141, 136)
                y1 = min(13.5, iy + 1.0)
                self._fill(img, [(ix, iy, 0), (ix + 1.0, iy, 0), (ix + 1.0, y1, 0), (ix, y1, 0)], c)
        # Store floor: 0.6 m checkerboard; storage room and break corner in grey tiles.
        step = 0.6
        nx = int(math.ceil(STORE_W / step))
        ny = int(math.ceil(STORE_H / step))
        for i in range(nx):
            for j in range(ny):
                x0, y0 = i * step, j * step
                x1, y1 = min(STORE_W, x0 + step), min(STORE_H, y0 + step)
                cxm, cym = (x0 + x1) / 2, (y0 + y1) / 2
                staff = cxm < 1.6 and 2.4 < cym < 7.2
                if staff:
                    c = (150, 150, 155) if (i + j) % 2 else (138, 138, 144)
                else:
                    c = (176, 196, 214) if (i + j) % 2 else (158, 178, 198)
                self._fill(img, [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)], c)
        # Walls (farthest first).
        walls = [
            ([(0, 0, 0), (STORE_W, 0, 0), (STORE_W, 0, 3.0), (0, 0, 3.0)], (196, 210, 224)),
            ([(0, 0, 0), (0, STORE_H, 0), (0, STORE_H, 3.0), (0, 0, 3.0)], (186, 198, 212)),
            ([(STORE_W, 0, 0), (STORE_W, STORE_H, 0), (STORE_W, STORE_H, 3.0), (STORE_W, 0, 3.0)], (180, 194, 208)),
        ]
        walls.sort(key=lambda w: -float(np.mean(self.to_cam(np.asarray(w[0], dtype=float))[:, 2])))
        for pts, color in walls:
            self._fill(img, pts, color)
        self._decorate(img)
        self._glass_front(img)
        return img

    def _decorate(self, img: np.ndarray) -> None:
        """Textured, colourful wall decorations (also gives ORB features for the moved check)."""
        # Back-bar shelves with bottles behind the baristas.
        for z in (1.25, 1.65, 2.05):
            self._fill(img, [(0.7, 0.02, z), (5.6, 0.02, z), (5.6, 0.02, z + 0.04), (0.7, 0.02, z + 0.04)], (60, 80, 110))
            x = 0.8
            k = 0
            while x < 5.5:
                c = ((30, 60, 150), (150, 90, 40), (40, 40, 40), (200, 200, 210), (40, 120, 200), (110, 40, 120))[k % 6]
                w = 0.07 + 0.03 * ((k * 7) % 3)
                h = 0.18 + 0.05 * ((k * 5) % 3)
                self._fill(img, [(x, 0.03, z + 0.04), (x + w, 0.03, z + 0.04), (x + w, 0.03, z + 0.04 + h), (x, 0.03, z + 0.04 + h)], c)
                x += w + 0.06
                k += 1
        # Menu board above the till.
        self._fill(img, [(5.9, 0.02, 1.9), (8.7, 0.02, 1.9), (8.7, 0.02, 2.75), (5.9, 0.02, 2.75)], (40, 38, 36))
        for r in range(6):
            z = 2.62 - r * 0.12
            for c0 in (6.05, 7.4):
                ln = 0.9 - 0.15 * ((r * 3 + int(c0)) % 4)
                self._fill(img, [(c0, 0.01, z), (c0 + ln, 0.01, z), (c0 + ln, 0.01, z + 0.04), (c0, 0.01, z + 0.04)], (220, 225, 230))
        # Posters on the right wall (seating area) and a "staff only" sign on the left wall.
        for k, y0 in enumerate((1.2, 3.6, 6.0)):
            colors = ((40, 90, 200), (200, 120, 40), (90, 40, 140))
            self._fill(img, [(STORE_W - 0.02, y0, 1.3), (STORE_W - 0.02, y0 + 1.2, 1.3), (STORE_W - 0.02, y0 + 1.2, 2.3), (STORE_W - 0.02, y0, 2.3)], colors[k])
            self._fill(img, [(STORE_W - 0.03, y0 + 0.2, 1.5), (STORE_W - 0.03, y0 + 0.7, 1.5), (STORE_W - 0.03, y0 + 0.7, 2.0), (STORE_W - 0.03, y0 + 0.2, 2.0)], (230, 230, 235))
        self._fill(img, [(0.02, 2.8, 1.6), (0.02, 3.8, 1.6), (0.02, 3.8, 2.0), (0.02, 2.8, 2.0)], (40, 40, 190))
        self._fill(img, [(0.02, 5.8, 1.4), (0.02, 6.8, 1.4), (0.02, 6.8, 2.2), (0.02, 5.8, 2.2)], (120, 160, 200))
        # Striped doormat inside the door and a logo decal on the glass.
        self._fill(img, [(1.1, 8.35, 0.002), (2.9, 8.35, 0.002), (2.9, 8.9, 0.002), (1.1, 8.9, 0.002)], (50, 55, 60))
        for k in range(6):
            x0 = 1.2 + k * 0.28
            self._fill(img, [(x0, 8.42, 0.003), (x0 + 0.12, 8.42, 0.003), (x0 + 0.12, 8.83, 0.003), (x0, 8.83, 0.003)], (90, 120, 170))
        for k, x0 in enumerate((4.2, 6.2, 10.2)):
            self._fill(img, [(x0, STORE_H, 1.4), (x0 + 0.7, STORE_H, 1.4), (x0 + 0.7, STORE_H, 1.9), (x0, STORE_H, 1.9)], ((40, 60, 160), (160, 90, 40), (40, 140, 200))[k])
        # Pendant lamps along the back wall.
        for x in (2.0, 4.5, 7.2, 10.5, 12.5):
            self._fill(img, [(x - 0.15, 0.4, 2.6), (x + 0.15, 0.4, 2.6), (x + 0.15, 0.4, 2.75), (x - 0.15, 0.4, 2.75)], (120, 210, 240))

    def _glass_front(self, img: np.ndarray) -> None:
        y = STORE_H
        frame = (70, 70, 74)
        for x in (0.0, 1.0, 3.0, 5.0, 7.0, 9.0, 11.0, 13.0, STORE_W):
            self._fill(img, [(x - 0.04, y, 0), (x + 0.04, y, 0), (x + 0.04, y, 3.0), (x - 0.04, y, 3.0)], frame)
        self._fill(img, [(0, y, 2.6), (STORE_W, y, 2.6), (STORE_W, y, 3.0), (0, y, 3.0)], frame)
        for x0, x1 in ((0.0, 1.0), (3.0, STORE_W)):
            self._fill(img, [(x0, y, 0), (x1, y, 0), (x1, y, 0.2), (x0, y, 0.2)], frame)

    # ------------------------------------------------------------------ furniture

    def _build_furniture(self) -> list[_Box3D]:
        boxes: list[_Box3D] = []
        wood = (60, 92, 140)
        top = (205, 206, 210)
        x = COUNTER_X[0]
        while x < COUNTER_X[1] - 1e-6:
            x1 = min(COUNTER_X[1], x + 0.9)
            boxes.append(_Box3D(x, COUNTER_Y[0], 0.0, x1, COUNTER_Y[1], 1.05, wood, top))
            x = x1
        # Back bar with machines.
        boxes.append(_Box3D(0.5, 0.05, 0.0, 6.0, 0.45, 0.92, (90, 100, 110), (180, 182, 186)))
        for mx in (1.2, 2.4, 3.6, 4.8):
            boxes.append(_Box3D(mx, 0.1, 0.92, mx + 0.5, 0.42, 1.38, (150, 150, 160), (190, 190, 200)))
        # POS tablet on the cashier counter.
        boxes.append(_Box3D(7.15, 2.0, 1.05, 7.45, 2.08, 1.27, (30, 30, 34), (30, 30, 34)))
        # Tables and chairs.
        for ti, (cx, cy) in enumerate(TABLE_CENTERS):
            boxes.append(_Box3D(cx - 0.05, cy - 0.05, 0.0, cx + 0.05, cy + 0.05, 0.72, (50, 60, 80), None))
            boxes.append(_Box3D(cx - 0.42, cy - 0.42, 0.72, cx + 0.42, cy + 0.42, 0.77, (70, 110, 160), (110, 150, 200), items=(ti,)))
            for sx, sy in _seat_positions(ti):
                # Chair seat right under the sitting person, backrest away from the table.
                boxes.append(_Box3D(sx - 0.2, sy - 0.2, 0.0, sx + 0.2, sy + 0.2, 0.45, (45, 55, 70), (60, 70, 90), depth_bias=0.4))
                dx, dy = sx - cx, sy - cy
                nrm = math.hypot(dx, dy) or 1.0
                bx, by = sx + 0.22 * dx / nrm, sy + 0.22 * dy / nrm
                hw = 0.2
                if abs(dx) > abs(dy):
                    boxes.append(_Box3D(bx - 0.03, by - hw, 0.45, bx + 0.03, by + hw, 0.95, (45, 55, 70), (55, 65, 85)))
                else:
                    boxes.append(_Box3D(bx - hw, by - 0.03, 0.45, bx + hw, by + 0.03, 0.95, (45, 55, 70), (55, 65, 85)))
        # Break-corner bench and a storage shelf.
        boxes.append(_Box3D(0.35, 6.55, 0.0, 1.4, 6.95, 0.45, (80, 90, 100), (100, 110, 125)))
        boxes.append(_Box3D(0.32, 2.9, 0.0, 0.6, 4.2, 1.2, (70, 80, 95), (90, 100, 115)))
        return boxes

    def _prepare_box(self, b: _Box3D) -> tuple[float, list[tuple[np.ndarray, tuple[int, int, int]]], _Box3D]:
        corners = {
            "x0y0z0": (b.x0, b.y0, b.z0),
            "x1y0z0": (b.x1, b.y0, b.z0),
            "x1y1z0": (b.x1, b.y1, b.z0),
            "x0y1z0": (b.x0, b.y1, b.z0),
            "x0y0z1": (b.x0, b.y0, b.z1),
            "x1y0z1": (b.x1, b.y0, b.z1),
            "x1y1z1": (b.x1, b.y1, b.z1),
            "x0y1z1": (b.x0, b.y1, b.z1),
        }
        cam = self._origin
        faces = []
        top_color = b.top or _shade(b.color, 1.25)
        # (normal, corners, colour)
        defs = [
            ((0, 0, 1), ("x0y0z1", "x1y0z1", "x1y1z1", "x0y1z1"), top_color, (0.0, 0.0, b.z1)),
            ((0, -1, 0), ("x0y0z0", "x1y0z0", "x1y0z1", "x0y0z1"), _shade(b.color, 0.9), (0.0, b.y0, 0.0)),
            ((0, 1, 0), ("x0y1z0", "x1y1z0", "x1y1z1", "x0y1z1"), b.color, (0.0, b.y1, 0.0)),
            ((-1, 0, 0), ("x0y0z0", "x0y1z0", "x0y1z1", "x0y0z1"), _shade(b.color, 0.8), (b.x0, 0.0, 0.0)),
            ((1, 0, 0), ("x1y0z0", "x1y1z0", "x1y1z1", "x1y0z1"), _shade(b.color, 0.75), (b.x1, 0.0, 0.0)),
        ]
        for normal, keys, color, plane in defs:
            n = np.asarray(normal, dtype=float)
            # Visible if the camera is on the outer side of the face plane.
            idx = int(np.argmax(np.abs(n)))
            if (cam[idx] - plane[idx]) * n[idx] <= 0:
                continue
            px = self._poly_px([corners[k] for k in keys])
            if px is not None:
                faces.append((px, color))
        center = np.array([[(b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2, (b.z0 + b.z1) / 2]])
        depth = float(self.to_cam(center)[0, 2]) + b.depth_bias
        return depth, faces, b

    # ------------------------------------------------------------------ people

    @staticmethod
    def skeleton(a: Agent, t: float) -> np.ndarray:
        """17 COCO keypoints in world metres for the agent's pose."""
        h = a.height
        fx, fy = math.cos(a.heading), math.sin(a.heading)
        rx, ry = -math.sin(a.heading), math.cos(a.heading)
        sw = 0.07 * h
        hip_w = 0.052 * h
        sitting = a.pose in ("sit",) or (a.state in ("seated", "on_break") and a.pose in ("phone", "drink", "eat", "sit"))
        dz = (0.46 - 0.525 * h) if sitting else 0.0
        pts: dict[int, tuple[float, float, float]] = {}

        def put(i: int, fwd: float, lat: float, z: float) -> None:
            pts[i] = (a.x + fx * fwd + rx * lat, a.y + fy * fwd + ry * lat, z)

        tilt = a.pose == "phone"
        hz = 0.935 * h + dz - (0.035 * h if tilt else 0.0)
        put(0, 0.10 + (0.03 if tilt else 0.0), 0.0, hz)
        put(1, 0.085, -0.033, hz + 0.012)
        put(2, 0.085, 0.033, hz + 0.012)
        put(3, 0.0, -0.075, 0.935 * h + dz - (0.015 * h if tilt else 0.0))
        put(4, 0.0, 0.075, 0.935 * h + dz - (0.015 * h if tilt else 0.0))
        put(5, 0.0, -sw, 0.815 * h + dz)
        put(6, 0.0, sw, 0.815 * h + dz)
        if sitting:
            put(11, -0.05, -hip_w, 0.46)
            put(12, -0.05, hip_w, 0.46)
            put(13, 0.40, -hip_w, 0.50)
            put(14, 0.40, hip_w, 0.50)
            put(15, 0.46, -hip_w, 0.05)
            put(16, 0.46, hip_w, 0.05)
        else:
            put(11, 0.0, -hip_w, 0.525 * h)
            put(12, 0.0, hip_w, 0.525 * h)
            amp = 0.0
            phase = a.walk_phase
            if a.moving:
                amp = 0.25 * min(1.0, a.speed / 1.2)
            s = math.sin(phase)
            c = math.cos(phase)
            put(13, 0.02 + 0.5 * amp * s, -0.05 * h, 0.285 * h)
            put(14, 0.02 - 0.5 * amp * s, 0.05 * h, 0.285 * h)
            put(15, amp * s, -0.048 * h, 0.04 * h + 0.06 * max(0.0, c) * (amp > 0))
            put(16, -amp * s, 0.048 * h, 0.04 * h + 0.06 * max(0.0, -c) * (amp > 0))
        # Arms by pose.
        pose = a.pose
        if a.moving and pose not in ("phone",):
            amp = 0.15 * min(1.0, a.speed / 1.2)
            s = math.sin(a.walk_phase)
            put(7, 0.02 - 0.5 * amp * s, -(sw + 0.03), 0.625 * h + dz)
            put(8, 0.02 + 0.5 * amp * s, sw + 0.03, 0.625 * h + dz)
            hold = 0.12 if a.holding in ("cup", "food") else 0.0
            put(9, 0.05 - amp * s, -(sw + 0.025), 0.47 * h + dz)
            put(10, 0.05 + amp * s + hold, sw + 0.02, 0.47 * h + dz + hold * 0.8)
        elif pose == "phone":
            put(7, 0.12, -(sw + 0.04), 0.61 * h + dz)
            put(8, 0.12, sw + 0.04, 0.61 * h + dz)
            put(9, 0.25, -0.03, 0.70 * h + dz)
            put(10, 0.27, 0.05, 0.71 * h + dz)
        elif pose in ("drink", "eat"):
            put(7, 0.15, -(sw + 0.02), 0.60 * h + dz)
            put(8, 0.10, sw + 0.08, 0.74 * h + dz)
            put(9, 0.30, -(sw - 0.02), 0.76 if sitting else 0.5 * h)
            put(10, 0.12, 0.04, 0.89 * h + dz)
        elif pose == "work":
            wob = 0.04 * math.sin(2 * math.pi * t / 1.1 + a.aid)
            wob2 = 0.04 * math.cos(2 * math.pi * t / 1.3 + a.aid)
            put(7, 0.14, -(sw + 0.05), 0.64 * h)
            put(8, 0.14, sw + 0.05, 0.64 * h)
            put(9, 0.32 + wob, -0.12 + wob2, 0.60 * h)
            put(10, 0.32 - wob2, 0.12 + wob, 0.60 * h)
        elif sitting:
            put(7, 0.12, -(sw + 0.03), 0.62 * h + dz)
            put(8, 0.12, sw + 0.03, 0.62 * h + dz)
            put(9, 0.30, -(sw - 0.02), 0.76)
            put(10, 0.30, sw - 0.02, 0.76)
        else:
            put(7, 0.02, -(sw + 0.03), 0.625 * h)
            put(8, 0.02, sw + 0.03, 0.625 * h)
            put(9, 0.05, -(sw + 0.025), 0.47 * h)
            put(10, 0.05, sw + 0.025, 0.47 * h)
        return np.array([pts[i] for i in range(17)], dtype=float)

    def _held_object(self, a: Agent, sk: np.ndarray) -> tuple[str, np.ndarray] | None:
        if not a.holding:
            return None
        wx, wy, wz = sk[10]
        fx, fy = math.cos(a.heading), math.sin(a.heading)
        rx, ry = -math.sin(a.heading), math.cos(a.heading)
        if a.holding == "phone":
            cx, cy, cz = wx + fx * 0.03, wy + fy * 0.03, wz + 0.05
            hw, hd, hh = 0.04, 0.01, 0.075
        elif a.holding == "cup":
            cx, cy, cz = wx + fx * 0.02, wy + fy * 0.02, wz + 0.02
            hw, hd, hh = 0.045, 0.045, 0.06
        else:  # food
            cx, cy, cz = wx + fx * 0.03, wy + fy * 0.03, wz + 0.02
            hw, hd, hh = 0.06, 0.04, 0.035
        corners = []
        for sl in (-1, 1):
            for sf in (-1, 1):
                for sz in (-1, 1):
                    corners.append((cx + rx * hw * sl + fx * hd * sf, cy + ry * hw * sl + fy * hd * sf, cz + hh * sz))
        return a.holding, np.asarray(corners)

    def _table_items(self, ti: int, world: SimWorld) -> list[tuple[str, np.ndarray]]:
        items: list[tuple[str, np.ndarray]] = []
        cx, cy = TABLE_CENTERS[ti]
        for si in range(4):
            aid = world.seats.get((ti, si))
            if aid is None:
                continue
            a = world.agents.get(aid)
            if a is None or a.state != "seated":
                continue
            sx, sy = _seat_positions(ti)[si]
            px, py = sx + (cx - sx) * 0.55, sy + (cy - sy) * 0.55
            for name in a.table_items:
                if name == a.holding:
                    continue
                if name == "cup":
                    ox, oy, hw, hh = 0.08, 0.0, 0.045, 0.06
                    z = 0.77 + hh
                else:
                    ox, oy, hw, hh = -0.08, 0.05, 0.12, 0.02
                    z = 0.77 + hh
                corners = [
                    (px + ox + dx, py + oy + dy, z + dz)
                    for dx in (-hw, hw)
                    for dy in (-hw, hw)
                    for dz in (-hh, hh)
                ]
                items.append((name, np.asarray(corners)))
        return items

    # ------------------------------------------------------------------ frame

    def render(self, world: SimWorld) -> tuple[np.ndarray, dict]:
        img = self.background.copy()
        t = world.t
        W, H = self.width, self.height
        agents = list(world.agents.values())
        people: list[tuple[float, Agent, np.ndarray, np.ndarray, np.ndarray]] = []
        mins = np.zeros((0, 2))
        maxs = np.zeros((0, 2))
        if agents:
            # Cheap vectorized culling on the body centre before building skeletons.
            centers = np.array([[a.x, a.y, a.height * (0.35 if a.pose == "sit" else 0.5)] for a in agents])
            pcc = self.to_cam(centers)
            uvc = self.project_cam(pcc)
            depth_c = pcc[:, 2]
            ext = 0.8 * np.array([a.height for a in agents]) * self.f / np.maximum(depth_c, 1e-6)
            keep = (
                (depth_c >= 0.3)
                & (uvc[:, 0] >= -ext)
                & (uvc[:, 0] <= W + ext)
                & (uvc[:, 1] >= -ext)
                & (uvc[:, 1] <= H + ext)
            )
            idx = np.flatnonzero(keep).tolist()
            if idx:
                cand = [agents[i] for i in idx]
                sks = [world_skeleton(world, a) for a in cand]
                pc_all = self.to_cam(np.concatenate(sks)).reshape(len(cand), 17, 3)
                ok = pc_all[:, :, 2].min(axis=1) >= NEAR
                uv_all = self.project_cam(pc_all.reshape(-1, 3)).reshape(len(cand), 17, 2)
                sel = np.flatnonzero(ok).tolist()
                for j in sel:
                    people.append((float(depth_c[idx[j]]), cand[j], sks[j], uv_all[j], pc_all[j]))
                if sel:
                    mins = uv_all[sel].min(axis=1)
                    maxs = uv_all[sel].max(axis=1)

        # Only furniture that is in front of (and overlaps) at least one person must be redrawn
        # after that person; everything else is already correct in the baked background.
        redraw: set[int] = set()
        if people and len(self._furniture_bounds):
            fb = self._furniture_bounds
            pad = 0.25 * (maxs[:, 1] - mins[:, 1])
            depths = np.array([q[0] for q in people])
            ov = (
                (fb[None, :, 0] <= (maxs[:, 0] + pad)[:, None])
                & (fb[None, :, 2] >= (mins[:, 0] - pad)[:, None])
                & (fb[None, :, 1] <= (maxs[:, 1] + pad)[:, None])
                & (fb[None, :, 3] >= (mins[:, 1] - pad)[:, None])
                & (self._furniture_depth[None, :] < depths[:, None])
            )
            redraw = set(np.flatnonzero(ov.any(axis=0)).tolist())
        draw_list: list[tuple[float, int, object]] = []
        gt_objects: list[dict] = []
        # Collect every object (table items + held objects) and project them in one batch.
        objects: list[tuple[str, np.ndarray, int | None]] = []
        table_objs: dict[int, list[int]] = {}
        held_objs: dict[int, int] = {}
        for i, (_d, _faces, box) in enumerate(self._furniture_draw):
            if box.items and self._furniture_onscreen[i]:
                for ti in box.items:
                    for name, corners in self._table_items(ti, world):
                        table_objs.setdefault(i, []).append(len(objects))
                        objects.append((name, corners, None))
        for person in people:
            a, sk = person[1], person[2]
            held = self._held_object(a, sk)
            if held is not None:
                held_objs[a.aid] = len(objects)
                objects.append((held[0], held[1], a.aid))
        obj_uv: np.ndarray | None = None
        obj_ok: np.ndarray | None = None
        if objects:
            pc_obj = self.to_cam(np.concatenate([o[1] for o in objects])).reshape(len(objects), 8, 3)
            obj_ok = pc_obj[:, :, 2].min(axis=1) >= NEAR
            obj_uv = self.project_cam(pc_obj.reshape(-1, 3)).reshape(len(objects), 8, 2)

        def draw_obj(k: int) -> None:
            if obj_uv is None or obj_ok is None or not obj_ok[k]:
                return
            name, _corners, owner = objects[k]
            self._draw_object_uv(img, name, obj_uv[k], gt_objects, owner)

        for i, (d, faces, _box) in enumerate(self._furniture_draw):
            if i in redraw:
                draw_list.append((d, 0, (faces, i)))
            else:
                for k in table_objs.get(i, ()):
                    draw_obj(k)
        for person in people:
            draw_list.append((person[0], 1, person))
        draw_list.sort(key=lambda e: -e[0])

        for _d, kind, payload in draw_list:
            if kind == 0:
                faces, fi = payload  # type: ignore[misc]
                for px, color in faces:
                    cv2.fillPoly(img, [px], color)
                for k in table_objs.get(fi, ()):
                    draw_obj(k)
            else:
                depth, a, sk, uv, pc = payload  # type: ignore[misc]
                self._draw_person(img, a, sk, uv, pc, depth)
                k = held_objs.get(a.aid)
                if k is not None:
                    draw_obj(k)

        gt_persons = self._person_gt(people, mins, maxs)
        if self._tablet_box is not None:
            gt_objects.append({"cls": "tablet", "box": self._tablet_box, "aid": None})
        return img, {"persons": gt_persons, "objects": gt_objects, "camera_key": self.camera_key, "t": t}

    def _uv_box(self, uv: np.ndarray) -> tuple[float, float, float, float] | None:
        x1, y1 = uv.min(axis=0)
        x2, y2 = uv.max(axis=0)
        W, H = self.width, self.height
        cx1, cy1 = max(0.0, float(x1)), max(0.0, float(y1))
        cx2, cy2 = min(float(W), float(x2)), min(float(H), float(y2))
        if cx2 - cx1 < 1.0 or cy2 - cy1 < 1.0:
            return None
        return (cx1 / W, cy1 / H, cx2 / W, cy2 / H)

    def _box_of(self, corners: np.ndarray) -> tuple[float, float, float, float] | None:
        pc = self.to_cam(corners)
        if float(pc[:, 2].min()) < NEAR:
            return None
        return self._uv_box(self.project_cam(pc))

    _OBJECT_COLORS: ClassVar[dict[str, tuple[int, int, int]]] = {"phone": (25, 25, 28), "cup": (235, 240, 245), "food": (60, 140, 200)}

    def _draw_object(self, img: np.ndarray, name: str, corners: np.ndarray, gt: list[dict], owner: int | None) -> None:
        pc = self.to_cam(corners)
        if float(pc[:, 2].min()) < NEAR:
            return
        self._draw_object_uv(img, name, self.project_cam(pc), gt, owner)

    def _draw_object_uv(self, img: np.ndarray, name: str, uv: np.ndarray, gt: list[dict], owner: int | None) -> None:
        hull = cv2.convexHull(np.rint(uv).astype(np.int32))
        cv2.fillConvexPoly(img, hull, self._OBJECT_COLORS.get(name, (100, 100, 100)))
        if name == "phone":
            cv2.polylines(img, [hull], True, (120, 120, 130), 1)
        bb = self._uv_box(uv)
        if bb is not None:
            gt.append({"cls": name, "box": bb, "aid": owner})

    def _draw_person(
        self, img: np.ndarray, a: Agent, sk: np.ndarray, uv: np.ndarray, pc: np.ndarray, depth: float
    ) -> None:
        scale = self.f / max(depth, 0.3)
        p = [tuple(q) for q in np.rint(uv).astype(np.int64).tolist()]
        zc = pc[:, 2]
        leg_t = max(1, int(round(0.13 * scale)))
        arm_t = max(1, int(round(0.085 * scale)))
        facing = math.cos(a.heading) * (self.cam.x - a.x) + math.sin(a.heading) * (self.cam.y - a.y) > 0
        # Legs: farther leg first.
        legs = ((11, 13, 15), (12, 14, 16)) if zc[13] >= zc[14] else ((12, 14, 16), (11, 13, 15))
        small = scale * a.height < 40  # figure shorter than ~40 px: skip the fine details
        for hip, knee, ankle in legs:
            if small:
                cv2.line(img, p[hip], p[ankle], a.pants, leg_t)
                continue
            cv2.line(img, p[hip], p[knee], a.pants, leg_t)
            cv2.line(img, p[knee], p[ankle], a.pants, leg_t)
            cv2.circle(img, p[ankle], max(1, leg_t // 2), (25, 25, 25), -1)
        # Torso (slightly widened quadrilateral).
        torso = np.array([p[5], p[6], p[12], p[11]], dtype=np.int32)
        cv2.fillConvexPoly(img, torso, a.shirt)
        if not small:
            cv2.polylines(img, [torso], True, a.shirt, max(1, int(round(0.06 * scale))))
        if a.apron and facing:
            h = a.height
            fx, fy = math.cos(a.heading), math.sin(a.heading)
            rx, ry = -math.sin(a.heading), math.cos(a.heading)
            dz = sk[5][2] - 0.815 * h
            w = 0.06 * h
            pts = [
                (a.x + fx * 0.06 + rx * lat, a.y + fy * 0.06 + ry * lat, z)
                for lat, z in ((-w, 0.70 * h + dz), (w, 0.70 * h + dz), (w, 0.36 * h), (-w, 0.36 * h))
            ]
            ap = self.project_cam(self.to_cam(np.asarray(pts)))
            cv2.fillConvexPoly(img, np.rint(ap).astype(np.int32), (44, 42, 40))
        # Neck and arms (farther arm first).
        neck = ((p[5][0] + p[6][0]) // 2, (p[5][1] + p[6][1]) // 2)
        head_c = ((p[3][0] + p[4][0]) // 2, (p[3][1] + p[4][1]) // 2)
        cv2.line(img, neck, head_c, a.skin, max(1, int(round(0.07 * scale))))
        arms = ((5, 7, 9), (6, 8, 10)) if zc[9] >= zc[10] else ((6, 8, 10), (5, 7, 9))
        hand_r = max(1, int(round(0.045 * scale)))
        for sh, el, wr in arms:
            if small:
                cv2.line(img, p[sh], p[wr], a.shirt, arm_t)
                continue
            cv2.line(img, p[sh], p[el], a.shirt, arm_t)
            cv2.line(img, p[el], p[wr], a.shirt, arm_t)
            cv2.circle(img, p[wr], hand_r, a.skin, -1)
        # Head: hair then face, offset towards the nose when facing the camera.
        r = max(2, int(round(0.105 * (a.height / 1.7) * scale)))
        cv2.circle(img, (head_c[0], head_c[1] - max(1, r // 6)), r, a.hair, -1)
        if facing:
            nose = p[0]
            fcx = int(round(head_c[0] * 0.6 + nose[0] * 0.4))
            fcy = int(round(head_c[1] * 0.6 + nose[1] * 0.4)) + max(1, r // 6)
            cv2.circle(img, (fcx, fcy), max(1, int(r * 0.82)), a.skin, -1)
            if r >= 5:
                cv2.circle(img, p[1], max(1, r // 6), (30, 30, 30), -1)
                cv2.circle(img, p[2], max(1, r // 6), (30, 30, 30), -1)

    def _person_gt(
        self,
        people: list[tuple[float, Agent, np.ndarray, np.ndarray, np.ndarray]],
        mins: np.ndarray,
        maxs: np.ndarray,
    ) -> list[dict]:
        """Ground-truth boxes/keypoints (amodal boxes clipped to the frame, occlusion aware)."""
        W, H = self.width, self.height
        n = len(people)
        if n == 0:
            return []
        depths = np.array([q[0] for q in people])
        heights = np.array([q[1].height for q in people])
        uvs = np.stack([q[3] for q in people])
        scale = self.f / np.maximum(depths, 0.3)
        head_r = 0.11 * (heights / 1.7) * scale
        hc = (uvs[:, 3] + uvs[:, 4]) / 2.0
        bx1 = np.minimum(mins[:, 0] - 0.06 * scale, hc[:, 0] - head_r)
        bx2 = np.maximum(maxs[:, 0] + 0.06 * scale, hc[:, 0] + head_r)
        by1 = np.minimum(mins[:, 1], hc[:, 1] - head_r * 1.15)
        by2 = maxs[:, 1] + 0.03 * scale
        full_area = np.maximum((bx2 - bx1) * (by2 - by1), 1e-6)
        cx1, cy1 = np.maximum(bx1, 0.0), np.maximum(by1, 0.0)
        cx2, cy2 = np.minimum(bx2, float(W)), np.minimum(by2, float(H))
        clip_frac = (np.maximum(cx2 - cx1, 0.0) * np.maximum(cy2 - cy1, 0.0) / full_area).tolist()
        boxes = np.stack([cx1, cy1, cx2, cy2], axis=1)
        boxes_l = boxes.tolist()
        order = np.argsort(depths, kind="stable").tolist()  # nearest first
        # Visible fraction: area not covered by the silhouettes (inner 60 % of the box width) of
        # nearer people (overlaps of several occluders are summed - a slight over-estimate).
        bw0 = boxes[:, 2] - boxes[:, 0]
        sx1 = boxes[:, 0] + 0.2 * bw0
        sx2 = boxes[:, 2] - 0.2 * bw0
        ix = np.minimum(boxes[:, None, 2], sx2[None, :]) - np.maximum(boxes[:, None, 0], sx1[None, :])
        iy = np.minimum(boxes[:, None, 3], boxes[None, :, 3]) - np.maximum(boxes[:, None, 1], boxes[None, :, 1])
        inter = np.clip(ix, 0.0, None) * np.clip(iy, 0.0, None)
        inter *= depths[None, :] < depths[:, None]  # only nearer people occlude
        area = np.maximum(bw0 * (boxes[:, 3] - boxes[:, 1]), 1e-9)
        visible = np.clip(1.0 - inter.sum(axis=1) / area, 0.0, 1.0).tolist()
        # Keypoints: inside-the-frame mask, then hide those behind nearer silhouettes.
        kps = np.empty((n, 17, 3))
        kps[:, :, 0] = uvs[:, :, 0] / W
        kps[:, :, 1] = uvs[:, :, 1] / H
        inside = (uvs[:, :, 0] >= 0) & (uvs[:, :, 0] < W) & (uvs[:, :, 1] >= 0) & (uvs[:, :, 1] < H)
        kps[:, :, 2] = np.where(inside, 0.92, 0.0)
        if n > 1:
            sil = boxes.copy()
            bw = sil[:, 2] - sil[:, 0]
            sil[:, 0] += 0.2 * bw
            sil[:, 2] -= 0.2 * bw
            ku = uvs[:, :, 0][:, :, None]
            kv = uvs[:, :, 1][:, :, None]
            within = (ku >= sil[None, None, :, 0]) & (ku <= sil[None, None, :, 2]) & (kv >= sil[None, None, :, 1]) & (kv <= sil[None, None, :, 3])
            nearer = depths[None, :] < depths[:, None]  # [i, j]: j is nearer than i
            hidden = (within & nearer[:, None, :]).any(axis=2)
            kps[:, :, 2] = np.where(hidden, np.minimum(kps[:, :, 2], 0.15), kps[:, :, 2])
        out: list[dict] = []
        for i in order:
            x1, y1, x2, y2 = boxes_l[i]
            if x2 <= x1 or y2 <= y1:
                continue
            if clip_frac[i] < 0.3 or visible[i] < 0.3 or (y2 - y1) / H < 0.025:
                continue
            a = people[i][1]
            out.append(
                {
                    "aid": a.aid,
                    "kind": a.kind,
                    "employee": a.kind == "employee",
                    "box": (x1 / W, y1 / H, x2 / W, y2 / H),
                    "keypoints": kps[i],
                    "visible": visible[i] * min(1.0, clip_frac[i]),
                    "depth": people[i][0],
                    "pose": a.pose,
                    "moving": a.moving,
                }
            )
        return out
