"""Crowd density per zone (CV-FR-62) and bottleneck detection (CV-FR-63, P1).

* :func:`zone_area_m2` – the configured ``area_m2``, otherwise the floor area of the zone polygon
  projected with the camera homography; ``None`` for uncalibrated cameras (density unknown).
* :class:`BottleneckDetector` – floor grid of :data:`CELL_M` (1 m) cells. Over a sliding
  :data:`WINDOW_SECONDS` (10 s) window it averages, per cell, the number of people (from the
  de-duplicated floor positions) and their walking speed. A cell is congested when its density is
  at least ``bottleneck_density`` people/m2 while the average speed is at most
  ``bottleneck_speed_mps``; it becomes a bottleneck after staying congested for
  ``bottleneck_seconds``. A zone has a bottleneck when a bottleneck cell centre lies in its floor
  polygon.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from uuid import UUID

import numpy as np
from cctv_contracts.config import ZoneConfig
from cctv_contracts.geometry import point_in_polygon, polygon_area, polygon_to_floor

CELL_M = 1.0
WINDOW_SECONDS = 10.0


def zone_floor_polygon(zone: ZoneConfig, homography: np.ndarray | None) -> list[tuple[float, float]] | None:
    if zone.floor_points:
        return [(float(x), float(y)) for x, y in zone.floor_points]
    if homography is None:
        return None
    return polygon_to_floor(homography, zone.points)


def zone_area_m2(zone: ZoneConfig, homography: np.ndarray | None) -> float | None:
    if zone.area_m2:
        return float(zone.area_m2)
    if homography is None:
        return None
    poly = polygon_to_floor(homography, zone.points)
    if poly is None:
        return None
    area = polygon_area(poly)
    return area if area > 1e-3 else None


def density(count: int, area_m2: float | None) -> float | None:
    if not area_m2:
        return None
    return count / area_m2


@dataclass(slots=True)
class FloorSample:
    floor_id: UUID
    x: float
    y: float
    speed: float | None


class BottleneckDetector:
    def __init__(self, cell_m: float = CELL_M, window: float = WINDOW_SECONDS) -> None:
        self.cell = cell_m
        self.window = window
        self._samples: deque[tuple[float, list[FloorSample]]] = deque()
        self._congested_since: dict[tuple[UUID, int, int], float] = {}
        self.cells: set[tuple[UUID, int, int]] = set()

    def reset(self) -> None:
        self._samples.clear()
        self._congested_since.clear()
        self.cells = set()

    def update(
        self,
        t: float,
        people: Sequence[FloorSample],
        *,
        density_threshold: float,
        speed_threshold: float,
        persist_seconds: float,
    ) -> set[tuple[UUID, int, int]]:
        self._samples.append((t, list(people)))
        while self._samples and self._samples[0][0] < t - self.window:
            self._samples.popleft()
        n = len(self._samples)
        counts: dict[tuple[UUID, int, int], int] = {}
        speeds: dict[tuple[UUID, int, int], list[float]] = {}
        for _ts, samples in self._samples:
            for s in samples:
                key = (s.floor_id, int(math.floor(s.x / self.cell)), int(math.floor(s.y / self.cell)))
                counts[key] = counts.get(key, 0) + 1
                if s.speed is not None:
                    speeds.setdefault(key, []).append(s.speed)
        area = self.cell * self.cell
        congested_now: set[tuple[UUID, int, int]] = set()
        for key, c in counts.items():
            dens = (c / max(n, 1)) / area
            sp = speeds.get(key)
            avg_speed = sum(sp) / len(sp) if sp else 0.0
            if dens >= density_threshold and avg_speed <= speed_threshold:
                congested_now.add(key)
        for key in list(self._congested_since):
            if key not in congested_now:
                del self._congested_since[key]
        for key in congested_now:
            self._congested_since.setdefault(key, t)
        self.cells = {k for k, since in self._congested_since.items() if t - since >= persist_seconds}
        return self.cells

    def cell_center(self, key: tuple[UUID, int, int]) -> tuple[float, float]:
        return ((key[1] + 0.5) * self.cell, (key[2] + 0.5) * self.cell)

    def in_polygon(self, floor_id: UUID | None, polygon: Sequence[tuple[float, float]] | None) -> bool:
        if floor_id is None or not polygon:
            return False
        return any(k[0] == floor_id and point_in_polygon(self.cell_center(k), polygon) for k in self.cells)

    def any(self, floor_ids: Iterable[UUID] | None = None) -> bool:
        if floor_ids is None:
            return bool(self.cells)
        ids = set(floor_ids)
        return any(k[0] in ids for k in self.cells)
