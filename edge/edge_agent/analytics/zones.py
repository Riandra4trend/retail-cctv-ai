"""Zone membership with hysteresis and dwell visits (CV-FR-10/11/14, CV-FR-61).

One :class:`ZoneEngine` per camera evaluates that camera's *area* zones (lines are handled by
:mod:`~edge_agent.analytics.lines`) against each track's foot point (bottom centre of the box):

* **Enter** after :data:`ENTER_OBSERVATIONS` (2) consecutive inside observations; the visit starts
  at the first of them.
* **Exit** after :data:`EXIT_SECONDS` (1 s) continuously outside; the visit ends at the last inside
  observation. While inside, points up to :data:`BOUNDARY_EPS` outside the polygon still count as
  inside so a foot point sitting on the edge does not flicker.
* **Visits** – a re-entry within ``visit_merge_gap_seconds`` of the exit continues the same visit;
  visits shorter than ``min_visit_seconds`` are dropped. A lost track closes its visits at its
  last inside observation. Every visit carries the zone version that was active (CV-FR-14); a
  config change that alters a zone closes its open visits, unchanged zones keep their state.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID

import cv2
import numpy as np
from cctv_contracts.config import ZoneConfig
from cctv_contracts.enums import PersonRole, ZoneType

ENTER_OBSERVATIONS = 2
EXIT_SECONDS = 1.0
BOUNDARY_EPS = 0.01  # normalized image units
_SCALE = 1000.0


@dataclass(slots=True)
class VisitRecord:
    zone_id: UUID
    zone_version: int
    camera_id: UUID
    track_id: str
    person_id: str | None
    role: PersonRole
    entered_at: float
    exited_at: float

    @property
    def duration(self) -> float:
        return max(0.0, self.exited_at - self.entered_at)


@dataclass(slots=True)
class _Membership:
    inside: bool = False
    streak: int = 0
    streak_start: float = 0.0
    last_inside: float = 0.0
    outside_since: float | None = None
    visit_start: float | None = None
    pending_exit: float | None = None  # visit ended at this time, waiting for the merge window


class _Zone:
    __slots__ = ("cfg", "contour")

    def __init__(self, cfg: ZoneConfig) -> None:
        self.cfg = cfg
        self.contour = (np.asarray(cfg.points, dtype=np.float32) * _SCALE).reshape(-1, 1, 2)

    def signed_distance(self, pt: tuple[float, float]) -> float:
        """Positive inside, negative outside (normalized units)."""
        return cv2.pointPolygonTest(self.contour, (float(pt[0]) * _SCALE, float(pt[1]) * _SCALE), True) / _SCALE


RoleLookup = Callable[[str], tuple[PersonRole, str | None]]


class ZoneEngine:
    def __init__(
        self,
        camera_id: UUID,
        zones: Iterable[ZoneConfig],
        *,
        merge_gap: float = 3.0,
        min_visit: float = 2.0,
    ) -> None:
        self.camera_id = camera_id
        self.merge_gap = merge_gap
        self.min_visit = min_visit
        self._zones: dict[UUID, _Zone] = {}
        self._state: dict[tuple[str, UUID], _Membership] = {}
        self._ready: list[VisitRecord] = []
        self._roles: dict[str, tuple[PersonRole, str | None]] = {}
        for z in zones:
            if z.camera_id == camera_id and not z.type.is_line:
                self._zones[z.id] = _Zone(z)

    # ------------------------------------------------------------------ configuration

    @property
    def zones(self) -> list[ZoneConfig]:
        return [z.cfg for z in self._zones.values()]

    def zone(self, zone_id: UUID) -> ZoneConfig | None:
        z = self._zones.get(zone_id)
        return z.cfg if z else None

    def set_params(self, merge_gap: float, min_visit: float) -> None:
        self.merge_gap = merge_gap
        self.min_visit = min_visit

    def set_zones(self, zones: Iterable[ZoneConfig], t: float) -> list[VisitRecord]:
        """Replace the zone set; zones whose id+version are unchanged keep their state."""
        new = {z.id: z for z in zones if z.camera_id == self.camera_id and not z.type.is_line}
        closed: list[VisitRecord] = []
        for zid, old in list(self._zones.items()):
            cfg = new.get(zid)
            if cfg is None or cfg.version != old.cfg.version or cfg.points != old.cfg.points:
                closed.extend(self._close_zone(zid, t))
                del self._zones[zid]
        for zid, cfg in new.items():
            if zid in self._zones:
                self._zones[zid].cfg = cfg  # same geometry/version: metadata may change (name, capacity)
            else:
                self._zones[zid] = _Zone(cfg)
        return closed

    # ------------------------------------------------------------------ updates

    def update(self, t: float, feet: Mapping[str, tuple[float, float]], roles: Mapping[str, tuple[PersonRole, str | None]]) -> None:
        """Feed the foot points of all tracks *observed* in this frame."""
        self._roles.update(roles)
        for tid, pt in feet.items():
            if not (np.isfinite(pt[0]) and np.isfinite(pt[1])):
                continue
            for zid, z in self._zones.items():
                key = (tid, zid)
                m = self._state.get(key)
                d = z.signed_distance(pt)
                if m is None:
                    if d < 0:
                        continue  # never been inside: nothing to track
                    m = self._state[key] = _Membership()
                inside = d >= (-BOUNDARY_EPS if m.inside else 0.0)
                self._step(m, inside, t, tid, z.cfg)

    def _step(self, m: _Membership, inside: bool, t: float, tid: str, cfg: ZoneConfig) -> None:
        if inside:
            m.outside_since = None
            m.last_inside = t
            if m.inside:
                return
            if m.streak == 0:
                m.streak_start = t
            m.streak += 1
            if m.streak >= ENTER_OBSERVATIONS:
                m.inside = True
                m.streak = 0
                if m.pending_exit is not None and m.streak_start - m.pending_exit <= self.merge_gap:
                    m.pending_exit = None  # re-entry within the merge gap: same visit
                else:
                    if m.pending_exit is not None:
                        self._finalize(m, tid, cfg)
                    m.visit_start = m.streak_start
        else:
            m.streak = 0
            if not m.inside:
                return
            if m.outside_since is None:
                m.outside_since = t
            if t - m.outside_since >= EXIT_SECONDS - 1e-9:
                m.inside = False
                m.outside_since = None
                m.pending_exit = m.last_inside

    def _finalize(self, m: _Membership, tid: str, cfg: ZoneConfig, end: float | None = None) -> None:
        if m.visit_start is None:
            m.pending_exit = None
            return
        exit_t = end if end is not None else (m.pending_exit if m.pending_exit is not None else m.last_inside)
        role, pid = self._roles.get(tid, (PersonRole.UNKNOWN, None))
        if exit_t - m.visit_start >= self.min_visit:
            self._ready.append(
                VisitRecord(cfg.id, cfg.version, self.camera_id, tid, pid, role, m.visit_start, max(exit_t, m.visit_start))
            )
        m.visit_start = None
        m.pending_exit = None

    def track_lost(self, track_id: str, t: float) -> None:
        """The tracker removed the track: close its visits at the last inside observation."""
        for (tid, zid), m in list(self._state.items()):
            if tid != track_id:
                continue
            z = self._zones.get(zid)
            if z is not None and (m.inside or m.pending_exit is not None):
                self._finalize(m, tid, z.cfg, end=m.last_inside)
            del self._state[(tid, zid)]
        self._roles.pop(track_id, None)

    def _close_zone(self, zone_id: UUID, t: float) -> list[VisitRecord]:
        z = self._zones.get(zone_id)
        before = len(self._ready)
        for (tid, zid), m in list(self._state.items()):
            if zid != zone_id:
                continue
            if z is not None and (m.inside or m.pending_exit is not None):
                self._finalize(m, tid, z.cfg, end=t if m.inside else None)
            del self._state[(tid, zid)]
        closed = self._ready[before:]
        del self._ready[before:]
        return closed

    def close_all(self, t: float) -> list[VisitRecord]:
        """Close every open visit now (shutdown / camera removed)."""
        for (tid, zid), m in list(self._state.items()):
            z = self._zones.get(zid)
            if z is not None and (m.inside or m.pending_exit is not None):
                self._finalize(m, tid, z.cfg, end=t if m.inside else None)
        self._state.clear()
        return self.drain(t)

    def drain(self, t: float) -> list[VisitRecord]:
        """Finalize visits whose merge window elapsed and return all completed visits."""
        for (tid, zid), m in list(self._state.items()):
            if m.pending_exit is not None and not m.inside and t - m.pending_exit > self.merge_gap:
                if m.streak > 0 and m.streak_start - m.pending_exit <= self.merge_gap:
                    continue  # a re-entry inside the merge window is being confirmed
                z = self._zones.get(zid)
                if z is not None:
                    self._finalize(m, tid, z.cfg)
                if m.streak == 0:
                    del self._state[(tid, zid)]
        out = self._ready
        self._ready = []
        return out

    # ------------------------------------------------------------------ queries

    def memberships(self, track_id: str) -> set[UUID]:
        return {zid for (tid, zid), m in self._state.items() if tid == track_id and m.inside}

    def all_memberships(self) -> dict[str, set[UUID]]:
        out: dict[str, set[UUID]] = {}
        for (tid, zid), m in self._state.items():
            if m.inside:
                out.setdefault(tid, set()).add(zid)
        return out

    def members(self, zone_id: UUID) -> set[str]:
        return {tid for (tid, zid), m in self._state.items() if zid == zone_id and m.inside}

    def zone_types_of(self, zone_ids: Iterable[UUID]) -> frozenset[ZoneType]:
        return frozenset(self._zones[z].cfg.type for z in zone_ids if z in self._zones)

    def open_visit_start(self, track_id: str, zone_id: UUID) -> float | None:
        m = self._state.get((track_id, zone_id))
        return m.visit_start if m and m.inside else None
