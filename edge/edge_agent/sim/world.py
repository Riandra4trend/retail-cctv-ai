"""Deterministic café simulation on the shared demo scene (:data:`cctv_contracts.demo.DEMO_SCENE`).

Agents live on the floor plan in metres (``x`` east, ``y`` towards the street, as in the demo
module). The world is stepped in fixed 0.2 s increments by :meth:`SimWorld.advance_to`, so the
same seed and the same sequence of query times always produce the same scene.

Population
----------
* **Employees** – ``required_staff`` per active shift (baristas behind the bar, a cashier at the
  till). They arrive from / leave to the staff room at shift changes, take their breaks in the
  break corner, and move between bar stations while working.
* **Customers** – Poisson arrivals following a time-of-day profile (peaks 7-9, 12-13, 16-18,
  nothing while the store is closed) scaled by ``traffic``, in groups of 1-3. Flow: door ->
  queue tail -> order at the counter (40-90 s) -> pickup (30-120 s) -> 60 % sit at a free table
  for 10-40 min (drinking / eating / sometimes a phone) -> door.
* **Passers-by** on the pavement outside the glass front (they never cross the entrance line).

Anomalies (rates scaled by ``anomaly_rate``): employee phone use 1-6 min, employee leaving the
work zone for 2-9 min (storage room or break corner), a customer wandering into the staff-only
storage room, crowd bursts. :meth:`SimWorld.force_anomaly` triggers any of them immediately
(test hook).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Literal

from cctv_contracts.demo import DEMO_SCENE, TABLE_CENTERS, DemoScene
from cctv_contracts.schedule import BreakWindow, ShiftSchedule, TimeWindow, to_local

from ..clock import to_datetime

Point = tuple[float, float]
AgentKind = Literal["employee", "customer", "passerby"]
Pose = Literal["stand", "walk", "sit", "phone", "drink", "eat", "work"]

STEP_SECONDS = 0.2

# --- layout anchors (floor metres) -----------------------------------------------------------
DOOR_OUT: Point = (2.0, 10.4)
DOOR: Point = (2.0, 9.0)
ENTRY: Point = (2.2, 7.6)
HUB: Point = (4.6, 6.9)
SEATING_EDGE_X = 8.72
PICKUP: Point = (4.0, 2.7)
STAFF_ROOM: Point = (0.95, 3.7)
STAFF_PASSAGE_IN: Point = (0.85, 1.4)  # behind the counter, next to the passage
STAFF_PASSAGE: Point = (0.85, 2.3)
BREAK_SPOT: Point = (0.95, 6.3)
CASHIER_STATION: Point = (7.0, 1.25)
BAR_STATIONS: tuple[Point, ...] = ((1.8, 0.95), (2.8, 1.45), (3.7, 0.95), (4.6, 1.45), (5.4, 0.95), (3.2, 1.5))
QUEUE_X = 7.65  # off the bar camera's line of sight to the till
QUEUE_HEAD_Y = 2.6
QUEUE_SPACING = 0.45
COUNTER_Y = (1.95, 2.2)  # physical counter between the bar/counter zones and the customer side
COUNTER_X = (1.3, 8.6)
STORE_W = 14.0
STORE_H = 9.0
ENTRANCE_LINE_Y = 8.2
ENTRANCE_LINE_X = (0.7, 3.3)

UNIFORM_BGR = (63, 95, 31)  # #1f5f3f
APRON_BGR = (44, 42, 40)
CUSTOMER_SHIRTS: tuple[tuple[int, int, int], ...] = (
    (40, 40, 200),
    (180, 100, 40),
    (230, 230, 230),
    (128, 128, 128),
    (35, 35, 35),
    (40, 200, 230),
    (100, 40, 20),
    (160, 190, 210),
    (180, 140, 230),
    (40, 70, 120),
    (30, 120, 240),
    (230, 180, 120),
    (40, 20, 120),
    (140, 50, 110),
    (90, 90, 160),
    (200, 160, 60),
)
PANTS: tuple[tuple[int, int, int], ...] = ((40, 30, 25), (90, 60, 40), (30, 30, 30), (120, 110, 100), (70, 50, 60))
SKIN: tuple[tuple[int, int, int], ...] = ((150, 180, 220), (110, 150, 200), (80, 115, 165), (60, 85, 130))
HAIR: tuple[tuple[int, int, int], ...] = ((20, 20, 25), (30, 40, 60), (60, 80, 110), (25, 25, 35))

# Customers per hour by local hour (store open 07-22); peaks 7-9, 12-13, 16-18.
# Values are customer *groups* per hour (mean group size ~1.4).
HOURLY_PROFILE: dict[int, float] = {
    7: 26, 8: 30, 9: 16, 10: 12, 11: 16, 12: 32, 13: 18, 14: 12, 15: 14, 16: 26, 17: 28, 18: 18, 19: 16, 20: 12, 21: 8,
}
PASSERBY_PER_HOUR = 50.0


@dataclass
class Agent:
    aid: int
    kind: AgentKind
    x: float
    y: float
    height: float
    shirt: tuple[int, int, int]
    pants: tuple[int, int, int]
    skin: tuple[int, int, int]
    hair: tuple[int, int, int]
    apron: bool = False
    speed: float = 1.2
    heading: float = math.pi / 2
    path: list[Point] = field(default_factory=list)
    pose: Pose = "stand"
    state: str = "idle"
    state_until: float = 0.0
    walk_phase: float = 0.0
    moving: bool = False
    holding: str | None = None  # object in the right hand: phone / cup / food
    table_items: tuple[str, ...] = ()
    face_point: Point | None = None
    # employees
    role: str | None = None
    shift_key: str | None = None
    station: Point | None = None
    anomaly: str | None = None
    anomaly_until: float = 0.0
    next_station_change: float = 0.0
    # customers
    queue_slot: int | None = None
    table_idx: int | None = None
    seat_idx: int | None = None
    seat_until: float = 0.0
    seated_phone: bool = False
    has_food: bool = False
    next_bite: float = 0.0
    gesture_until: float = 0.0
    group: int = 0
    browse: bool = False
    takeaway: bool = False
    leave_after: float = 0.0
    despawn_x: float = -1.5
    last_y: float = 0.0
    last_x: float = 0.0

    @property
    def is_employee(self) -> bool:
        return self.kind == "employee"


def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _seat_positions(table_idx: int) -> list[Point]:
    cx, cy = TABLE_CENTERS[table_idx]
    return [(cx - 0.62, cy), (cx + 0.62, cy), (cx, cy - 0.62), (cx, cy + 0.62)]


def _shift_schedule(s: object) -> ShiftSchedule:
    return ShiftSchedule(
        days=list(s.days),  # type: ignore[attr-defined]
        start=s.start,  # type: ignore[attr-defined]
        end=s.end,  # type: ignore[attr-defined]
        breaks=[BreakWindow(start=a, end=b) for a, b in s.breaks],  # type: ignore[attr-defined]
    )


class SimWorld:
    """The shared café world rendered by every ``sim://`` camera."""

    def __init__(
        self,
        start_time: float,
        *,
        scene: DemoScene = DEMO_SCENE,
        seed: int = 42,
        traffic: float = 1.0,
        anomaly_rate: float = 1.0,
        populate: bool = True,
    ) -> None:
        self.scene = scene
        self.rng = random.Random(seed)
        self.seed = seed
        self.traffic = max(0.0, traffic)
        self.anomaly_rate = max(0.0, anomaly_rate)
        self.t = float(start_time)
        self.tz = scene.timezone
        self.agents: dict[int, Agent] = {}
        self._next_id = 1
        self._next_group = 1
        self.queue: list[int] = []
        self.seats: dict[tuple[int, int], int] = {}  # (table, seat) -> agent id
        self.service_until = 0.0
        self.serving: int | None = None
        self.entered = 0  # ground-truth crossings of the entrance line (inwards)
        self.exited = 0
        self.forced: list[str] = []
        self.step_count = 0
        self.skeleton_cache: dict[object, object] = {}  # shared by the renderers (per step)
        self._opening = TimeWindow(start=scene.opening[0], end=scene.opening[1])
        self._shifts = {s.key: (s, _shift_schedule(s)) for s in scene.shifts}
        self._next_arrival = self.t
        self._next_passerby = self.t
        self._next_store_anomaly = self.t
        self._employee_anomaly_due: dict[int, float] = {}
        self._pending: list[tuple[float, float, int, bool]] = []  # (spawn time, lane, group, browse)
        self._schedule_next_arrival()
        self._schedule_next_passerby()
        self._schedule_store_anomaly()
        if populate:
            self._initial_population()

    # ------------------------------------------------------------------ time helpers

    def local(self, t: float | None = None) -> datetime:
        return to_local(to_datetime(self.t if t is None else t), self.tz)

    def is_open(self, t: float | None = None) -> bool:
        return self._opening.contains(self.local(t))

    def arrival_rate_per_hour(self, t: float | None = None) -> float:
        loc = self.local(t)
        if not self.is_open(t):
            return 0.0
        base = HOURLY_PROFILE.get(loc.hour, 12.0)
        nxt = HOURLY_PROFILE.get((loc.hour + 1) % 24, base)
        frac = loc.minute / 60.0
        return (base * (1 - frac) + nxt * frac) * self.traffic

    # ------------------------------------------------------------------ public API

    def advance_to(self, t: float) -> None:
        """Advance the world in fixed steps until ``self.t`` reaches ``t`` (never backwards)."""
        while self.t + STEP_SECONDS <= t + 1e-9:
            self._step(STEP_SECONDS)

    def inside_count(self) -> int:
        return sum(1 for a in self.agents.values() if 0.0 < a.x < STORE_W and 0.0 < a.y < STORE_H)

    def employees(self) -> list[Agent]:
        return [a for a in self.agents.values() if a.is_employee]

    def customers(self) -> list[Agent]:
        return [a for a in self.agents.values() if a.kind == "customer"]

    def force_anomaly(self, kind: str, *, duration: float | None = None, count: int | None = None) -> bool:
        """Trigger an anomaly now. Kinds: ``phone``, ``leave_zone``, ``customer_staff_area``,
        ``crowd_burst``. Returns ``False`` when no eligible agent exists."""
        ok = False
        if kind == "phone":
            ok = self._start_employee_anomaly("phone", duration or self.rng.uniform(60, 360), prefer="barista")
        elif kind == "leave_zone":
            ok = self._start_employee_anomaly("leave_zone", duration or self.rng.uniform(120, 540), prefer="barista")
        elif kind == "customer_staff_area":
            ok = self._customer_to_staff_area(duration or self.rng.uniform(15, 40))
        elif kind == "crowd_burst":
            self._crowd_burst(count or self.rng.randint(12, 25))
            ok = True
        else:
            raise ValueError(f"unknown anomaly {kind!r}")
        if ok:
            self.forced.append(kind)
        return ok

    # ------------------------------------------------------------------ population

    def _new_agent(self, kind: AgentKind, pos: Point, **kw: object) -> Agent:
        rng = self.rng
        employee = kind == "employee"
        a = Agent(
            aid=self._next_id,
            kind=kind,
            x=pos[0],
            y=pos[1],
            height=rng.uniform(1.58, 1.86),
            shirt=UNIFORM_BGR if employee else rng.choice(CUSTOMER_SHIRTS),
            pants=(30, 30, 32) if employee else rng.choice(PANTS),
            skin=rng.choice(SKIN),
            hair=rng.choice(HAIR),
            apron=employee,
            speed=rng.uniform(1.0, 1.4),
        )
        for k, v in kw.items():
            setattr(a, k, v)
        a.last_x, a.last_y = a.x, a.y
        self._next_id += 1
        self.agents[a.aid] = a
        return a

    def _initial_population(self) -> None:
        loc = self.local()
        for key, (shift, sched) in self._shifts.items():
            if sched.is_on_shift(loc):
                for i in range(shift.required_staff):
                    self._spawn_employee(key, shift.role, at_station=True, index=i)
        if not self.is_open():
            return
        rate = self.arrival_rate_per_hour()
        # A few seated customers and a short queue so the scene is not empty at t0.
        n_seated = min(10, int(rate / 6))
        for _ in range(n_seated):
            seat = self._free_seat()
            if seat is None:
                break
            a = self._new_agent("customer", _seat_positions(seat[0])[seat[1]], group=self._take_group())
            self._sit(a, seat, remaining=self.rng.uniform(120, 1500))
        for _ in range(min(4, int(rate / 12))):
            a = self._new_agent("customer", (QUEUE_X, QUEUE_HEAD_Y + QUEUE_SPACING * len(self.queue)), group=self._take_group())
            self._join_queue(a, walk=False)

    def _take_group(self) -> int:
        g = self._next_group
        self._next_group += 1
        return g

    def _spawn_employee(self, shift_key: str, role: str, *, at_station: bool, index: int = 0) -> Agent:
        if role == "cashier":
            station = CASHIER_STATION
        else:
            station = BAR_STATIONS[index % len(BAR_STATIONS)]
        pos = station if at_station else STAFF_ROOM
        a = self._new_agent("employee", pos, role=role, shift_key=shift_key, station=station)
        a.state = "working" if at_station else "arriving"
        if not at_station:
            self._walk(a, [STAFF_PASSAGE, STAFF_PASSAGE_IN, station])
        a.next_station_change = self.t + self.rng.uniform(15, 60)
        a.heading = math.pi / 2  # facing the customers
        self._employee_anomaly_due[a.aid] = self.t + self._exp_wait(0.7)
        return a

    # ------------------------------------------------------------------ stepping

    def _step(self, dt: float) -> None:
        self.t += dt
        self.step_count += 1
        self._manage_shifts()
        self._spawn_arrivals()
        self._spawn_pending()
        self._spawn_passersby()
        self._natural_store_anomalies()
        self._serve_queue()
        for a in list(self.agents.values()):
            self._behave(a)
            self._move(a, dt)
            self._count_crossing(a)
            if a.state == "gone":
                self._remove(a)

    def _count_crossing(self, a: Agent) -> None:
        if a.kind == "passerby":
            a.last_x, a.last_y = a.x, a.y
            return
        x0, y0, x1, y1 = a.last_x, a.last_y, a.x, a.y
        if (y0 - ENTRANCE_LINE_Y) * (y1 - ENTRANCE_LINE_Y) < 0:
            frac = (ENTRANCE_LINE_Y - y0) / (y1 - y0)
            xc = x0 + frac * (x1 - x0)
            if ENTRANCE_LINE_X[0] <= xc <= ENTRANCE_LINE_X[1]:
                if y1 < y0:
                    self.entered += 1
                else:
                    self.exited += 1
        a.last_x, a.last_y = a.x, a.y

    def _remove(self, a: Agent) -> None:
        self.agents.pop(a.aid, None)
        if a.aid in self.queue:
            self.queue.remove(a.aid)
        for k, v in list(self.seats.items()):
            if v == a.aid:
                del self.seats[k]
        self._employee_anomaly_due.pop(a.aid, None)
        if self.serving == a.aid:
            self.serving = None

    def _move(self, a: Agent, dt: float) -> None:
        if not a.path:
            a.moving = False
            if a.face_point is not None:
                a.heading = math.atan2(a.face_point[1] - a.y, a.face_point[0] - a.x)
            return
        tx, ty = a.path[0]
        dx, dy = tx - a.x, ty - a.y
        d = math.hypot(dx, dy)
        step = a.speed * dt
        if d <= step or d < 1e-6:
            a.x, a.y = tx, ty
            a.path.pop(0)
        else:
            a.x += dx / d * step
            a.y += dy / d * step
        if d > 1e-6:
            target = math.atan2(dy, dx)
            diff = (target - a.heading + math.pi) % (2 * math.pi) - math.pi
            a.heading += max(-0.9, min(0.9, diff))
        a.moving = True
        a.walk_phase = (a.walk_phase + 2 * math.pi * (a.speed / 1.4) * 1.8 * dt) % (2 * math.pi)

    @staticmethod
    def _door_in(lane: float) -> list[Point]:
        """Inbound waypoints through the door on a lateral lane (people do not walk single file)."""
        return [(DOOR_OUT[0] + lane, DOOR_OUT[1]), (DOOR[0] + 0.8 * lane, DOOR[1]), (ENTRY[0] + 0.6 * lane, ENTRY[1])]

    @staticmethod
    def _door_out(lane: float) -> list[Point]:
        return [(ENTRY[0] + 0.6 * lane, ENTRY[1]), (DOOR[0] + 0.8 * lane, DOOR[1]), (DOOR_OUT[0] + lane, DOOR_OUT[1])]

    def _group_lanes(self, size: int) -> list[float]:
        center = self.rng.uniform(-0.35, 0.35)
        offsets = {1: (0.0,), 2: (-0.3, 0.3), 3: (-0.45, 0.0, 0.45)}.get(size, (0.0,))
        return [max(-0.75, min(0.75, center + o)) for o in offsets]

    def _walk(self, a: Agent, waypoints: list[Point]) -> None:
        jitter = [(x + self.rng.uniform(-0.08, 0.08), y + self.rng.uniform(-0.08, 0.08)) for x, y in waypoints[:-1]]
        a.path = jitter + [waypoints[-1]]
        a.face_point = None

    # ------------------------------------------------------------------ shifts

    def _manage_shifts(self) -> None:
        if self.step_count % 5:  # once per second is plenty
            return
        loc = self.local()
        present: dict[str, list[Agent]] = {}
        for a in self.employees():
            if a.shift_key and a.state not in ("leaving", "gone"):
                present.setdefault(a.shift_key, []).append(a)
        for key, (shift, sched) in self._shifts.items():
            on = sched.is_on_shift(loc)
            staff = present.get(key, [])
            if on and len(staff) < shift.required_staff:
                used = {a.station for a in staff}
                for i in range(shift.required_staff):
                    if len(staff) >= shift.required_staff:
                        break
                    st = BAR_STATIONS[i % len(BAR_STATIONS)] if shift.role != "cashier" else CASHIER_STATION
                    if st in used and shift.role != "cashier":
                        continue
                    staff.append(self._spawn_employee(key, shift.role, at_station=False, index=i))
            elif not on:
                for a in staff:
                    self._employee_leave(a)

    def _employee_leave(self, a: Agent) -> None:
        a.state = "leaving"
        a.anomaly = None
        a.holding = None
        self._walk(a, self._route_from_station(a, STAFF_ROOM))

    def _route_from_station(self, a: Agent, dest: Point) -> list[Point]:
        pts: list[Point] = []
        if a.y < COUNTER_Y[0]:  # behind the counter
            pts += [STAFF_PASSAGE_IN, STAFF_PASSAGE]
        if dest[1] > 5.2:
            pts += [(0.95, 4.2), (0.95, 5.3)]
        pts.append(dest)
        return pts

    def _route_to_station(self, a: Agent, station: Point) -> list[Point]:
        pts: list[Point] = []
        if a.y > 5.2:
            pts += [(0.95, 5.3), (0.95, 4.2)]
        if a.y >= COUNTER_Y[0]:
            pts += [STAFF_PASSAGE, STAFF_PASSAGE_IN]
        pts.append(station)
        return pts

    def _shift_of(self, a: Agent) -> tuple[object, ShiftSchedule] | None:
        return self._shifts.get(a.shift_key or "")

    # ------------------------------------------------------------------ behaviour

    def _behave(self, a: Agent) -> None:
        if a.kind == "employee":
            self._behave_employee(a)
        elif a.kind == "customer":
            self._behave_customer(a)
        else:
            if not a.path:
                a.state = "gone"

    def _behave_employee(self, a: Agent) -> None:
        t = self.t
        if a.state == "leaving":
            if not a.path:
                a.state = "gone"
            return
        if a.state == "arriving":
            if not a.path:
                a.state = "working"
                a.heading = math.pi / 2
            return
        sh = self._shift_of(a)
        in_break = bool(sh and sh[1].in_break(self.local()))
        if a.state in ("working",) and in_break and a.anomaly is None:
            a.state = "to_break"
            a.holding = None
            self._walk(a, self._route_from_station(a, BREAK_SPOT))
            return
        if a.state == "to_break":
            if not a.path:
                a.state = "on_break"
                a.pose = "sit"
                a.face_point = (0.3, 6.3)
                a.holding = "phone" if self.rng.random() < 0.6 else "cup"
            return
        if a.state == "on_break":
            a.pose = "phone" if a.holding == "phone" else "sit"
            if not in_break:
                a.state = "returning"
                a.pose = "walk"
                a.holding = None
                self._walk(a, self._route_to_station(a, a.station or BAR_STATIONS[0]))
            return
        if a.state == "returning":
            if not a.path:
                a.state = "working"
                a.heading = math.pi / 2
            return
        # Anomalies
        if a.anomaly == "phone":
            a.pose = "phone"
            a.holding = "phone"
            if t >= a.anomaly_until:
                a.anomaly = None
                a.holding = None
                a.pose = "work"
            return
        if a.anomaly == "leave_zone":
            if a.state == "away_walk" and not a.path:
                a.state = "away"
                a.face_point = (a.x - 1.0, a.y + 0.3)
            if a.state == "away":
                a.pose = "phone" if a.holding == "phone" else "stand"
                if t >= a.anomaly_until:
                    a.anomaly = None
                    a.holding = None
                    a.state = "returning"
                    self._walk(a, self._route_to_station(a, a.station or BAR_STATIONS[0]))
            return
        # Normal work
        if a.state == "working":
            if a.path:
                a.pose = "walk"
                return
            a.pose = "work"
            a.face_point = (a.x, a.y + 2.0)
            if a.role == "barista" and t >= a.next_station_change:
                a.next_station_change = t + self.rng.uniform(15, 60)
                choices = [s for s in BAR_STATIONS if _dist(s, (a.x, a.y)) > 0.3]
                nxt = self.rng.choice(choices)
                if not any(o.station == nxt and o.aid != a.aid for o in self.employees()):
                    a.station = nxt
                    self._walk(a, [nxt])
            due = self._employee_anomaly_due.get(a.aid)
            if due is not None and t >= due and self.anomaly_rate > 0:
                self._employee_anomaly_due[a.aid] = t + self._exp_wait(0.7)
                if self.rng.random() < 0.7:
                    self._begin_anomaly(a, "phone", self.rng.uniform(60, 360))
                else:
                    self._begin_anomaly(a, "leave_zone", self.rng.uniform(120, 540))

    def _exp_wait(self, per_hour: float) -> float:
        rate = per_hour * self.anomaly_rate / 3600.0
        if rate <= 0:
            return 1e12
        return self.rng.expovariate(rate)

    def _begin_anomaly(self, a: Agent, kind: str, duration: float) -> None:
        a.anomaly = kind
        a.anomaly_until = self.t + duration
        if kind == "phone":
            a.path = []
            a.pose = "phone"
            a.holding = "phone"
        else:
            dest = (0.95 + self.rng.uniform(-0.25, 0.25), 3.5 + self.rng.uniform(-0.6, 0.6))
            if self.rng.random() < 0.25:
                dest = BREAK_SPOT
            a.state = "away_walk"
            a.holding = "phone" if self.rng.random() < 0.5 else None
            self._walk(a, self._route_from_station(a, dest))

    def _start_employee_anomaly(self, kind: str, duration: float, prefer: str) -> bool:
        busy = {a.aid for a in self.employees() if a.anomaly}
        cands = [
            a
            for a in self.employees()
            if a.state == "working" and a.aid not in busy and not a.path
        ]
        if not cands:
            cands = [a for a in self.employees() if a.state == "working" and a.aid not in busy]
        if not cands:
            return False
        cands.sort(key=lambda a: (a.role != prefer, a.aid))
        a = cands[0]
        if kind == "leave_zone":
            # Forced variant always uses the storage room, which the bar camera covers.
            a.anomaly = kind
            a.anomaly_until = self.t + duration
            a.state = "away_walk"
            a.holding = None
            self._walk(a, self._route_from_station(a, (0.95, 3.4)))
        else:
            self._begin_anomaly(a, kind, duration)
        return True

    # ------------------------------------------------------------------ customers

    def _schedule_next_arrival(self) -> None:
        # Thinning of a non-homogeneous Poisson process with a 60/h envelope.
        env = 60.0 * max(self.traffic, 1e-9) / 3600.0
        t = self._next_arrival
        for _ in range(10_000):
            t += self.rng.expovariate(env) if env > 0 else 1e9
            if self.rng.random() * 60.0 * max(self.traffic, 1e-9) <= self.arrival_rate_per_hour(t):
                break
        self._next_arrival = t

    def _spawn_arrivals(self) -> None:
        if self.traffic <= 0:
            return
        while self.t >= self._next_arrival:
            if self.is_open():
                size = self.rng.choices((1, 2, 3), weights=(70, 22, 8))[0]
                g = self._take_group()
                for lane in self._group_lanes(size):
                    a = self._spawn_entering(lane, g)
                    a.takeaway = self.rng.random() < 0.4
            self._schedule_next_arrival()

    def _spawn_entering(self, lane: float, group: int) -> Agent:
        pos = (DOOR_OUT[0] + lane + self.rng.uniform(-0.1, 0.1), DOOR_OUT[1] + 1.0 + self.rng.uniform(0.0, 0.4))
        a = self._new_agent("customer", pos, group=group)
        a.state = "entering"
        self._walk(a, [*self._door_in(lane), HUB])
        return a

    def _spawn_pending(self) -> None:
        """Crowd-burst members arrive staggered (small sub-groups a few seconds apart)."""
        while self._pending and self._pending[0][0] <= self.t:
            _when, lane, group, browse = self._pending.pop(0)
            a = self._spawn_entering(lane, group)
            a.browse = browse
            a.takeaway = True
            a.speed = self.rng.uniform(1.0, 1.3)

    def _schedule_next_passerby(self) -> None:
        rate = PASSERBY_PER_HOUR * max(self.traffic, 0.0) / 3600.0
        self._next_passerby = self.t + (self.rng.expovariate(rate) if rate > 0 else 1e12)

    def _spawn_passersby(self) -> None:
        while self.t >= self._next_passerby:
            if self.local().hour in range(6, 23):
                y = self.rng.uniform(10.6, 12.2)
                if self.rng.random() < 0.5:
                    a = self._new_agent("passerby", (-4.5, y))
                    a.path = [(8.5, y + self.rng.uniform(-0.3, 0.3))]
                else:
                    a = self._new_agent("passerby", (8.5, y))
                    a.path = [(-4.5, y + self.rng.uniform(-0.3, 0.3))]
                a.state = "passing"
            self._schedule_next_passerby()

    def _queue_pos(self, slot: int) -> Point:
        if slot < 9:
            return (QUEUE_X, QUEUE_HEAD_Y + QUEUE_SPACING * slot)
        return (8.25, 6.2 - QUEUE_SPACING * (slot - 9))

    def _join_queue(self, a: Agent, walk: bool = True) -> None:
        self.queue.append(a.aid)
        a.queue_slot = len(self.queue) - 1
        a.state = "queueing"
        target = self._queue_pos(a.queue_slot)
        if walk:
            self._walk(a, [target])
        else:
            a.x, a.y = target
        a.face_point = (QUEUE_X, 0.0)

    def _serve_queue(self) -> None:
        # Refresh slots as the queue advances.
        for i, aid in enumerate(self.queue):
            a = self.agents.get(aid)
            if a is None:
                continue
            if a.queue_slot != i:
                a.queue_slot = i
                a.path = [self._queue_pos(i)]
        cashier_ready = any(
            e.role == "cashier" and e.state == "working" and e.anomaly is None and not e.path for e in self.employees()
        )
        if self.serving is not None:
            if self.t >= self.service_until:
                a = self.agents.get(self.serving)
                self.serving = None
                if a is not None:
                    if a.aid in self.queue:
                        self.queue.remove(a.aid)
                    a.queue_slot = None
                    a.state = "to_pickup"
                    spot = (PICKUP[0] + self.rng.uniform(-1.0, 1.4), PICKUP[1] + self.rng.uniform(-0.05, 0.35))
                    self._walk(a, [(6.0, 2.75), spot])
                    a.state_until = self.t + self.rng.uniform(30, 120)
            return
        if not self.queue or not cashier_ready:
            return
        head = self.agents.get(self.queue[0])
        if head is None or head.path or _dist((head.x, head.y), self._queue_pos(0)) > 0.2:
            return
        self.serving = head.aid
        head.state = "ordering"
        self.service_until = self.t + self.rng.uniform(40, 90)

    def _free_seat(self, prefer_table: int | None = None) -> tuple[int, int] | None:
        tables = list(range(len(TABLE_CENTERS)))
        self.rng.shuffle(tables)
        if prefer_table is not None:
            tables.remove(prefer_table)
            tables.insert(0, prefer_table)
        for ti in tables:
            for si in range(4):
                if (ti, si) not in self.seats:
                    return (ti, si)
        return None

    def _route_to_seat(self, start: Point, seat: tuple[int, int]) -> list[Point]:
        ti, si = seat
        cx, cy = TABLE_CENTERS[ti]
        sx, sy = _seat_positions(ti)[si]
        pts: list[Point] = []
        if start[0] < SEATING_EDGE_X - 0.3:
            if start[1] < 5.0:
                pts.append((start[0], 4.6))
            pts += [HUB, (SEATING_EDGE_X, 6.75)]
        if si == 0:
            pts += [(SEATING_EDGE_X, cy), (sx, sy)]
        elif si == 2:
            pts += [(SEATING_EDGE_X, cy - 0.95), (cx, cy - 0.95), (sx, sy)]
        elif si == 3:
            pts += [(SEATING_EDGE_X, cy + 0.95), (sx, cy + 0.95), (sx, sy)]
        else:
            pts += [(SEATING_EDGE_X, cy + 0.95), (sx, cy + 0.95), (sx, sy)]
        return pts

    def _route_to_door(self, a: Agent, via: list[Point] | None = None) -> list[Point]:
        """Waypoints from the agent's position (or the end of ``via``) out through the door."""
        pts: list[Point] = list(via or [])
        if via:
            pass  # the caller already routed around obstacles
        elif a.table_idx is not None:
            cx, cy = TABLE_CENTERS[a.table_idx]
            if a.seat_idx == 0:
                pts += [(SEATING_EDGE_X, cy)]
            elif a.seat_idx == 2:
                pts += [(cx, cy - 0.95), (SEATING_EDGE_X, cy - 0.95)]
            else:
                pts += [(a.x, cy + 0.95), (SEATING_EDGE_X, cy + 0.95)]
            pts += [(SEATING_EDGE_X, 6.75)]
        elif a.y < 5.0:
            pts.append((a.x if a.x < 6.0 else 5.6, 4.6))
        side = self.rng.choice((-3.8, 8.2))
        a.despawn_x = side
        lane = self.rng.uniform(-0.6, 0.6)
        pts += [HUB, *self._door_out(lane), (side, DOOR_OUT[1] + self.rng.uniform(0.3, 1.2))]
        return pts

    def _sit(self, a: Agent, seat: tuple[int, int], remaining: float) -> None:
        self.seats[seat] = a.aid
        a.table_idx, a.seat_idx = seat
        sx, sy = _seat_positions(seat[0])[seat[1]]
        a.x, a.y = sx, sy
        a.path = []
        a.state = "seated"
        a.pose = "sit"
        a.face_point = TABLE_CENTERS[seat[0]]
        a.seat_until = self.t + remaining
        a.has_food = self.rng.random() < 0.45
        a.table_items = ("cup", "food") if a.has_food else ("cup",)
        a.holding = None
        a.seated_phone = self.rng.random() < 0.25
        a.next_bite = self.t + self.rng.uniform(5, 30)

    def _behave_customer(self, a: Agent) -> None:
        t = self.t
        st = a.state
        if st == "entering":
            a.pose = "walk"
            if not a.path:
                if a.browse:
                    a.state = "browsing"
                    a.leave_after = t + self.rng.uniform(180, 480)
                    self._walk(a, [(self.rng.uniform(2.4, 5.6), self.rng.uniform(3.2, 7.4))])
                else:
                    self._join_queue(a)
        elif st == "queueing" or st == "ordering":
            a.pose = "walk" if a.path else "stand"
        elif st == "to_pickup":
            a.pose = "walk" if a.path else "stand"
            if not a.path:
                a.face_point = (a.x, 1.0)
                if t >= a.state_until:
                    a.holding = "cup"
                    if a.takeaway:
                        a.state = "leaving"
                        self._walk(a, self._route_to_door(a))
                    else:
                        seat = self._free_seat(self._group_table(a))
                        if seat is None:
                            a.state = "leaving"
                            self._walk(a, self._route_to_door(a))
                        else:
                            self.seats[seat] = a.aid  # reserve
                            a.table_idx, a.seat_idx = seat
                            a.state = "to_table"
                            self._walk(a, self._route_to_seat((a.x, a.y), seat))
        elif st == "to_table":
            a.pose = "walk"
            if not a.path and a.table_idx is not None and a.seat_idx is not None:
                self._sit(a, (a.table_idx, a.seat_idx), self.rng.uniform(600, 2400))
        elif st == "seated":
            if t >= a.seat_until:
                seat = (a.table_idx, a.seat_idx)
                self.seats.pop(seat, None)  # type: ignore[arg-type]
                a.state = "leaving"
                a.pose = "walk"
                a.holding = "cup" if self.rng.random() < 0.3 else None
                a.table_items = ()
                self._walk(a, self._route_to_door(a))
                a.table_idx = None
                a.seat_idx = None
                return
            if t < a.gesture_until:
                return
            a.pose = "sit"
            a.holding = None
            if t >= a.next_bite:
                if a.has_food and self.rng.random() < 0.6:
                    a.pose = "eat"
                    a.holding = "food"
                else:
                    a.pose = "drink"
                    a.holding = "cup"
                a.gesture_until = t + self.rng.uniform(2.5, 4.0)
                a.next_bite = t + self.rng.uniform(15, 50)
            elif a.seated_phone and (int(t) // 240) % 2 == 0:
                a.pose = "phone"
                a.holding = "phone"
        elif st == "browsing":
            a.pose = "walk" if a.path else "stand"
            if not a.path:
                if t >= a.leave_after:
                    a.state = "leaving"
                    self._walk(a, self._route_to_door(a))
                elif self.rng.random() < 0.01:
                    self._walk(a, [(self.rng.uniform(2.4, 5.6), self.rng.uniform(3.2, 7.4))])
        elif st == "staff_area":
            a.pose = "walk" if a.path else "stand"
            if not a.path and t >= a.state_until:
                a.state = "leaving"
                self._walk(a, self._route_to_door(a, via=[(2.2, 3.7), (2.6, 5.2)]))
        elif st == "leaving":
            a.pose = "walk"
            if not a.path:
                a.state = "gone"

    def _group_table(self, a: Agent) -> int | None:
        for (ti, _si), aid in self.seats.items():
            other = self.agents.get(aid)
            if other is not None and other.group == a.group and other.aid != a.aid:
                return ti
        return None

    # ------------------------------------------------------------------ store anomalies

    def _schedule_store_anomaly(self) -> None:
        rate = 0.45 * self.anomaly_rate / 3600.0
        self._next_store_anomaly = self.t + (self.rng.expovariate(rate) if rate > 0 else 1e12)

    def _natural_store_anomalies(self) -> None:
        if self.t < self._next_store_anomaly:
            return
        if self.is_open():
            if self.rng.random() < 0.65:
                self._customer_to_staff_area(self.rng.uniform(15, 40))
            else:
                self._crowd_burst(self.rng.randint(10, 22))
        self._schedule_store_anomaly()

    def _customer_to_staff_area(self, duration: float) -> bool:
        a = self._new_agent("customer", (DOOR_OUT[0], DOOR_OUT[1] + 0.8), group=self._take_group())
        a.state = "staff_area"
        a.state_until = self.t + duration + 8.0
        self._walk(a, [*self._door_in(self.rng.uniform(-0.5, 0.5)), (2.4, 5.0), (2.2, 3.7), (1.0, 3.8)])
        return True

    def _crowd_burst(self, count: int) -> None:
        """A tour group / bus arrival: ``count`` people in sub-groups of 1-3, 1.5-3.5 s apart."""
        g = self._take_group()
        t = max(self.t, self._pending[-1][0] if self._pending else self.t)
        left = count
        while left > 0:
            size = min(left, self.rng.choices((1, 2, 3), weights=(40, 40, 20))[0])
            for lane in self._group_lanes(size):
                self._pending.append((t, lane, g, self.rng.random() < 0.55))
            left -= size
            t += self.rng.uniform(1.5, 3.5)


def demo_start_time(day: datetime | None = None, local_time: time = time(8, 0), tz: str = DEMO_SCENE.timezone) -> float:
    """Epoch seconds of ``local_time`` on ``day`` (default: today) in the store timezone."""
    from cctv_contracts.schedule import get_zone

    zone = get_zone(tz)
    base = (day or datetime.now(zone)).astimezone(zone)
    start = datetime.combine(base.date(), local_time, tzinfo=zone)
    return start.timestamp()


__all__ = ["STEP_SECONDS", "Agent", "SimWorld", "demo_start_time"]
