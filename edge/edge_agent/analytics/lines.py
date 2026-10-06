"""Directional entrance-line counting (CV-FR-13) and cross-camera de-duplication (CV-FR-50).

:class:`LineCounter` (one per entrance line):

* The side of each foot point is :func:`cctv_contracts.geometry.line_side` (``+1`` right of
  A->B on screen, ``-1`` left, ``0`` on the line – ignored).
* A crossing candidate needs a side flip **and** the movement segment (last point on the old side
  -> current point) must intersect the line segment extended by 5 % at both ends, so walking
  around the end of a short line is not counted.
* The candidate is confirmed after 2 observations on the new side, or when the track ends on the
  new side. Direction is ``in`` when the new side is the line's ``in_side``.
* A track first seen beyond the line produces nothing (no observed flip). The tracker's tentative
  first detection is used as the starting point, so people entering the frame close to the line
  are still counted.
* Fragment stitching: a new track that starts close to where a track was lost moments ago
  (within :data:`STITCH_SECONDS`) continues that track's side state, so a person whose track
  breaks while crossing is still counted once. Across the line this only happens when the new
  start lies ahead of the lost track's motion; the lost track is then superseded.
* Confirmed crossings are deferred: at least :data:`RECROSS_GUARD_SECONDS` (a reverse crossing of
  the same track within that window cancels both – oscillation / jitter) and until the track's
  role is known, at most :data:`ROLE_DEFER_SECONDS`.

:class:`CrossingDeduplicator`: crossings of lines in the same ``counting_group`` on *different*
cameras with the same direction within ``crossing_dedup_window_seconds`` are duplicates when
their floor positions are within ``crossing_dedup_distance_m`` (both calibrated), else when they
carry the same re-ID ``person_id``, else (time only) when the cameras list each other in
``overlaps_with``. Duplicates are emitted with ``duplicate_of`` and never counted.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from uuid import UUID

import numpy as np
from cctv_contracts.config import ZoneConfig
from cctv_contracts.enums import Direction, PersonRole
from cctv_contracts.geometry import (
    apply_homography,
    line_side,
    segment_intersection_point,
    segments_intersect,
    side_name_to_sign,
)

CONFIRM_OBSERVATIONS = 2
RECROSS_GUARD_SECONDS = 1.5
STITCH_SECONDS = 2.5  # a track lost this recently ...
STITCH_DISTANCE = 0.1  # ... this close (normalized, + 0.1 per second of gap) is continued by a new track
ROLE_DEFER_SECONDS = 10.0
LINE_EXTENSION = 0.05


@dataclass(slots=True)
class CrossingEvent:
    line_id: UUID
    zone_version: int
    camera_id: UUID
    counting_group: str | None
    direction: Direction
    ts: float
    track_id: str
    person_id: str | None = None
    role: PersonRole = PersonRole.UNKNOWN
    floor_point: tuple[float, float] | None = None
    duplicate_of: str | None = None

    @property
    def ref(self) -> str:
        return f"{self.camera_id}:{self.track_id}"


@dataclass(slots=True)
class _Pending:
    new_side: int
    t: float
    count: int
    point: tuple[float, float]


@dataclass(slots=True)
class _TrackState:
    side: int
    point: tuple[float, float]
    pending: _Pending | None = None
    deferred: list[CrossingEvent] = field(default_factory=list)
    ended: bool = False
    ended_at: float = 0.0
    last_t: float = 0.0
    last_foot: tuple[float, float] = (0.0, 0.0)
    vel: tuple[float, float] = (0.0, 0.0)  # foot velocity (normalized units per second)
    superseded: bool = False  # a stitched successor track continues this trajectory


RoleLookup = Callable[[str], tuple[PersonRole, str | None]]


class LineCounter:
    def __init__(self, zone: ZoneConfig, homography: np.ndarray | None = None) -> None:
        if not zone.type.is_line:
            raise ValueError("LineCounter needs an entrance_line zone")
        self.zone = zone
        self.homography = homography
        a, b = zone.points[0], zone.points[1]
        self.a = (float(a[0]), float(a[1]))
        self.b = (float(b[0]), float(b[1]))
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        self.a_ext = (self.a[0] - LINE_EXTENSION * dx, self.a[1] - LINE_EXTENSION * dy)
        self.b_ext = (self.b[0] + LINE_EXTENSION * dx, self.b[1] + LINE_EXTENSION * dy)
        self.in_sign = side_name_to_sign(zone.in_side)
        self._tracks: dict[str, _TrackState] = {}

    @property
    def line_id(self) -> UUID:
        return self.zone.id

    def update(self, t: float, track_id: str, foot: tuple[float, float], first_foot: tuple[float, float] | None = None) -> None:
        if not (np.isfinite(foot[0]) and np.isfinite(foot[1])):
            return
        st = self._tracks.get(track_id)
        if st is None:
            start = first_foot if first_foot is not None else foot
            prev = self._stitch_candidate(track_id, start, t)
            if prev is not None:
                # Continue the trajectory of a track that fragmented a moment ago (occlusion,
                # missed detections): its side state (and a pending crossing) carry over.
                prev.superseded = True
                st = _TrackState(side=prev.side, point=prev.point, pending=prev.pending, last_t=t, last_foot=start)
                prev.pending = None
                self._tracks[track_id] = st
                if first_foot is not None and first_foot != foot:
                    self._observe(st, track_id, first_foot, t)
            else:
                st = _TrackState(side=line_side(self.a, self.b, start), point=start, last_t=t, last_foot=start)
                self._tracks[track_id] = st
                if first_foot is None or first_foot == foot:
                    return
        if st.ended or st.superseded:
            return
        self._observe(st, track_id, foot, t)

    def _stitch_candidate(self, track_id: str, start: tuple[float, float], t: float) -> _TrackState | None:
        best: _TrackState | None = None
        best_d = float("inf")
        for tid, st in self._tracks.items():
            if tid == track_id or st.superseded:
                continue
            gap = t - st.last_t
            if gap < 0.3 or gap > STITCH_SECONDS:
                continue  # still being tracked, or lost too long ago
            dx, dy = start[0] - st.last_foot[0], start[1] - st.last_foot[1]
            d = float(np.hypot(dx, dy))
            if d > STITCH_DISTANCE + 0.1 * gap or d >= best_d:
                continue
            new_side = line_side(self.a, self.b, start)
            # Across the line only as a continuation: the new start lies ahead of the lost
            # track's motion (otherwise it is someone else appearing on the other side).
            crossed = new_side != 0 and st.side != 0 and new_side != st.side
            if crossed and dx * st.vel[0] + dy * st.vel[1] <= 0.0:
                continue
            best, best_d = st, d
        return best

    def _observe(self, st: _TrackState, track_id: str, foot: tuple[float, float], t: float) -> None:
        dt = t - st.last_t
        if dt > 1e-3:
            vx = (foot[0] - st.last_foot[0]) / dt
            vy = (foot[1] - st.last_foot[1]) / dt
            st.vel = (0.5 * st.vel[0] + 0.5 * vx, 0.5 * st.vel[1] + 0.5 * vy)
        st.last_t = t
        st.last_foot = foot
        s = line_side(self.a, self.b, foot)
        if s == 0:
            return
        if st.side == 0:
            st.side = s
            st.point = foot
            return
        if st.pending is not None:
            if s == st.pending.new_side:
                st.pending.count += 1
                if st.pending.count >= CONFIRM_OBSERVATIONS:
                    self._confirm(st, track_id)
            else:
                st.pending = None  # bounced back: jitter on the line
            st.point = foot
            return
        if s != st.side:
            if segments_intersect(st.point, foot, self.a_ext, self.b_ext):
                cross = segment_intersection_point(st.point, foot, self.a_ext, self.b_ext) or foot
                st.pending = _Pending(new_side=s, t=t, count=1, point=(float(cross[0]), float(cross[1])))
                if CONFIRM_OBSERVATIONS <= 1:
                    self._confirm(st, track_id)
            else:
                st.side = s  # went around the end of the line
        st.point = foot

    def _confirm(self, st: _TrackState, track_id: str) -> None:
        p = st.pending
        if p is None:
            return
        st.pending = None
        st.side = p.new_side
        direction = Direction.IN if p.new_side == self.in_sign else Direction.OUT
        floor = None
        if self.homography is not None:
            fp = apply_homography(self.homography, [p.point])[0]
            if np.all(np.isfinite(fp)):
                floor = (float(fp[0]), float(fp[1]))
        ev = CrossingEvent(
            line_id=self.zone.id,
            zone_version=self.zone.version,
            camera_id=self.zone.camera_id,
            counting_group=self.zone.counting_group,
            direction=direction,
            ts=p.t,
            track_id=track_id,
            floor_point=floor,
        )
        # Oscillation guard: a reverse crossing shortly after an un-emitted one cancels both.
        if st.deferred:
            last = st.deferred[-1]
            if last.direction != direction and ev.ts - last.ts <= RECROSS_GUARD_SECONDS:
                st.deferred.pop()
                return
        st.deferred.append(ev)

    def track_ended(self, track_id: str, t: float) -> None:
        st = self._tracks.get(track_id)
        if st is None:
            return
        if st.pending is not None:
            self._confirm(st, track_id)  # the track ended on the new side
        st.ended = True
        st.ended_at = t
        if not st.deferred:
            del self._tracks[track_id]

    def collect(self, t: float, roles: RoleLookup) -> list[CrossingEvent]:
        """Emit deferred crossings that passed the guard and whose role is known (or timed out)."""
        out: list[CrossingEvent] = []
        for tid, st in list(self._tracks.items()):
            if not st.deferred:
                if st.ended:
                    del self._tracks[tid]
                continue
            role, pid = roles(tid)
            keep: list[CrossingEvent] = []
            for i, ev in enumerate(st.deferred):
                age = t - ev.ts
                last_one = i == len(st.deferred) - 1
                guard_ok = age >= RECROSS_GUARD_SECONDS or (st.ended and last_one) or not last_one
                role_ok = role is not PersonRole.UNKNOWN or age >= ROLE_DEFER_SECONDS or st.ended
                if guard_ok and role_ok:
                    ev.role = role
                    ev.person_id = pid
                    out.append(ev)
                else:
                    keep.append(ev)
            st.deferred = keep
            if st.ended and not st.deferred:
                del self._tracks[tid]
        return out

    def flush_all(self, t: float, roles: RoleLookup) -> list[CrossingEvent]:
        """Emit everything still deferred (shutdown)."""
        for tid, st in self._tracks.items():
            if st.pending is not None:
                self._confirm(st, tid)
            st.ended = True
        out: list[CrossingEvent] = []
        for tid, st in self._tracks.items():
            role, pid = roles(tid)
            for ev in st.deferred:
                ev.role, ev.person_id = role, pid
                out.append(ev)
        self._tracks.clear()
        return out


class CrossingDeduplicator:
    def __init__(self) -> None:
        self._recent: dict[str, deque[CrossingEvent]] = {}

    def process(
        self,
        ev: CrossingEvent,
        *,
        window_seconds: float,
        distance_m: float,
        overlaps: Mapping[UUID, set[UUID]],
    ) -> CrossingEvent:
        group = ev.counting_group
        if not group:
            return ev
        q = self._recent.setdefault(group, deque())
        while q and q[0].ts < ev.ts - (window_seconds + 30.0):
            q.popleft()
        for o in q:
            if o.camera_id == ev.camera_id or o.direction != ev.direction:
                continue
            if abs(o.ts - ev.ts) > window_seconds:
                continue
            dup = False
            if o.floor_point is not None and ev.floor_point is not None:
                d = float(np.hypot(o.floor_point[0] - ev.floor_point[0], o.floor_point[1] - ev.floor_point[1]))
                dup = d <= distance_m
            elif o.person_id is not None and ev.person_id is not None:
                dup = o.person_id == ev.person_id
            else:
                dup = ev.camera_id in overlaps.get(o.camera_id, set()) or o.camera_id in overlaps.get(ev.camera_id, set())
            if dup:
                ev.duplicate_of = o.ref
                return ev
        q.append(ev)
        return ev
