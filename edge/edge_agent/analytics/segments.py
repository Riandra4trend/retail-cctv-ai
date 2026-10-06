"""Activity segments (ActivitySegment entity, CV-FR-33) at 1 s resolution.

Every second each live track contributes its smoothed state. Consecutive equal states form a
segment that is closed when the state changes, at every wall-clock 5-minute boundary (so
timelines aggregate cleanly per shift/hour) and when the track ends. Each segment carries the
zone the person was in for most of it, the employee's assigned zone (at the end of the segment),
whether they were mostly inside it, and the shift on duty for that zone. ``unknown`` states
(smoother warm-up) are not reported.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from uuid import UUID

from cctv_contracts.enums import ActivityState, PersonRole

SPLIT_SECONDS = 300.0


@dataclass(slots=True)
class SegmentRecord:
    track_id: str
    person_id: str | None
    camera_id: UUID
    role: PersonRole
    state: ActivityState
    started_at: float
    ended_at: float
    confidence: float
    zone_id: UUID | None
    assigned_zone_id: UUID | None
    in_assigned_zone: bool | None
    shift_id: UUID | None


@dataclass(slots=True)
class _Open:
    camera_id: UUID
    state: ActivityState
    start: float
    last: float
    role: PersonRole
    person_id: str | None
    conf_sum: float = 0.0
    n: int = 0
    zones: Counter = field(default_factory=Counter)
    in_assigned: int = 0
    assigned_known: int = 0
    assigned_zone_id: UUID | None = None
    shift_id: UUID | None = None


class SegmentBuilder:
    def __init__(self, split_seconds: float = SPLIT_SECONDS) -> None:
        self.split = split_seconds
        self._open: dict[str, _Open] = {}

    def _close(self, tid: str, end: float) -> SegmentRecord | None:
        o = self._open.pop(tid, None)
        if o is None:
            return None
        zone = None
        if o.zones:
            zone, count = o.zones.most_common(1)[0]
            if zone is None or count * 2 < o.n:
                zone = zone if count * 2 >= o.n else None
        in_assigned = None
        if o.assigned_known:
            in_assigned = o.in_assigned * 2 >= o.assigned_known
        return SegmentRecord(
            track_id=tid,
            person_id=o.person_id,
            camera_id=o.camera_id,
            role=o.role,
            state=o.state,
            started_at=o.start,
            ended_at=max(end, o.start),
            confidence=min(1.0, max(0.0, o.conf_sum / o.n if o.n else 0.0)),
            zone_id=zone,
            assigned_zone_id=o.assigned_zone_id,
            in_assigned_zone=in_assigned,
            shift_id=o.shift_id,
        )

    def update(
        self,
        t: float,
        track_id: str,
        camera_id: UUID,
        role: PersonRole,
        person_id: str | None,
        state: ActivityState,
        confidence: float,
        zone_id: UUID | None,
        assigned_zone_id: UUID | None,
        in_assigned_zone: bool | None,
        shift_id: UUID | None,
    ) -> list[SegmentRecord]:
        out: list[SegmentRecord] = []
        o = self._open.get(track_id)
        if o is not None:
            boundary = math.floor(t / self.split) * self.split
            if state is not o.state:
                rec = self._close(track_id, t)
                if rec:
                    out.append(rec)
                o = None
            elif o.start < boundary <= t:
                rec = self._close(track_id, boundary)
                if rec:
                    out.append(rec)
                o = self._open[track_id] = _Open(camera_id, state, boundary, t, role, person_id)
        if state is ActivityState.UNKNOWN:
            return out
        if o is None:
            o = self._open[track_id] = _Open(camera_id, state, t, t, role, person_id)
        o.last = t
        o.role = role
        o.person_id = person_id or o.person_id
        o.conf_sum += confidence
        o.n += 1
        o.zones[zone_id] += 1
        if in_assigned_zone is not None:
            o.assigned_known += 1
            o.in_assigned += 1 if in_assigned_zone else 0
        o.assigned_zone_id = assigned_zone_id
        o.shift_id = shift_id
        return out

    def close_track(self, track_id: str, t: float) -> SegmentRecord | None:
        o = self._open.get(track_id)
        if o is None:
            return None
        return self._close(track_id, min(t, o.last + 1.0))

    def close_all(self, t: float) -> list[SegmentRecord]:
        out = []
        for tid in list(self._open):
            rec = self.close_track(tid, t)
            if rec:
                out.append(rec)
        return out

    def open_tracks(self) -> list[str]:
        return list(self._open)
