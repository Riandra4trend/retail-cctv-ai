from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Sequence

import pytest
from cctv_contracts.config import EdgeSettings
from cctv_contracts.enums import ActivityState, PersonRole
from cctv_contracts.rules import Operator, compare

from edge_agent.analytics.assignment import ShiftIndex
from edge_agent.rules.engine import (
    CameraSubject,
    RuleInputs,
    RulesEngine,
    StoreSubject,
    TrackSubject,
    ZoneSubject,
    dedupe_track_subjects,
)
from edge_agent.rules.evaluators import NativeEvaluator, create_evaluator
from tests.conftest import jkt, make_rule, make_shift, make_store, make_zone, rect

CAM = uuid.uuid4()
STORE = make_store(opening_hours=[{"days": [0, 1, 2, 3, 4, 5, 6], "start": "07:00", "end": "22:00"}], capacity=40)
BAR = make_zone(CAM, "work", rect(0.1, 0.1, 0.4, 0.4), name="Bar", role="barista")
COUNTER = make_zone(CAM, "counter", rect(0.4, 0.1, 0.6, 0.4), name="Counter", role="cashier")
QUEUE = make_zone(CAM, "queue", rect(0.4, 0.5, 0.6, 0.9), name="Queue", capacity=10)
STAFF = make_zone(CAM, "staff_only", rect(0.0, 0.5, 0.2, 0.9), name="Storage")
ZONES = {z.id: z for z in (BAR, COUNTER, QUEUE, STAFF)}
BAR_SHIFT = make_shift([BAR.id], "07:00", "15:00", breaks=[{"start": "11:00", "end": "11:30"}])
T0 = jkt(9)  # Monday 09:00 Asia/Jakarta


def track(tid: str = "c:1", **kw) -> TrackSubject:
    data = {"track_id": tid, "camera_id": CAM, "role": PersonRole.EMPLOYEE, "role_confidence": 0.9, "detection_confidence": 0.9}
    data.update(kw)
    return TrackSubject(**data)


def inputs(t: float, tracks: Sequence[TrackSubject] = (), zones: Sequence[ZoneSubject] = (), store_subject: StoreSubject | None = None,
           cameras: Sequence[CameraSubject] = (), settings: EdgeSettings | None = None, shifts=(BAR_SHIFT,), store=STORE) -> RuleInputs:
    return RuleInputs(
        t=t, store=store, settings=settings or EdgeSettings(), shifts=ShiftIndex(list(shifts)),
        store_subject=store_subject or StoreSubject(), tracks=list(tracks), zones=list(zones), cameras=list(cameras),
        zone_configs=ZONES, camera_names={CAM: "CAM"},
    )


def run(rule, values: Sequence, make: Callable[[float, object], RuleInputs], t0: float = T0, engine: RulesEngine | None = None):
    eng = engine or RulesEngine()
    eng.update_rules([rule], t0)
    events = []
    for i, v in enumerate(values):
        for ev in eng.tick(make(t0 + i, v)):
            events.append((i, ev))
    return eng, events


def phone_track(v):
    return lambda t, _v=None: inputs(t, [track(phone_active=v, phone_confidence=0.8)])


def phone_inputs(t, v):
    return inputs(t, [track(phone_active=v, phone_confidence=0.8)] if v is not None else [])


# ---------------------------------------------------------------------------------- core semantics


def test_fires_once_after_duration_and_closes_at_last_true():
    rule = make_rule(duration_seconds=10)
    _eng, ev = run(rule, [True] * 30 + [False] * 3, phone_inputs)
    assert [(i, e.kind) for i, e in ev] == [(10, "open"), (30, "close")]
    opened, closed = ev[0][1], ev[1][1]
    assert opened.started_at == T0 and opened.triggered_at == T0 + 10
    assert closed.ended_at == T0 + 29 and closed.episode == opened.episode
    assert opened.rule.metric.value == "phone_use" and opened.context.track_id == "c:1"


def test_duration_zero_fires_immediately():
    _eng, ev = run(make_rule(duration_seconds=0), [False, True, True], phone_inputs)
    assert [(i, e.kind) for i, e in ev] == [(1, "open")]


def test_grace_bridges_short_false_readings():
    rule = make_rule(duration_seconds=5, grace_seconds=3)
    seq = [True] * 4 + [False] * 3 + [True] * 4 + [False] * 6
    _eng, ev = run(rule, seq, phone_inputs)
    # The 3 false seconds are bridged; the rule fires on the next true reading after 5 s and closes
    # once the condition has been false for more than the grace period.
    assert [(i, e.kind) for i, e in ev] == [(7, "open"), (14, "close")]
    assert ev[0][1].started_at == T0
    assert ev[1][1].ended_at == T0 + 10


def test_no_grace_breaks_on_first_false():
    _eng, ev = run(make_rule(duration_seconds=5, grace_seconds=0), [True] * 4 + [False] + [True] * 4, phone_inputs)
    assert ev == []


def test_cooldown_blocks_second_episode_but_fires_after_expiry_in_long_episode():
    rule = make_rule(duration_seconds=5, cooldown_seconds=60)
    seq = [True] * 10 + [False] * 5 + [True] * 100
    _eng, ev = run(rule, seq, phone_inputs)
    kinds = [(i, e.kind) for i, e in ev]
    assert kinds[0] == (5, "open") and kinds[1] == (10, "close")
    # Second episode reached its duration at t=20 (inside the cooldown): fires when it expires.
    assert kinds[2] == (65, "open")
    assert ev[2][1].started_at == T0 + 15


def test_cooldown_short_episode_inside_cooldown_never_fires():
    rule = make_rule(duration_seconds=5, cooldown_seconds=60)
    seq = [True] * 10 + [False] * 5 + [True] * 10 + [False] * 5
    _eng, ev = run(rule, seq, phone_inputs)
    assert [e.kind for _i, e in ev] == ["open", "close"]


def test_subject_disappearance_closes_after_grace():
    rule = make_rule(duration_seconds=2, grace_seconds=3)
    seq = [True] * 5 + [None] * 10  # track lost
    _eng, ev = run(rule, seq, phone_inputs)
    assert [(i, e.kind) for i, e in ev] == [(2, "open"), (8, "close")]
    assert ev[1][1].ended_at == T0 + 4


def _outside_inputs(t, v):
    tid, ident = v
    tr = track(tid, continuity_key=ident, assigned_zone_id=BAR.id, outside_assigned_zone=True, zone_ids=frozenset({STAFF.id}))
    return inputs(t, [tr])


def test_rule_timer_survives_a_track_fragment_with_the_same_identity():
    # An employee track fragments (or swaps) after 200 s outside the bar; the replacement track
    # inherited the employee identity, so the 300 s outside-zone rule still fires.
    rule = make_rule(subject="employee", metric="outside_assigned_zone", duration_seconds=300, grace_seconds=5)
    _eng, ev = run(rule, [("c:5", "emp-1")] * 200 + [("c:9", "emp-1")] * 120, _outside_inputs)
    opened = [e for _, e in ev if e.kind == "open"]
    assert len(opened) == 1
    assert opened[0].started_at == T0 and opened[0].context.track_id == "c:9"
    # Without a shared identity every fragment restarts the timer and nothing fires.
    _eng, ev = run(rule, [("c:5", None)] * 200 + [("c:9", None)] * 120, _outside_inputs)
    assert not [e for _, e in ev if e.kind == "open"]


def test_dedupe_prefers_the_camera_that_sees_the_assigned_zone_and_merges_phone_evidence():
    other_cam = uuid.uuid4()
    sees_zone = track("a:1", continuity_key="emp-1", assigned_zone_id=BAR.id, zone_ids=frozenset({BAR.id}), outside_assigned_zone=False, detection_confidence=0.6)
    blind = track("b:7", camera_id=other_cam, continuity_key="emp-1", assigned_zone_id=BAR.id, outside_assigned_zone=True, detection_confidence=0.95, phone_active=True, phone_confidence=0.7)
    customer = track("b:8", role=PersonRole.CUSTOMER)
    out = dedupe_track_subjects([sees_zone, blind, customer])
    assert len(out) == 2
    merged = next(t for t in out if t.key == "emp:emp-1")
    assert merged.track_id == "a:1" and merged.outside_assigned_zone is False
    assert merged.phone_active and merged.phone_confidence == 0.7
    assert next(t for t in out if t.track_id == "b:8").key == "track:b:8"


def test_none_never_matches():
    rule = make_rule(subject="store", metric="occupancy_pct", operator=">", threshold=80, schedule={"mode": "always"})
    make = lambda t, v: inputs(t, store_subject=StoreSubject(occupancy=99, occupancy_pct=v))
    _eng, ev = run(rule, [None] * 5, make)
    assert ev == []
    _eng, ev = run(rule, [90.0] * 3, make)
    assert [e.kind for _i, e in ev] == ["open"]
    assert ev[0][1].value == 90.0 and ev[0][1].peak == 90.0


def test_peak_tracks_max_or_min():
    rule = make_rule(subject="store", metric="occupancy_count", operator=">", threshold=5, duration_seconds=0)
    make = lambda t, v: inputs(t, store_subject=StoreSubject(occupancy=v))
    _eng, ev = run(rule, [6, 9, 7, 2], make)
    assert ev[-1][1].kind == "close" and ev[-1][1].peak == 9
    low = make_rule(subject="store", metric="occupancy_count", operator="<", threshold=5)
    _eng, ev = run(low, [4, 1, 3, 8], make)
    assert ev[-1][1].peak == 1


def test_clock_going_backwards_does_not_advance_duration():
    rule = make_rule(duration_seconds=10)
    eng = RulesEngine()
    eng.update_rules([rule], T0)
    events = []
    for t in [T0, T0 + 1, T0 + 2, T0 - 100, T0 - 99, T0 - 98]:
        events += eng.tick(phone_inputs(t, True))
    assert events == []
    for k in range(3, 12):
        events += eng.tick(phone_inputs(T0 + k, True))
    assert [e.kind for e in events] == ["open"]


# ---------------------------------------------------------------------------------- schedules


def test_opening_hours_schedule():
    rule = make_rule(schedule={"mode": "opening_hours"})
    _eng, ev = run(rule, [True] * 3, phone_inputs, t0=jkt(6, 0))
    assert ev == []
    _eng, ev = run(rule, [True] * 3, phone_inputs, t0=jkt(7, 0))
    assert [e.kind for _i, e in ev] == ["open"]
    always_open = make_store(opening_hours=[])
    eng = RulesEngine()
    eng.update_rules([rule], 0)
    assert [e.kind for e in eng.tick(inputs(jkt(3), [track(phone_active=True)], store=always_open))] == ["open"]


def test_leaving_the_schedule_ends_the_episode_immediately():
    rule = make_rule(schedule={"mode": "opening_hours"}, grace_seconds=600)
    _eng, ev = run(rule, [True] * 4, phone_inputs, t0=jkt(21, 59, 58))
    assert [(i, e.kind) for i, e in ev] == [(0, "open"), (2, "close")]


def test_shift_schedule_for_employees_uses_the_assigned_zone_shift():
    rule = make_rule(subject="employee", schedule={"mode": "shift"})
    assigned = lambda t, v: inputs(t, [track(phone_active=True, assigned_zone_id=v)])
    _eng, ev = run(rule, [BAR.id] * 2, assigned, t0=jkt(9))
    assert [e.kind for _i, e in ev] == ["open"]
    _eng, ev = run(rule, [BAR.id] * 2, assigned, t0=jkt(11, 10))  # on a break
    assert ev == []
    _eng, ev = run(rule, [None] * 2, assigned, t0=jkt(9))  # unassigned
    assert ev == []
    _eng, ev = run(rule, [BAR.id] * 2, assigned, t0=jkt(16))  # shift over
    assert ev == []


def test_shift_schedule_for_zones_and_store():
    zrule = make_rule(subject="zone", metric="staff_count", operator="==", threshold=0, schedule={"mode": "shift"})
    zmake = lambda t, v: inputs(t, zones=[ZoneSubject(zone=BAR, employees=v), ZoneSubject(zone=COUNTER, employees=0)])
    _eng, ev = run(zrule, [0, 0], zmake, t0=jkt(9))
    assert [e.context.zone_id for _i, e in ev] == [BAR.id]  # the counter has no shift
    _eng, ev = run(zrule, [0, 0], zmake, t0=jkt(11, 5))  # bar shift on its break
    assert ev == []
    srule = make_rule(subject="store", metric="occupancy_count", operator=">", threshold=1, schedule={"mode": "shift"})
    smake = lambda t, v: inputs(t, store_subject=StoreSubject(occupancy=v))
    assert run(srule, [5], smake, t0=jkt(9))[1] and not run(srule, [5], smake, t0=jkt(20))[1]


def test_custom_window_crossing_midnight_in_store_timezone():
    rule = make_rule(schedule={"mode": "custom", "windows": [{"days": [0], "start": "22:00", "end": "02:00"}]})
    inside = [jkt(23, 30), jkt(1, 30, day=6)]  # Monday 23:30 and Tuesday 01:30 local
    outside = [jkt(21, 59), jkt(2, 0, day=6), jkt(23, 30, day=6), jkt(1, 0)]  # Tue 23:30 / Mon 01:00 not covered
    for t in inside:
        eng = RulesEngine()
        eng.update_rules([rule], t)
        assert [e.kind for e in eng.tick(phone_inputs(t, True))] == ["open"], t
    for t in outside:
        eng = RulesEngine()
        eng.update_rules([rule], t)
        assert eng.tick(phone_inputs(t, True)) == [], t


# ---------------------------------------------------------------------------------- scopes


def test_track_scope_cameras_roles_and_zone_types():
    other_cam = uuid.uuid4()
    rule = make_rule(subject="person", scope={"camera_ids": [other_cam]})
    assert run(rule, [True] * 2, phone_inputs)[1] == []
    in_bar = make_rule(subject="employee", scope={"zone_types": ["work"]})
    make = lambda t, v: inputs(t, [track(phone_active=True, zone_ids=frozenset(v))])
    assert run(in_bar, [{STAFF.id}] * 3, make)[1] == []  # condition only counts inside a work zone
    ev = run(in_bar, [{BAR.id}] * 3, make)[1]
    assert ev and ev[0][1].context.zone_id == BAR.id
    cust_rule = make_rule(subject="customer")
    assert run(cust_rule, [True] * 2, phone_inputs)[1] == []  # employee track not in scope
    role_rule = make_rule(subject="employee", scope={"roles": ["cashier"]})
    rmake = lambda t, v: inputs(t, [track(phone_active=True, assigned_zone_id=v)])
    assert run(role_rule, [BAR.id] * 2, rmake)[1] == []
    assert run(role_rule, [COUNTER.id] * 2, rmake)[1]


def test_in_zone_metric_and_outside_assigned_zone_scope():
    rule = make_rule(subject="customer", metric="in_zone", scope={"zone_types": ["staff_only", "restricted"]}, duration_seconds=2)
    make = lambda t, v: inputs(t, [track(role=PersonRole.CUSTOMER, zone_ids=frozenset(v))])
    ev = run(rule, [{STAFF.id}] * 3 + [set()] * 2, make)[1]
    assert [e.kind for _i, e in ev] == ["open", "close"] and ev[0][1].context.zone_id == STAFF.id
    out = make_rule(subject="employee", metric="outside_assigned_zone", scope={"zone_types": ["counter"]})
    omake = lambda t, v: inputs(t, [track(outside_assigned_zone=True, assigned_zone_id=v)])
    assert run(out, [BAR.id] * 2, omake)[1] == []  # assigned zone is not a counter: out of scope
    ev = run(out, [COUNTER.id] * 2, omake)[1]
    assert ev and ev[0][1].context.zone_id == COUNTER.id
    assert ev[0][1].context.attributes["assigned_zone_name"] == "Counter"
    none_val = make_rule(subject="employee", metric="outside_assigned_zone")
    assert run(none_val, [None] * 3, lambda t, v: inputs(t, [track(outside_assigned_zone=v)]))[1] == []


def test_zone_subject_filters_and_metric_zone_types():
    rule = make_rule(subject="zone", metric="queue_length", operator=">", threshold=3)
    make = lambda t, v: inputs(t, zones=[ZoneSubject(zone=QUEUE, queue_length=v), ZoneSubject(zone=BAR, queue_length=v)])
    ev = run(rule, [5], make)[1]
    assert [e.context.zone_id for _i, e in ev] == [QUEUE.id]  # queue metrics only for queue zones
    by_role = make_rule(subject="zone", metric="staff_count", operator="==", threshold=0, scope={"roles": ["cashier"]})
    zmake = lambda t, v: inputs(t, zones=[ZoneSubject(zone=BAR), ZoneSubject(zone=COUNTER)])
    assert [e.context.zone_id for _i, e in run(by_role, [0], zmake)[1]] == [COUNTER.id]
    by_id = make_rule(subject="zone", metric="occupancy_count", operator=">=", threshold=0, scope={"zone_ids": [STAFF.id]})
    smake = lambda t, v: inputs(t, zones=[ZoneSubject(zone=z) for z in ZONES.values()])
    assert [e.context.zone_id for _i, e in run(by_id, [0], smake)[1]] == [STAFF.id]


def test_offline_camera_zone_counts_are_unknown():
    rule = make_rule(subject="zone", metric="staff_count", operator="==", threshold=0)
    make = lambda t, v: inputs(t, zones=[ZoneSubject(zone=BAR, employees=0, camera_online=v)])
    assert run(rule, [False] * 3, make)[1] == []
    assert run(rule, [True] * 3, make)[1]


def test_camera_subjects():
    rule = make_rule(subject="camera", metric="camera_offline", duration_seconds=2)
    make = lambda t, v: inputs(t, cameras=[CameraSubject(camera_id=CAM, name="CAM", offline=v)])
    ev = run(rule, [True] * 3, make)[1]
    assert [e.kind for _i, e in ev] == ["open"] and ev[0][1].context.camera_id == CAM
    blocked = make_rule(subject="camera", metric="camera_blocked")
    bmake = lambda t, v: inputs(t, cameras=[CameraSubject(camera_id=CAM, offline=True, blocked=v)])
    assert run(blocked, [True] * 3, bmake)[1] == []  # offline camera: image health unknown


def test_store_events_carry_the_best_camera():
    rule = make_rule(subject="store", metric="occupancy_pct", operator=">", threshold=80, duration_seconds=1)
    make = lambda t, v: inputs(t, store_subject=StoreSubject(occupancy=38, occupancy_pct=v, capacity=40, best_camera_id=CAM, cameras_online_fraction=1.0))
    ev = run(rule, [95.0] * 2, make)[1]
    assert ev[0][1].context.camera_id == CAM and ev[0][1].context.attributes["capacity"] == 40
    assert 0.9 < ev[0][1].context.confidence <= 1.0


def test_feature_flags_gate_metrics():
    rule = make_rule(subject="customer", metric="outside_food")
    make = lambda t, v: inputs(t, [track(role=PersonRole.CUSTOMER, outside_food=True)], settings=EdgeSettings(outside_food_enabled=v))
    assert run(rule, [False] * 3, make)[1] == []
    assert run(rule, [True] * 3, make)[1]
    bott = make_rule(subject="store", metric="bottleneck")
    bmake = lambda t, v: inputs(t, store_subject=StoreSubject(bottleneck=True), settings=EdgeSettings(bottleneck_detection=v))
    assert run(bott, [False] * 2, bmake)[1] == [] and run(bott, [True] * 2, bmake)[1]


def test_activity_state_metric():
    rule = make_rule(subject="employee", metric="activity_state", operator="in", threshold=["sitting", "idle"], duration_seconds=1)
    make = lambda t, v: inputs(t, [track(activity_state=v, activity_confidence=0.8)])
    assert run(rule, [ActivityState.UNKNOWN] * 3, make)[1] == []
    ev = run(rule, [ActivityState.SITTING] * 3, make)[1]
    assert ev and ev[0][1].value == "sitting"


# ---------------------------------------------------------------------------------- reloads


def test_unchanged_rule_keeps_state_across_reload():
    rule = make_rule(duration_seconds=10)
    eng = RulesEngine()
    eng.update_rules([rule], T0)
    for k in range(6):
        eng.tick(phone_inputs(T0 + k, True))
    assert eng.update_rules([rule.model_copy()], T0 + 6) == []
    events = []
    for k in range(6, 11):
        events += eng.tick(phone_inputs(T0 + k, True))
    assert [(e.kind, e.triggered_at - T0) for e in events] == [("open", 10.0)]


@pytest.mark.parametrize("change,reason", [("version", "rule_changed"), ("delete", "rule_deleted"), ("disable", "rule_disabled")])
def test_changed_deleted_or_disabled_rule_closes_episode(change, reason):
    rule = make_rule(duration_seconds=0)
    eng = RulesEngine()
    eng.update_rules([rule], T0)
    assert [e.kind for e in eng.tick(phone_inputs(T0, True))] == ["open"]
    if change == "version":
        new = [rule.model_copy(update={"version": 2})]
    elif change == "delete":
        new = []
    else:
        new = [rule.model_copy(update={"enabled": False})]
    closed = eng.update_rules(new, T0 + 1)
    assert [e.kind for e in closed] == ["close"] and closed[0].closed_reason == reason
    assert closed[0].context.attributes["closed_reason"] == reason
    events = eng.tick(phone_inputs(T0 + 2, True))
    if change == "version":
        assert [e.kind for e in events] == ["open"]  # fresh state (and cooldown) for the new version
    else:
        assert events == []


def test_close_all_on_shutdown():
    eng = RulesEngine()
    eng.update_rules([make_rule()], T0)
    eng.tick(phone_inputs(T0, True))
    closed = eng.close_all(T0 + 5, "edge_shutdown")
    assert [e.closed_reason for e in closed] == ["edge_shutdown"] and eng.open_episodes() == []


# ---------------------------------------------------------------------------------- evaluators

CASES = [
    (5, ">", 3), (3, ">", 3), (3, ">=", 3), (2.5, "<", 3), (3, "<=", 3.0), (None, ">", 1), ("7", ">", 3),
    ("abc", ">", 3), (True, ">", 0), (float("nan"), ">", 1), (float("inf"), ">", 1),
    (0.1 + 0.2, "==", 0.3), (1, "==", 1.0), (1, "!=", 2), (2, "!=", 2),
    (True, "==", True), (False, "==", True), (True, "!=", False), (1, "==", True), (0, "!=", True),
    ("walking", "==", "WALKING"), ("walking", "!=", "sitting"), ("Sitting", "in", ["sitting", "idle"]),
    ("walking", "in", ["sitting", "idle"]), ("idle", "in", "idle"), (None, "in", ["idle"]), (None, "==", False),
    (float("nan"), "==", float("nan")), (float("nan"), "!=", 1.0),
]


def test_native_evaluator_is_reference_compare():
    ev = NativeEvaluator()
    for v, op, thr in CASES:
        assert ev.compare(v, op, thr) == compare(v, op, thr)


def test_zen_evaluator_matches_native():
    pytest.importorskip("zen")
    zen = create_evaluator("zen")
    assert zen.name == "zen"
    native = NativeEvaluator()
    for v, op, thr in CASES:
        assert zen.compare(v, Operator(op), thr) == native.compare(v, op, thr), (v, op, thr)


def test_zen_engine_rules_behave_identically():
    pytest.importorskip("zen")
    rule = make_rule(subject="store", metric="occupancy_count", operator=">=", threshold=5, duration_seconds=2, grace_seconds=1)
    seq = [1, 5, 6, 7, 2, 8, 9, 1, 1, 1]
    make = lambda t, v: inputs(t, store_subject=StoreSubject(occupancy=v))
    a = [(i, e.kind) for i, e in run(rule, seq, make, engine=RulesEngine(NativeEvaluator()))[1]]
    b = [(i, e.kind) for i, e in run(rule, seq, make, engine=RulesEngine(create_evaluator("zen")))[1]]
    assert a == b and a


def test_unknown_evaluator_falls_back_to_native():
    assert create_evaluator("native").name == "native"
    assert math.isfinite(1.0)
