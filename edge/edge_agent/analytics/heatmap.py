"""Movement heatmaps (CV-FR-60): person-seconds per grid cell per time bucket.

* **Floor grids** (``space="floor"``) use the de-duplicated floor positions of calibrated cameras,
  ``heatmap_cell_m`` cells over the floor plan (``ceil(width / cell) x ceil(height / cell)``).
* **Image grids** (``space="image"``) cover uncalibrated cameras with ``heatmap_image_grid``
  cells; ``cell_size`` is then the cell width as a fraction of the frame width.
* Separate grids per role. Each observation adds ``dt`` seconds (time since the previous
  accumulation, capped at :data:`MAX_DT` = 1 s so gaps never inflate the map) and
  ``speed * dt`` to ``speed_sum`` (so ``speed_sum / value`` is the time-weighted mean speed).
* Buckets are aligned to wall-clock multiples of ``heatmap_bucket_seconds``; only non-zero
  cells are sent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

import numpy as np
from cctv_contracts.enums import PersonRole
from cctv_contracts.messages import HeatmapCell, HeatmapGrid

from ..clock import to_datetime

MAX_DT = 1.0


def bucket_start(t: float, bucket_seconds: int) -> float:
    return math.floor(t / bucket_seconds) * bucket_seconds


@dataclass(slots=True)
class _Grid:
    value: np.ndarray
    speed: np.ndarray
    cell: float
    gw: int
    gh: int


class HeatmapAccumulator:
    def __init__(self, bucket_seconds: int, cell_m: float, image_grid: tuple[int, int]) -> None:
        self.bucket_seconds = int(bucket_seconds)
        self.cell_m = float(cell_m)
        self.image_grid = (int(image_grid[0]), int(image_grid[1]))
        self._bucket: float | None = None
        self._floor: dict[tuple[UUID, PersonRole], _Grid] = {}
        self._image: dict[tuple[UUID, PersonRole], _Grid] = {}

    def configure(self, bucket_seconds: int, cell_m: float, image_grid: tuple[int, int], t: float) -> list[HeatmapGrid]:
        """Apply new settings; flushes the current bucket when the layout changes."""
        changed = (int(bucket_seconds), float(cell_m), tuple(image_grid)) != (self.bucket_seconds, self.cell_m, self.image_grid)
        out = self.flush_all(t) if changed else []
        self.bucket_seconds = int(bucket_seconds)
        self.cell_m = float(cell_m)
        self.image_grid = (int(image_grid[0]), int(image_grid[1]))
        return out

    def _ensure_bucket(self, t: float) -> None:
        if self._bucket is None:
            self._bucket = bucket_start(t, self.bucket_seconds)

    def add_floor(self, t: float, floor_id: UUID, dims: tuple[float, float], x: float, y: float, role: PersonRole, dt: float, speed: float | None) -> None:
        if dt <= 0 or not (math.isfinite(x) and math.isfinite(y)):
            return
        self._ensure_bucket(t)
        dt = min(MAX_DT, dt)
        key = (floor_id, role)
        g = self._floor.get(key)
        if g is None:
            gw = max(1, int(math.ceil(dims[0] / self.cell_m)))
            gh = max(1, int(math.ceil(dims[1] / self.cell_m)))
            g = self._floor[key] = _Grid(np.zeros((gh, gw)), np.zeros((gh, gw)), self.cell_m, gw, gh)
        ix = int(x // self.cell_m)
        iy = int(y // self.cell_m)
        if 0 <= ix < g.gw and 0 <= iy < g.gh:
            g.value[iy, ix] += dt
            if speed is not None and speed > 0:
                g.speed[iy, ix] += speed * dt

    def add_image(self, t: float, camera_id: UUID, u: float, v: float, role: PersonRole, dt: float) -> None:
        if dt <= 0 or not (math.isfinite(u) and math.isfinite(v)):
            return
        self._ensure_bucket(t)
        dt = min(MAX_DT, dt)
        gw, gh = self.image_grid
        key = (camera_id, role)
        g = self._image.get(key)
        if g is None:
            g = self._image[key] = _Grid(np.zeros((gh, gw)), np.zeros((gh, gw)), 1.0 / gw, gw, gh)
        ix = min(gw - 1, max(0, int(u * gw)))
        iy = min(gh - 1, max(0, int(v * gh)))
        g.value[iy, ix] += dt

    def _grids(self) -> list[HeatmapGrid]:
        if self._bucket is None:
            return []
        start = to_datetime(self._bucket)
        out: list[HeatmapGrid] = []
        for space, store in (("floor", self._floor), ("image", self._image)):
            for (ref, role), g in store.items():
                ys, xs = np.nonzero(g.value > 0)
                if len(xs) == 0:
                    continue
                cells = [
                    HeatmapCell(ix=int(ix), iy=int(iy), value=round(float(g.value[iy, ix]), 3), speed_sum=round(float(g.speed[iy, ix]), 3))
                    for iy, ix in zip(ys.tolist(), xs.tolist(), strict=True)
                ]
                out.append(
                    HeatmapGrid(
                        bucket_start=start,
                        bucket_seconds=self.bucket_seconds,
                        space=space,  # type: ignore[arg-type]
                        floor_id=ref if space == "floor" else None,
                        camera_id=ref if space == "image" else None,
                        cell_size=g.cell,
                        grid_w=g.gw,
                        grid_h=g.gh,
                        role=role,
                        cells=cells,
                    )
                )
        return out

    def flush_if_due(self, t: float) -> list[HeatmapGrid]:
        if self._bucket is None or t < self._bucket + self.bucket_seconds:
            return []
        out = self._grids()
        self._floor.clear()
        self._image.clear()
        self._bucket = bucket_start(t, self.bucket_seconds)
        return out

    def flush_all(self, t: float) -> list[HeatmapGrid]:
        out = self._grids()
        self._floor.clear()
        self._image.clear()
        self._bucket = None
        return out
