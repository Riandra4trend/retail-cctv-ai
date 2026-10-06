"""Employee -> work-zone assignment and staff coverage (CV-FR-12, CV-FR-32, architecture 3.1 #11).

Identities are unknown, so an employee is *assigned* to the work/counter zone where they work:

* Seconds spent inside work/counter zones that currently have an active shift are accumulated
  per employee. The employee is assigned to a zone after ``employee_assignment_seconds``.
* While assigned, time back in the assigned zone decays the other zones' accumulators; after
  ``employee_reassignment_seconds`` in another active zone the employee is re-assigned there.
* The assignment is dropped when no active shift covers the zone any more (shift ended).
* :meth:`AssignmentManager.outside` is ``None`` (unknown – never raises an outside-zone alert)
  while unassigned or while the assigned shift is on a break; otherwise whether the employee's
  foot point is outside the assigned zone.

Employees are keyed by ``person_id`` when re-ID is enabled (assignment follows a person across
cameras) and by ``camera:track`` otherwise.

Coverage per zone: ``required`` = sum of ``required_staff`` of the shifts on duty for the zone,
``coverage_pct = min(staff, required) / required * 100`` (``None`` without a required count).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from cctv_contracts.config import ShiftConfig, ZoneConfig
from cctv_contracts.enums import ZoneType

WORK_ZONE_TYPES = frozenset({ZoneType.WORK, ZoneType.COUNTER})


class ShiftIndex:
    """Shift lookups by zone at a given store-local time."""

    def __init__(self, shifts: Sequence[ShiftConfig]) -> None:
        self.shifts = list(shifts)
        self._by_zone: dict[UUID, list[ShiftConfig]] = {}
        for s in self.shifts:
            for z in s.zone_ids:
                self._by_zone.setdefault(z, []).append(s)

    def shifts_for_zone(self, zone_id: UUID) -> list[ShiftConfig]:
        return self._by_zone.get(zone_id, [])

    def on_duty(self, zone_id: UUID, local: datetime) -> list[ShiftConfig]:
        return [s for s in self._by_zone.get(zone_id, []) if s.is_on_shift(local)]

    def active_zone_ids(self, local: datetime) -> set[UUID]:
        """Zones with a shift on duty (breaks included)."""
        return {z for z, shifts in self._by_zone.items() if any(s.is_on_shift(local) for s in shifts)}

    def zone_working(self, zone_id: UUID, local: datetime) -> bool:
        """Any shift covering the zone is in working time (on shift, not on break)."""
        return any(s.is_working_time(local) for s in self._by_zone.get(zone_id, []))

    def zone_in_break(self, zone_id: UUID, local: datetime) -> bool:
        duty = self.on_duty(zone_id, local)
        return bool(duty) and not any(s.is_working_time(local) for s in duty)

    def shift_for_zone(self, zone_id: UUID, local: datetime) -> ShiftConfig | None:
        duty = self.on_duty(zone_id, local)
        working = [s for s in duty if s.is_working_time(local)]
        return (working or duty or [None])[0]

    def required_staff(self, zone_id: UUID, local: datetime) -> int:
        return sum(s.required_staff for s in self.on_duty(zone_id, local))

    def any_working(self, local: datetime) -> bool:
        return any(s.is_working_time(local) for s in self.shifts)


def coverage_pct(staff: int, required: int) -> float | None:
    if required <= 0:
        return None
    return 100.0 * min(staff, required) / required


@dataclass(slots=True)
class _Assignment:
    zone_id: UUID | None = None
    acc: dict[UUID, float] = field(default_factory=dict)
    assigned_at: float | None = None
    # Anonymous, stable identity of the employee behind this assignment. It moves with the
    # assignment when a fragment inherits it, so rule timers (outside zone, phone use) keep
    # running across track fragments and ID swaps instead of restarting.
    identity: str = ""


INHERIT_SECONDS = 20.0
INHERIT_IMAGE_DISTANCE = 0.08  # normalized image units (same camera) at a zero gap ...
INHERIT_IMAGE_SPEED = 0.06  # ... growing per second of gap (the person kept walking unseen)
INHERIT_FLOOR_DISTANCE = 1.0  # metres (calibrated cameras) at a zero gap ...
INHERIT_FLOOR_SPEED = 1.5  # ... plus walking speed x gap
INHERIT_MAX_FLOOR = 6.0
# A replacement track may have been born up to this long before the old track was last seen
# (the tracker's lost-track buffer plus detection jitter).
INHERIT_BORN_BEFORE_SECONDS = 8.0


@dataclass(slots=True)
class _Parked:
    state: _Assignment
    camera: str
    foot: tuple[float, float]
    floor: tuple[float, float] | None
    t: float


class AssignmentManager:
    """Employee assignments keyed by person id (re-ID) or ``camera:track``.

    Track fragmentation is common behind counters (occlusion by colleagues, machines): when an
    employee track ends, its assignment is *parked* for :data:`INHERIT_SECONDS`; a new employee
    track that appears on the same camera close to where it ended inherits it, so the new track
    does not need another ``employee_assignment_seconds`` before outside-zone rules apply.
    """

    def __init__(self) -> None:
        self._states: dict[str, _Assignment] = {}
        self._parked: list[_Parked] = []
        self._next_identity = 0

    def _new_state(self) -> _Assignment:
        self._next_identity += 1
        return _Assignment(identity=f"emp-{self._next_identity}")

    def park(self, key: str, camera: str, foot: tuple[float, float], floor: tuple[float, float] | None, t: float) -> None:
        st = self._states.pop(key, None)
        if st is not None and (st.zone_id is not None or st.acc):
            self._parked.append(_Parked(st, camera, foot, floor, t))

    def inherit(
        self,
        key: str,
        camera: str,
        foot: tuple[float, float],
        floor: tuple[float, float] | None,
        t: float,
        *,
        born: float | None = None,
    ) -> bool:
        """Give a new employee track the parked assignment of a track that just ended nearby.

        The replacement track is often born *before* the old one is parked: the tracker keeps a
        lost track alive for a few seconds while the detector already started a new one. So a
        key that is known but still unassigned may inherit too – as long as it was ``born`` no
        earlier than :data:`INHERIT_BORN_BEFORE_SECONDS` before the parked track was last seen
        (an unrelated employee who has been around for a while never steals an assignment).
        """
        self._parked = [p for p in self._parked if 0.0 <= t - p.t <= INHERIT_SECONDS]
        existing = self._states.get(key)
        if existing is not None and existing.zone_id is not None:
            return False
        best: _Parked | None = None
        best_d = float("inf")
        for p in self._parked:
            if p.camera != camera:
                continue
            if born is not None and born < p.t - INHERIT_BORN_BEFORE_SECONDS:
                continue
            gap = max(0.0, t - p.t)
            if floor is not None and p.floor is not None:
                d = ((floor[0] - p.floor[0]) ** 2 + (floor[1] - p.floor[1]) ** 2) ** 0.5
                ok = d <= min(INHERIT_MAX_FLOOR, INHERIT_FLOOR_DISTANCE + INHERIT_FLOOR_SPEED * gap)
            else:
                d = ((foot[0] - p.foot[0]) ** 2 + (foot[1] - p.foot[1]) ** 2) ** 0.5
                ok = d <= INHERIT_IMAGE_DISTANCE + INHERIT_IMAGE_SPEED * gap
            if ok and d < best_d:
                best, best_d = p, d
        if best is None:
            return False
        self._parked.remove(best)
        state = best.state
        if existing is not None:
            # Keep the zone time the replacement track already accumulated.
            for zone_id, seconds in existing.acc.items():
                state.acc[zone_id] = state.acc.get(zone_id, 0.0) + seconds
        self._states[key] = state
        return True

    def __contains__(self, key: str) -> bool:
        return key in self._states

    def update(
        self,
        t: float,
        dt: float,
        employees: Mapping[str, Iterable[UUID]],
        active_zones: set[UUID],
        *,
        assign_seconds: float,
        reassign_seconds: float,
    ) -> None:
        """``employees``: key -> work/counter zones the employee is currently inside."""
        dt = max(0.0, min(dt, 5.0))
        for key, zones in employees.items():
            zones = set(zones)
            st = self._states.get(key)
            if st is None:
                st = self._states[key] = self._new_state()
            if st.zone_id is not None and st.zone_id not in active_zones:
                st.zone_id = None  # the zone's shift ended
                st.assigned_at = None
                st.acc.clear()
            in_active = zones & active_zones
            for z in in_active:
                st.acc[z] = st.acc.get(z, 0.0) + dt
            if st.zone_id is None:
                if st.acc:
                    best = max(st.acc, key=lambda z: st.acc[z])
                    if st.acc[best] >= assign_seconds and best in active_zones:
                        st.zone_id = best
                        st.assigned_at = t
                        st.acc = {best: st.acc[best]}
                continue
            if st.zone_id in zones:
                for z in list(st.acc):
                    if z != st.zone_id:
                        st.acc[z] = max(0.0, st.acc[z] - dt)
            for z in in_active - {st.zone_id}:
                if st.acc.get(z, 0.0) >= reassign_seconds:
                    st.zone_id = z
                    st.assigned_at = t
                    st.acc = {z: 0.0}
                    break

    def drop_inactive(self, active_zones: set[UUID]) -> None:
        """Unassign everyone whose zone lost its shift (also called for absent employees)."""
        for st in self._states.values():
            if st.zone_id is not None and st.zone_id not in active_zones:
                st.zone_id = None
                st.assigned_at = None
                st.acc.clear()

    def remove(self, key: str) -> None:
        self._states.pop(key, None)

    def rekey(self, old: str, new: str) -> None:
        """Move an assignment to a new key (a track got a re-ID person id)."""
        st = self._states.pop(old, None)
        if st is not None and new not in self._states:
            self._states[new] = st

    def identity(self, key: str) -> str | None:
        """Stable anonymous identity of the employee tracked under ``key`` (None if unknown)."""
        st = self._states.get(key)
        return st.identity if st else None

    def assigned_zone(self, key: str) -> UUID | None:
        st = self._states.get(key)
        return st.zone_id if st else None

    def outside(self, key: str, zones: Iterable[UUID], in_break: bool) -> bool | None:
        z = self.assigned_zone(key)
        if z is None or in_break:
            return None
        return z not in set(zones)

    def clear(self) -> None:
        self._states.clear()


def work_zone_ids(zones: Iterable[ZoneConfig]) -> set[UUID]:
    return {z.id for z in zones if z.type in WORK_ZONE_TYPES}
