"""Zone and store occupancy (CV-FR-23, CV-FR-51).

* **Per zone** – members of the zone (tracks whose foot point is inside, with hysteresis) split
  by role; capacity % when the zone has a capacity.
* **Visible people** (:func:`merge_visible`) – unique people across cameras. Calibrated cameras
  project foot points to the floor; points from *different* cameras within
  :data:`MERGE_RADIUS_M` (0.6 m) are greedily merged into one person (two tracks of the same
  camera are never merged – two people can stand together). Points beyond the horizon or outside
  the floor plan (e.g. passers-by outside the glass front) are not store occupants. Uncalibrated
  cameras only count tracks inside one of their zones.
* **Store occupancy** (:class:`OccupancyTracker`) per :class:`~cctv_contracts.enums.OccupancyMode`:
  ``line_balance`` = entries - exits (all roles, de-duplicated) since the daily reset at
  ``store.day_reset_time`` local; ``visible`` = visible unique people (5 s median); ``hybrid`` =
  the non-employee line balance plus the visible employees (staff often use a staff entrance),
  with the balance corrected upwards when more people are *persistently* visible than it
  claims (see :class:`OccupancyTracker`). Never negative. While the store is closed
  and nobody has been visible for 30 min, the balance is reset (people who left unseen). The peak
  and its time are kept per day.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import time, timedelta
from uuid import UUID

from cctv_contracts.enums import Direction, OccupancyMode, PersonRole
from cctv_contracts.schedule import to_local

from ..clock import to_datetime

MERGE_RADIUS_M = 0.6
STRAGGLER_RESET_SECONDS = 30 * 60
UPWARD_WINDOW_SECONDS = 20.0
VISIBLE_SMOOTH_SECONDS = 5.0
FLOOR_MARGIN_M = 0.25


@dataclass(slots=True)
class VisiblePerson:
    camera_id: UUID
    track_id: str
    role: PersonRole
    floor_id: UUID | None = None
    floor: tuple[float, float] | None = None  # metres; None when uncalibrated / beyond horizon
    in_zone: bool = False  # inside one of its camera's area zones
    person_id: str | None = None
    speed: float | None = None  # m/s


@dataclass(slots=True)
class PersonCluster:
    members: list[VisiblePerson] = field(default_factory=list)
    floor_id: UUID | None = None
    x: float = 0.0
    y: float = 0.0
    has_floor: bool = False

    @property
    def role(self) -> PersonRole:
        roles = Counter(m.role for m in self.members if m.role is not PersonRole.UNKNOWN)
        if not roles:
            return PersonRole.UNKNOWN
        # Ties go to employee (an employee seen as "unknown" by another camera is still staff).
        best = max(roles.values())
        if roles.get(PersonRole.EMPLOYEE, 0) == best:
            return PersonRole.EMPLOYEE
        return roles.most_common(1)[0][0]

    @property
    def speed(self) -> float | None:
        sp = [m.speed for m in self.members if m.speed is not None]
        return sum(sp) / len(sp) if sp else None

    @property
    def key(self) -> str:
        m = min(self.members, key=lambda v: (str(v.camera_id), v.track_id))
        return m.person_id or f"{m.camera_id}:{m.track_id}"


def merge_visible(
    people: Iterable[VisiblePerson],
    floor_dims: Mapping[UUID, tuple[float, float]],
    radius: float = MERGE_RADIUS_M,
) -> list[PersonCluster]:
    clusters: list[PersonCluster] = []
    calibrated: list[VisiblePerson] = []
    for p in people:
        if p.floor is not None and p.floor_id is not None:
            dims = floor_dims.get(p.floor_id)
            x, y = p.floor
            if dims is not None and not (-FLOOR_MARGIN_M <= x <= dims[0] + FLOOR_MARGIN_M and -FLOOR_MARGIN_M <= y <= dims[1] + FLOOR_MARGIN_M):
                continue  # outside the floor plan: not in the store
            calibrated.append(p)
        elif p.in_zone:
            clusters.append(PersonCluster(members=[p], floor_id=p.floor_id))
    calibrated.sort(key=lambda v: (str(v.camera_id), v.track_id))
    floor_clusters: list[PersonCluster] = []
    for p in calibrated:
        assert p.floor is not None
        best: PersonCluster | None = None
        best_d = radius
        for c in floor_clusters:
            if c.floor_id != p.floor_id or any(m.camera_id == p.camera_id for m in c.members):
                continue
            d = ((c.x - p.floor[0]) ** 2 + (c.y - p.floor[1]) ** 2) ** 0.5
            if d <= best_d:
                best, best_d = c, d
        if best is None:
            floor_clusters.append(PersonCluster(members=[p], floor_id=p.floor_id, x=p.floor[0], y=p.floor[1], has_floor=True))
        else:
            n = len(best.members)
            best.x = (best.x * n + p.floor[0]) / (n + 1)
            best.y = (best.y * n + p.floor[1]) / (n + 1)
            best.members.append(p)
    return floor_clusters + clusters


def day_key(t: float, tz: str, reset: time) -> str:
    """Business day (local date shifted by the daily reset time)."""
    loc = to_local(to_datetime(t), tz) - timedelta(hours=reset.hour, minutes=reset.minute, seconds=reset.second)
    return loc.strftime("%Y-%m-%d")


@dataclass(slots=True)
class ZoneCount:
    total: int = 0
    employees: int = 0
    customers: int = 0
    unknown: int = 0

    def add(self, role: PersonRole) -> None:
        self.total += 1
        if role is PersonRole.EMPLOYEE:
            self.employees += 1
        elif role is PersonRole.CUSTOMER:
            self.customers += 1
        else:
            self.unknown += 1

    @property
    def non_employees(self) -> int:
        return self.total - self.employees


def zone_counts(members: Mapping[UUID, Sequence[PersonRole]]) -> dict[UUID, ZoneCount]:
    out: dict[UUID, ZoneCount] = {}
    for zid, roles in members.items():
        zc = ZoneCount()
        for r in roles:
            zc.add(r)
        out[zid] = zc
    return out


def capacity_pct(count: int, capacity: int | None) -> float | None:
    if not capacity:
        return None
    return 100.0 * count / capacity


class OccupancyTracker:
    """Store occupancy per :class:`~cctv_contracts.enums.OccupancyMode` (see the module docstring).

    The line balance is kept separately for non-employees and employees (employees often use a
    staff entrance that has no counting line). ``hybrid`` is::

        max(nonemp_balance + max(employees_visible, employee_balance), visible)

    where the non-employee balance is corrected upwards only by a *sustained* visible excess
    (the minimum of the visible non-employee count over :data:`UPWARD_WINDOW_SECONDS`), so short
    double-count spikes from cross-camera de-duplication never inflate the balance for the rest
    of the day; ``employees_visible`` is the median visible employee count over the same window.
    """

    def __init__(self, tz: str, day_reset: time, mode: OccupancyMode, capacity: int | None) -> None:
        self.tz = tz
        self.day_reset = day_reset
        self.mode = mode
        self.capacity = capacity
        self.balance_nonemp = 0
        self.balance_emp = 0
        self.entries = 0  # non-employee entries today (customers + unknown)
        self.exits = 0
        self.employee_entries = 0
        self.employee_exits = 0
        self.occupancy = 0
        self.visible = 0
        self.visible_employees = 0
        self.peak = 0
        self.peak_at: float | None = None
        self._day: str | None = None
        self._last_visible_t: float | None = None
        self._hist: deque[tuple[float, int, int]] = deque()  # (t, visible total, visible employees)

    @property
    def balance(self) -> int:
        """Line balance over all roles (``line_balance`` mode)."""
        return self.balance_nonemp + self.balance_emp

    def configure(self, tz: str, day_reset: time, mode: OccupancyMode, capacity: int | None) -> None:
        self.tz, self.day_reset, self.mode, self.capacity = tz, day_reset, mode, capacity

    def _rollover(self, t: float) -> bool:
        key = day_key(t, self.tz, self.day_reset)
        if self._day is None:
            self._day = key
            return False
        if key != self._day:
            self._day = key
            self.balance_nonemp = self.balance_emp = 0
            self.entries = self.exits = self.employee_entries = self.employee_exits = 0
            self.peak = 0
            self.peak_at = None
            self._hist.clear()
            return True
        return False

    def on_crossing(self, t: float, direction: Direction, role: PersonRole) -> None:
        """A counted (non-duplicate) crossing."""
        self._rollover(t)
        employee = role is PersonRole.EMPLOYEE
        if direction is Direction.IN:
            if employee:
                self.balance_emp += 1
                self.employee_entries += 1
            else:
                self.balance_nonemp += 1
                self.entries += 1
        else:
            if employee:
                self.balance_emp = max(0, self.balance_emp - 1)
                self.employee_exits += 1
            else:
                self.balance_nonemp = max(0, self.balance_nonemp - 1)
                self.exits += 1

    def update(self, t: float, visible: int, is_open: bool, visible_employees: int = 0) -> int:
        reset = self._rollover(t)
        self.visible = max(0, int(visible))
        self.visible_employees = max(0, min(self.visible, int(visible_employees)))
        if self.visible > 0 or self._last_visible_t is None or reset:
            self._last_visible_t = t
        if not is_open and self.visible == 0 and t - (self._last_visible_t or t) >= STRAGGLER_RESET_SECONDS:
            self.balance_nonemp = self.balance_emp = 0
        hist = self._hist
        if hist and t < hist[-1][0]:
            hist.clear()  # clock went backwards
        hist.append((t, self.visible, self.visible_employees))
        while hist and hist[0][0] < t - UPWARD_WINDOW_SECONDS:
            hist.popleft()
        if self.mode is OccupancyMode.LINE_BALANCE:
            occ = self.balance
        elif self.mode is OccupancyMode.VISIBLE:
            recent = sorted(v for ts, v, _e in hist if ts >= t - VISIBLE_SMOOTH_SECONDS)
            occ = recent[len(recent) // 2] if recent else self.visible
        else:
            mature = t - hist[0][0] >= 0.5 * UPWARD_WINDOW_SECONDS
            robust_total = min(v for _ts, v, _e in hist) if mature else 0
            robust_nonemp = min(v - e for _ts, v, e in hist) if mature else 0
            emps = sorted(e for _ts, _v, e in hist)
            emp_visible = emps[len(emps) // 2]
            self.balance_nonemp = max(self.balance_nonemp, robust_nonemp)  # sustained upward correction
            occ = max(self.balance_nonemp + max(emp_visible, self.balance_emp), robust_total)
        self.occupancy = max(0, occ)
        if self.occupancy > self.peak:
            self.peak = self.occupancy
            self.peak_at = t
        return self.occupancy

    @property
    def occupancy_pct(self) -> float | None:
        return capacity_pct(self.occupancy, self.capacity)
