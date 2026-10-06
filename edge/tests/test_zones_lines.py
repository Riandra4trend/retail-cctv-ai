from __future__ import annotations

import uuid

from cctv_contracts.enums import Direction, PersonRole

from edge_agent.analytics.lines import CrossingDeduplicator, CrossingEvent, LineCounter
from edge_agent.analytics.zones import ZoneEngine
from tests.conftest import make_zone, rect

CAM = uuid.uuid4()
CUST = (PersonRole.CUSTOMER, None)


def engine(zone, merge_gap: float = 3.0, min_visit: float = 2.0) -> ZoneEngine:
    return ZoneEngine(CAM, [zone], merge_gap=merge_gap, min_visit=min_visit)


def feed(eng: ZoneEngine, points: list[tuple[float, float]], t0: float = 0.0, dt: float = 0.2, tid: str = "c:1") -> float:
    t = t0
    for p in points:
        eng.update(t, {tid: p}, {tid: CUST})
        t += dt
    return t


# ------------------------------------------------------------------------------------- zones


def test_enter_needs_two_consecutive_inside_observations():
    z = make_zone(CAM, "queue", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z)
    eng.update(0.0, {"c:1": (0.4, 0.4)}, {"c:1": CUST})
    assert eng.members(z.id) == set()
    eng.update(0.2, {"c:1": (0.9, 0.9)}, {"c:1": CUST})  # streak broken
    eng.update(0.4, {"c:1": (0.4, 0.4)}, {"c:1": CUST})
    assert eng.members(z.id) == set()
    eng.update(0.6, {"c:1": (0.4, 0.4)}, {"c:1": CUST})
    assert eng.members(z.id) == {"c:1"}
    assert eng.memberships("c:1") == {z.id}


def test_exit_after_one_second_outside_and_boundary_epsilon():
    z = make_zone(CAM, "queue", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z)
    t = feed(eng, [(0.4, 0.4)] * 3)
    # Just outside the edge (within the boundary epsilon) still counts as inside.
    t = feed(eng, [(0.605, 0.4)] * 10, t0=t)
    assert eng.members(z.id) == {"c:1"}
    # Clearly outside: still a member until 1 s has passed.
    eng.update(t, {"c:1": (0.9, 0.9)}, {"c:1": CUST})
    eng.update(t + 0.8, {"c:1": (0.9, 0.9)}, {"c:1": CUST})
    assert eng.members(z.id) == {"c:1"}
    eng.update(t + 1.0, {"c:1": (0.9, 0.9)}, {"c:1": CUST})
    assert eng.members(z.id) == set()


def test_visit_reports_first_and_last_inside_observation():
    z = make_zone(CAM, "seating", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z)
    t = feed(eng, [(0.4, 0.4)] * 26)  # 0.0 .. 5.0
    t = feed(eng, [(0.9, 0.9)] * 10, t0=t)  # leaves
    visits = eng.drain(t + 5.0)
    assert len(visits) == 1
    v = visits[0]
    assert v.entered_at == 0.0 and abs(v.exited_at - 5.0) < 1e-6
    assert v.role is PersonRole.CUSTOMER and v.zone_version == 1


def test_reentry_within_merge_gap_is_one_visit():
    z = make_zone(CAM, "seating", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z, merge_gap=3.0)
    t = feed(eng, [(0.4, 0.4)] * 15)
    t = feed(eng, [(0.9, 0.9)] * 8, t0=t)  # 1.6 s outside: exited
    t = feed(eng, [(0.4, 0.4)] * 15, t0=t)
    t = feed(eng, [(0.9, 0.9)] * 8, t0=t)
    visits = eng.drain(t + 10)
    assert len(visits) == 1


def test_reentry_after_merge_gap_is_two_visits():
    z = make_zone(CAM, "seating", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z, merge_gap=3.0)
    t = feed(eng, [(0.4, 0.4)] * 15)
    t = feed(eng, [(0.9, 0.9)] * 30, t0=t)  # 6 s outside
    t = feed(eng, [(0.4, 0.4)] * 15, t0=t)
    t = feed(eng, [(0.9, 0.9)] * 10, t0=t)
    visits = [*eng.drain(t), *eng.drain(t + 10)]
    assert len(visits) == 2


def test_short_visit_is_dropped():
    z = make_zone(CAM, "queue", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z, min_visit=2.0)
    t = feed(eng, [(0.4, 0.4)] * 5)  # 0.8 s inside
    t = feed(eng, [(0.9, 0.9)] * 10, t0=t)
    assert eng.drain(t + 10) == []


def test_track_lost_closes_visit_at_last_inside_observation():
    z = make_zone(CAM, "queue", rect(0.2, 0.2, 0.6, 0.6))
    eng = engine(z)
    feed(eng, [(0.4, 0.4)] * 21)  # last inside at 4.0
    eng.track_lost("c:1", 7.0)
    visits = eng.drain(7.0)
    assert len(visits) == 1 and abs(visits[0].exited_at - 4.0) < 1e-6
    assert eng.members(z.id) == set()


def test_zone_version_change_closes_visits_unchanged_zone_keeps_state():
    z1 = make_zone(CAM, "queue", rect(0.2, 0.2, 0.6, 0.6))
    z2 = make_zone(CAM, "seating", rect(0.0, 0.0, 1.0, 1.0))
    eng = ZoneEngine(CAM, [z1, z2])
    t = feed(eng, [(0.4, 0.4)] * 20)
    changed = z1.model_copy(update={"version": 2, "points": rect(0.1, 0.1, 0.7, 0.7)})
    closed = eng.set_zones([changed, z2], t)
    assert [v.zone_id for v in closed] == [z1.id] and closed[0].zone_version == 1
    assert eng.members(z2.id) == {"c:1"}  # unchanged zone kept its membership
    assert eng.members(z1.id) == set()


def test_zones_of_other_cameras_are_ignored():
    other = make_zone(uuid.uuid4(), "queue", rect(0.0, 0.0, 1.0, 1.0))
    eng = ZoneEngine(CAM, [other])
    feed(eng, [(0.5, 0.5)] * 5)
    assert eng.zones == [] and eng.all_memberships() == {}


# ------------------------------------------------------------------------------------- lines


def line_zone(camera=CAM, in_side="right", group=None):
    # A -> B left to right on screen; "right" of A->B (y down) is below the line.
    return make_zone(camera, "entrance_line", [(0.2, 0.5), (0.8, 0.5)], in_side=in_side, counting_group=group)


def walk(lc: LineCounter, ys, x: float = 0.5, t0: float = 0.0, dt: float = 0.2, tid: str = "c:1", first=None) -> float:
    t = t0
    for i, y in enumerate(ys):
        lc.update(t, tid, (x, y), first if i == 0 else None)
        t += dt
    return t


def known(_tid):
    return CUST


def unknown(_tid):
    return (PersonRole.UNKNOWN, None)


def test_inward_and_outward_crossings():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.3, 0.35, 0.4, 0.45, 0.55, 0.6, 0.65], tid="a")
    t = walk(lc, [0.7, 0.62, 0.55, 0.45, 0.4, 0.35], t0=t, tid="b")
    ev = lc.collect(t + 2.0, known)
    dirs = {e.track_id: e.direction for e in ev}
    assert dirs == {"a": Direction.IN, "b": Direction.OUT}
    a = next(e for e in ev if e.track_id == "a")
    assert 0.6 <= a.ts <= 1.0  # first observation on the new side


def test_left_in_side_inverts_direction():
    lc = LineCounter(line_zone(in_side="left"))
    t = walk(lc, [0.3, 0.4, 0.6, 0.7])
    assert [e.direction for e in lc.collect(t + 2, known)] == [Direction.OUT]


def test_jitter_on_the_line_is_not_counted():
    lc = LineCounter(line_zone())
    ys = [0.48, 0.52] * 20 + [0.5] * 5
    t = walk(lc, ys)
    assert lc.collect(t + 20, known) == []


def test_oscillation_across_the_line_cancels():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.4, 0.45, 0.55, 0.58, 0.45, 0.42, 0.4])  # in and straight back out within 1.5 s
    assert lc.collect(t + 20, known) == []


def test_track_first_seen_beyond_the_line_counts_nothing():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.6, 0.65, 0.7, 0.8])
    assert lc.collect(t + 20, known) == []


def test_tentative_first_detection_gives_the_starting_side():
    lc = LineCounter(line_zone())
    # The track is confirmed only after it crossed; its first (tentative) foot point was outside.
    t = walk(lc, [0.56, 0.62, 0.68], first=(0.5, 0.44))
    assert [e.direction for e in lc.collect(t + 2, known)] == [Direction.IN]


def test_track_ending_right_after_crossing_is_confirmed():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.4, 0.45, 0.55])  # only one observation beyond the line
    assert lc.collect(t, known) == []
    lc.track_ended("c:1", t)
    assert [e.direction for e in lc.collect(t, known)] == [Direction.IN]


def test_walking_around_the_end_of_the_line_is_not_counted():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.3, 0.4, 0.6, 0.7], x=0.95)  # beyond B (+5 % extension)
    assert lc.collect(t + 20, known) == []


def test_role_deferral_up_to_ten_seconds():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.4, 0.45, 0.55, 0.6, 0.65])
    assert lc.collect(t + 3.0, unknown) == []  # waiting for the role
    ev = lc.collect(t + 11.0, unknown)
    assert len(ev) == 1 and ev[0].role is PersonRole.UNKNOWN


def test_role_known_emits_after_guard():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.4, 0.45, 0.55, 0.6])
    assert lc.collect(t, known) == []  # within the re-cross guard
    ev = lc.collect(t + 1.6, known)
    assert len(ev) == 1 and ev[0].role is PersonRole.CUSTOMER


def test_floor_point_projected_with_homography():
    import numpy as np

    lc = LineCounter(line_zone(), homography=np.diag([10.0, 10.0, 1.0]))
    t = walk(lc, [0.4, 0.45, 0.55, 0.6])
    ev = lc.collect(t + 2, known)[0]
    assert ev.floor_point is not None and abs(ev.floor_point[1] - 5.0) < 1e-6


def _ev(cam, ts, floor=None, pid=None, direction=Direction.IN):
    return CrossingEvent(uuid.uuid4(), 1, cam, "door", direction, ts, f"{str(cam)[:4]}:1", pid, PersonRole.CUSTOMER, floor)


def test_dedup_by_floor_distance_within_window():
    a, b = uuid.uuid4(), uuid.uuid4()
    d = CrossingDeduplicator()
    kw = {"window_seconds": 2.0, "distance_m": 1.0, "overlaps": {}}
    e1 = d.process(_ev(a, 100.0, (1.0, 8.2)), **kw)
    e2 = d.process(_ev(b, 101.0, (1.4, 8.3)), **kw)
    assert e1.duplicate_of is None and e2.duplicate_of == e1.ref


def test_dedup_not_outside_window_or_distance():
    a, b = uuid.uuid4(), uuid.uuid4()
    d = CrossingDeduplicator()
    kw = {"window_seconds": 2.0, "distance_m": 1.0, "overlaps": {}}
    d.process(_ev(a, 100.0, (1.0, 8.2)), **kw)
    assert d.process(_ev(b, 103.0, (1.0, 8.2)), **kw).duplicate_of is None  # 3 s later
    assert d.process(_ev(b, 100.5, (3.0, 8.2)), **kw).duplicate_of is None  # 2 m apart
    assert d.process(_ev(b, 100.5, (1.0, 8.2), direction=Direction.OUT), **kw).duplicate_of is None


def test_dedup_by_person_id_and_by_overlap_hint():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    d = CrossingDeduplicator()
    d.process(_ev(a, 100.0, pid="P-1"), window_seconds=2.0, distance_m=1.0, overlaps={})
    assert d.process(_ev(b, 100.5, pid="P-1"), window_seconds=2.0, distance_m=1.0, overlaps={}).duplicate_of
    assert d.process(_ev(c, 100.5, pid="P-2"), window_seconds=2.0, distance_m=1.0, overlaps={}).duplicate_of is None
    d2 = CrossingDeduplicator()
    d2.process(_ev(a, 200.0), window_seconds=2.0, distance_m=1.0, overlaps={a: {b}})
    assert d2.process(_ev(b, 201.0), window_seconds=2.0, distance_m=1.0, overlaps={a: {b}}).duplicate_of
    d3 = CrossingDeduplicator()
    d3.process(_ev(a, 200.0), window_seconds=2.0, distance_m=1.0, overlaps={})
    assert d3.process(_ev(b, 201.0), window_seconds=2.0, distance_m=1.0, overlaps={}).duplicate_of is None


def test_dedup_never_within_the_same_camera():
    a = uuid.uuid4()
    d = CrossingDeduplicator()
    kw = {"window_seconds": 2.0, "distance_m": 1.0, "overlaps": {}}
    d.process(_ev(a, 100.0, (1.0, 8.2)), **kw)
    assert d.process(_ev(a, 100.2, (1.1, 8.2)), **kw).duplicate_of is None


def test_fragmented_track_is_stitched_and_counted_once():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.30, 0.35, 0.40, 0.45], tid="a")  # track "a" is lost just before the line
    t = walk(lc, [0.56, 0.62, 0.68], t0=t + 0.6, tid="b")  # new track starts beyond it
    lc.track_ended("a", t + 3)
    ev = lc.collect(t + 5, known)
    assert [(e.track_id, e.direction) for e in ev] == [("b", Direction.IN)]


def test_someone_else_appearing_across_the_line_is_not_stitched():
    lc = LineCounter(line_zone())
    t = walk(lc, [0.70, 0.66, 0.62, 0.58], tid="a")  # walking towards the line from inside ...
    walk(lc, [0.62, 0.70, 0.80], t0=t + 0.2, tid="a")  # ... turns around and is lost inside
    t2 = walk(lc, [0.47, 0.40, 0.35], t0=t + 1.4, tid="b")  # a new person appears just outside
    assert lc.collect(t2 + 20, known) == []
