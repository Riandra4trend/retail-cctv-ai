from __future__ import annotations

import uuid
from datetime import time

import numpy as np
import pytest
from cctv_contracts.enums import ActivityState, Direction, OccupancyMode, PersonRole
from cctv_contracts.messages import HeatmapMessage, MetricName, MetricsMessage
from cctv_contracts.schedule import to_local

from edge_agent.analytics.assignment import AssignmentManager, ShiftIndex, coverage_pct
from edge_agent.analytics.density import BottleneckDetector, FloorSample, density, zone_area_m2
from edge_agent.analytics.heatmap import HeatmapAccumulator
from edge_agent.analytics.occupancy import OccupancyTracker, VisiblePerson, merge_visible
from edge_agent.analytics.queue import QueueEstimator
from edge_agent.analytics.rollup import RollupAggregator
from edge_agent.analytics.segments import SegmentBuilder
from edge_agent.analytics.tables import TableTracker
from edge_agent.clock import to_datetime
from tests.conftest import jkt, make_shift, make_zone, rect

FLOOR = uuid.uuid4()
DIMS = {FLOOR: (14.0, 9.0)}
C1, C2 = uuid.uuid4(), uuid.uuid4()
CUST, EMP = PersonRole.CUSTOMER, PersonRole.EMPLOYEE


def vp(cam, tid, xy=None, role=CUST, in_zone=False):
    return VisiblePerson(camera_id=cam, track_id=tid, role=role, floor_id=FLOOR if xy else None, floor=xy, in_zone=in_zone)


# ---------------------------------------------------------------------------------- visible


def test_merge_across_cameras_but_never_within_one_camera():
    people = [vp(C1, "a", (2.0, 2.0)), vp(C2, "b", (2.3, 2.1)), vp(C1, "c", (2.2, 2.0))]
    clusters = merge_visible(people, DIMS)
    assert len(clusters) == 2
    assert sorted(len(c.members) for c in clusters) == [1, 2]


def test_points_outside_the_floor_plan_are_not_occupants():
    clusters = merge_visible([vp(C1, "a", (2.0, 11.0)), vp(C1, "b", (5.0, 5.0))], DIMS)
    assert len(clusters) == 1


def test_uncalibrated_cameras_count_only_tracks_in_zones():
    clusters = merge_visible([vp(C1, "a", None, in_zone=True), vp(C1, "b", None, in_zone=False)], DIMS)
    assert len(clusters) == 1


def test_cluster_role_prefers_known_roles_and_employees_on_ties():
    clusters = merge_visible([vp(C1, "a", (2, 2), PersonRole.UNKNOWN), vp(C2, "b", (2.1, 2), EMP)], DIMS)
    assert clusters[0].role is EMP


# ---------------------------------------------------------------------------------- occupancy


def tracker(mode=OccupancyMode.HYBRID, capacity=40):
    return OccupancyTracker("Asia/Jakarta", time(4, 0), mode, capacity)


def test_line_balance_mode_and_negative_clamp():
    occ = tracker(OccupancyMode.LINE_BALANCE)
    t = jkt(9)
    for _ in range(3):
        occ.on_crossing(t, Direction.IN, CUST)
    occ.on_crossing(t, Direction.IN, EMP)
    assert occ.update(t, 0, True) == 4
    for _ in range(10):
        occ.on_crossing(t, Direction.OUT, CUST)
    assert occ.update(t + 1, 0, True) == 1  # employee still inside; customers clamped at 0
    assert occ.entries == 3 and occ.exits == 10 and occ.employee_entries == 1
    occ.on_crossing(t + 2, Direction.IN, CUST)
    assert occ.update(t + 2, 0, True) == 2  # counting resumes from the clamp, not from -7


def test_visible_mode_uses_short_median():
    occ = tracker(OccupancyMode.VISIBLE)
    t = jkt(9)
    for i, v in enumerate([5, 5, 9, 5, 5]):  # one-second spike
        out = occ.update(t + i, v, True)
    assert out == 5


def test_hybrid_upward_correction_needs_sustained_excess():
    occ = tracker()
    t = jkt(9)
    for _ in range(5):
        occ.on_crossing(t, Direction.IN, CUST)
    for i in range(30):  # steady state: 5 visible
        occ.update(t + i, 5, True)
    for i in range(30, 33):  # 3 s double-count spike
        assert occ.update(t + i, 9, True) == 5
    for i in range(33, 60):
        occ.update(t + i, 5, True)
    assert occ.occupancy == 5 and occ.balance_nonemp == 5
    for i in range(60, 90):  # three people entered unseen by the line, visible for 30 s
        occ.update(t + i, 8, True)
    assert occ.occupancy == 8 and occ.balance_nonemp == 8


def test_hybrid_adds_visible_employees_who_used_a_staff_door():
    occ = tracker()
    t = jkt(9)
    for _ in range(10):
        occ.on_crossing(t, Direction.IN, CUST)
    for i in range(25):
        occ.update(t + i, 9, True, visible_employees=3)  # 6 customers seen + 3 staff
    assert occ.occupancy == 13
    assert occ.occupancy_pct == pytest.approx(100 * 13 / 40)


def test_daily_reset_at_local_reset_time():
    occ = tracker(OccupancyMode.LINE_BALANCE)
    occ.on_crossing(jkt(21), Direction.IN, CUST)
    occ.update(jkt(21), 1, True)
    assert occ.entries == 1 and occ.peak == 1
    occ.update(jkt(3, 59, day=6), 0, False)
    assert occ.entries == 1  # still the same business day (reset at 04:00 local)
    occ.update(jkt(4, 0, 1, day=6), 0, False)
    assert occ.entries == 0 and occ.balance == 0 and occ.peak == 0


def test_straggler_reset_when_closed_and_nobody_visible_for_30_min():
    occ = tracker()
    t = jkt(22, 30)
    for _ in range(3):
        occ.on_crossing(t, Direction.IN, CUST)
    occ.update(t, 0, False)
    occ.update(t + 29 * 60, 0, False)
    assert occ.occupancy == 3
    occ.update(t + 31 * 60, 0, False)
    assert occ.occupancy == 0


def test_peak_with_timestamp():
    occ = tracker(OccupancyMode.LINE_BALANCE)
    t = jkt(12)
    for i in range(4):
        occ.on_crossing(t + i, Direction.IN, CUST)
        occ.update(t + i, 0, True)
    occ.on_crossing(t + 10, Direction.OUT, CUST)
    occ.update(t + 10, 0, True)
    assert occ.peak == 4 and occ.peak_at == t + 3


# ---------------------------------------------------------------------------------- queue


def test_queue_littles_law():
    q = QueueEstimator(tau=300.0)
    t = 1000.0
    q.update(t, 0)
    for k in range(60):  # one customer leaves the queue every 30 s for 30 min
        q.on_exit(t + 30 * k, 90.0)
    _length, wait, thr = q.update(t + 1800, 4)
    assert thr == pytest.approx(2.0, rel=0.15)  # customers per minute
    assert wait == pytest.approx(4 / thr * 60.0)


def test_queue_median_fallback_and_unknown_and_empty():
    q = QueueEstimator(tau=60.0)
    assert q.update(0.0, 0)[1] == 0.0  # empty queue waits 0 s
    assert q.update(1.0, 3)[1] is None  # no history at all: unknown
    for w in (60.0, 120.0, 90.0):
        q.on_exit(2.0, w)
    _len, wait, _thr = q.update(10_000.0, 3)  # throughput decayed to ~0 -> median of recent waits
    assert wait == 90.0


def test_queue_wait_is_clamped_to_one_hour():
    q = QueueEstimator(tau=60.0)
    q.update(0.0, 0)
    q.on_exit(0.0, 10.0)
    _l, wait, _t = q.update(100.0, 500)
    assert wait == 3600.0


# ---------------------------------------------------------------------------------- density & bottleneck


def test_zone_area_from_config_or_homography():
    z = make_zone(C1, "queue", rect(0.2, 0.2, 0.6, 0.6))
    assert zone_area_m2(z, None) is None
    h = np.diag([10.0, 5.0, 1.0])  # normalized image -> 10 m x 5 m
    assert zone_area_m2(z, h) == pytest.approx(0.4 * 10 * 0.4 * 5)
    z2 = z.model_copy(update={"area_m2": 7.5})
    assert zone_area_m2(z2, None) == 7.5
    assert density(6, 3.0) == 2.0 and density(3, None) is None


def test_bottleneck_after_persisting_congestion_only():
    b = BottleneckDetector(cell_m=1.0, window=10.0)
    crowd = [FloorSample(FLOOR, 3.2 + 0.1 * i, 4.5, 0.05) for i in range(3)]
    t = 0.0
    while t < 70:
        cells = b.update(t, crowd, density_threshold=1.5, speed_threshold=0.2, persist_seconds=60.0)
        t += 1.0
    assert cells and b.in_polygon(FLOOR, [(3, 4), (4, 4), (4, 5), (3, 5)])
    assert not b.in_polygon(FLOOR, [(10, 1), (11, 1), (11, 2), (10, 2)])
    fast = [FloorSample(FLOOR, 3.2 + 0.1 * i, 4.5, 1.2) for i in range(3)]
    b2 = BottleneckDetector()
    for k in range(80):
        cells2 = b2.update(float(k), fast, density_threshold=1.5, speed_threshold=0.2, persist_seconds=60.0)
    assert cells2 == set()


# ---------------------------------------------------------------------------------- tables


def test_table_session_lifecycle():
    z = uuid.uuid4()
    tt = TableTracker(z, 1, C1)
    t = 0.0
    assert tt.update(t, 1, 30.0, 60.0) is None
    assert tt.update(t + 20, 1, 30.0, 60.0) is None and not tt.occupied
    tt.update(t + 31, 2, 30.0, 60.0)
    assert tt.occupied
    tt.update(t + 100, 3, 30.0, 60.0)
    assert tt.update(t + 200, 0, 30.0, 60.0) is None  # vacancy timer starts
    rec = tt.update(t + 261, 0, 30.0, 60.0)
    assert rec is not None and rec.occupied_at == 0.0 and rec.vacated_at == 200.0 and rec.max_people == 3


def test_brief_presence_never_occupies_a_table():
    tt = TableTracker(uuid.uuid4(), 1, C1)
    for k in range(10):
        tt.update(float(k), 1, 30.0, 60.0)
    tt.update(10.0, 0, 30.0, 60.0)
    assert not tt.occupied and tt.close(20.0) is None


# ---------------------------------------------------------------------------------- heatmap & rollups


def test_heatmap_floor_and_image_grids_flush_on_bucket_boundary():
    hm = HeatmapAccumulator(bucket_seconds=900, cell_m=0.5, image_grid=(64, 36))
    t0 = 900.0 * 2000
    for k in range(10):
        hm.add_floor(t0 + k, FLOOR, (14.0, 9.0), 2.2, 3.3, CUST, 1.0, 0.8)
        hm.add_image(t0 + k, C1, 0.5, 0.5, EMP, 5.0)  # dt capped at 1 s
    assert hm.flush_if_due(t0 + 899) == []
    grids = hm.flush_if_due(t0 + 900)
    floor = next(g for g in grids if g.space == "floor")
    img = next(g for g in grids if g.space == "image")
    assert (floor.grid_w, floor.grid_h) == (28, 18)
    assert len(floor.cells) == 1 and floor.cells[0].value == pytest.approx(10.0)
    assert floor.cells[0].speed_sum == pytest.approx(8.0)
    assert img.cells[0].value == pytest.approx(10.0) and img.camera_id == C1
    HeatmapMessage(store_id=uuid.uuid4(), device_id="d", grids=grids)  # validates


def test_rollup_gauges_counters_and_zero_fill():
    r = RollupAggregator(60)
    zid = uuid.uuid4()
    r.register_counter(MetricName.ENTRIES)
    t0 = 60.0 * 30000
    for k in range(60):
        r.sample(t0 + k, MetricName.OCCUPANCY, k % 10, C1, zid, 1)
        r.sample(t0 + k, MetricName.DENSITY, None, C1, zid, 1)  # unknown values are skipped
    r.count(t0 + 5, MetricName.ENTRIES)
    r.count(t0 + 6, MetricName.ENTRIES)
    out = r.flush(t0 + 60 + 15)
    assert len(out) == 1
    size, pts = out[0]
    occ = next(p for p in pts if p.metric is MetricName.OCCUPANCY)
    assert size == 60 and occ.samples == 60 and occ.min == 0 and occ.max == 9 and occ.avg == pytest.approx(4.5)
    assert not any(p.metric is MetricName.DENSITY for p in pts)
    assert next(p for p in pts if p.metric is MetricName.ENTRIES).sum == 2
    out2 = r.flush(t0 + 120 + 15)  # nothing happened: entries still reported as an explicit zero
    assert [p.sum for _s, ps in out2 for p in ps if p.metric is MetricName.ENTRIES] == [0]
    MetricsMessage(store_id=uuid.uuid4(), device_id="d", points=pts)


def test_late_counter_goes_into_the_current_bucket():
    r = RollupAggregator(60)
    t0 = 60.0 * 40000
    r.sample(t0, MetricName.OCCUPANCY, 1)
    r.flush(t0 + 80)
    r.count(t0 + 10, MetricName.EXITS, now=t0 + 90)  # bucket t0 was already flushed
    out = r.flush(t0 + 200)
    assert sum(p.sum for _s, ps in out for p in ps if p.metric is MetricName.EXITS) == 1


# ---------------------------------------------------------------------------------- segments


def test_segments_split_on_state_change_and_five_minute_boundary():
    sb = SegmentBuilder()
    cam = uuid.uuid4()
    t0 = 300.0 * 10_000 + 290  # 10 s before a 5-minute boundary
    recs = []
    for k in range(20):
        st = ActivityState.STANDING if k < 15 else ActivityState.WALKING
        recs += sb.update(t0 + k, "c:1", cam, EMP, None, st, 0.8, None, None, None, None)
    recs += sb.close_all(t0 + 30)
    assert [r.state for r in recs] == [ActivityState.STANDING, ActivityState.STANDING, ActivityState.WALKING]
    assert recs[0].ended_at == 300.0 * 10_001 == recs[1].started_at
    assert recs[1].ended_at == t0 + 15


# ---------------------------------------------------------------------------------- assignment & coverage


def test_shift_index_breaks_and_required_staff():
    z = uuid.uuid4()
    s1 = make_shift([z], "07:00", "15:00", breaks=[{"start": "11:00", "end": "11:30"}], required_staff=2)
    idx = ShiftIndex([s1])
    loc = lambda t: to_local(to_datetime(t), "Asia/Jakarta")
    assert idx.zone_working(z, loc(jkt(9)))
    assert idx.zone_in_break(z, loc(jkt(11, 10))) and not idx.zone_working(z, loc(jkt(11, 10)))
    assert idx.required_staff(z, loc(jkt(11, 10))) == 2  # breaks still count as on duty
    assert idx.active_zone_ids(loc(jkt(16))) == set()


def test_assign_reassign_and_unassign():
    bar, counter = uuid.uuid4(), uuid.uuid4()
    am = AssignmentManager()
    kw = {"assign_seconds": 60.0, "reassign_seconds": 600.0}
    for k in range(59):
        am.update(float(k), 1.0, {"e": {bar}}, {bar, counter}, **kw)
    assert am.assigned_zone("e") is None
    am.update(59.0, 1.0, {"e": {bar}}, {bar, counter}, **kw)
    assert am.assigned_zone("e") == bar
    assert am.outside("e", {counter}, in_break=False) is True
    assert am.outside("e", {bar}, in_break=False) is False
    assert am.outside("e", set(), in_break=True) is None  # on a break: never "outside"
    for k in range(60, 660):
        am.update(float(k), 1.0, {"e": {counter}}, {bar, counter}, **kw)
    assert am.assigned_zone("e") == counter
    am.update(700.0, 1.0, {"e": {counter}}, {bar}, **kw)  # the counter shift ended
    assert am.assigned_zone("e") is None and am.outside("e", set(), in_break=False) is None


def test_replacement_track_born_before_old_track_ends_inherits_assignment():
    # Regression: the tracker keeps a lost track alive for a few seconds while the detector
    # already started a replacement; the replacement is registered (unassigned) before the old
    # track is parked and must still inherit the assignment, otherwise outside-zone timers reset.
    bar = uuid.uuid4()
    am = AssignmentManager()
    kw = {"assign_seconds": 60.0, "reassign_seconds": 600.0}
    for k in range(61):
        am.update(float(k), 1.0, {"old": {bar}}, {bar}, **kw)
    assert am.assigned_zone("old") == bar
    am.update(62.0, 1.0, {"old": set(), "new": {bar}}, {bar}, **kw)
    assert "new" in am and am.assigned_zone("new") is None
    am.park("old", "cam", (0.30, 0.50), None, 63.0)
    assert am.inherit("new", "cam", (0.31, 0.52), None, 64.0, born=62.0)
    assert am.assigned_zone("new") == bar
    assert am.outside("new", set(), in_break=False) is True
    assert not am.inherit("new", "cam", (0.31, 0.52), None, 65.0, born=62.0)  # already assigned


def test_long_present_unassigned_employee_does_not_steal_a_parked_assignment():
    bar = uuid.uuid4()
    am = AssignmentManager()
    kw = {"assign_seconds": 60.0, "reassign_seconds": 600.0}
    for k in range(61):
        am.update(float(k), 1.0, {"old": {bar}, "other": set()}, {bar}, **kw)
    am.park("old", "cam", (0.30, 0.50), None, 61.0)
    assert not am.inherit("other", "cam", (0.30, 0.50), None, 62.0, born=0.0)
    assert am.assigned_zone("other") is None
    assert not am.inherit("late", "other-cam", (0.30, 0.50), None, 62.0, born=61.5)  # other camera
    assert am.inherit("late", "cam", (0.30, 0.51), None, 62.0, born=61.5)


def test_identity_is_stable_unique_and_moves_with_inheritance():
    bar = uuid.uuid4()
    am = AssignmentManager()
    kw = {"assign_seconds": 60.0, "reassign_seconds": 600.0}
    for k in range(61):
        am.update(float(k), 1.0, {"a": {bar}, "b": {bar}}, {bar}, **kw)
    ida, idb = am.identity("a"), am.identity("b")
    assert ida and idb and ida != idb
    am.update(61.0, 1.0, {"a": {bar}}, {bar}, **kw)
    assert am.identity("a") == ida  # stable across ticks
    am.park("a", "cam", (0.3, 0.5), None, 62.0)
    assert am.identity("a") is None
    assert am.inherit("a2", "cam", (0.3, 0.5), None, 63.0, born=62.5)
    assert am.identity("a2") == ida  # the fragment continues the same employee
    am.rekey("b", "person-7")
    assert am.identity("person-7") == idb


def test_no_assignment_without_an_active_shift():
    bar = uuid.uuid4()
    am = AssignmentManager()
    for k in range(200):
        am.update(float(k), 1.0, {"e": {bar}}, set(), assign_seconds=60.0, reassign_seconds=600.0)
    assert am.assigned_zone("e") is None


def test_coverage_pct():
    assert coverage_pct(1, 2) == 50.0
    assert coverage_pct(3, 2) == 100.0
    assert coverage_pct(0, 0) is None
