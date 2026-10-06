"""End-to-end runs of the whole pipeline on the simulated café (accelerated, deterministic)."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from pathlib import Path

import pytest
from cctv_contracts.enums import Direction, MediaStatus
from cctv_contracts.messages import EventAction, MetricName, parse_message

from edge_agent.cli import run_simulation
from edge_agent.clock import ManualClock
from edge_agent.demo_config import build_demo_config
from edge_agent.runtime import Runtime
from edge_agent.settings import Settings
from edge_agent.sink import MemorySink
from tests.conftest import jkt


@pytest.fixture(scope="module")
def e2e(tmp_path_factory: pytest.TempPathFactory):
    data = tmp_path_factory.mktemp("e2e")
    records: list[logging.LogRecord] = []

    class Grab(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = Grab(level=logging.WARNING)
    logging.getLogger().addHandler(handler)
    try:
        sink = MemorySink()
        rt, _ = run_simulation(
            minutes=30, fps=2.0, width=320, start=jkt(8, 0), force_anomalies=True, sink=sink, data_dir=data, inline_media=True
        )
    finally:
        logging.getLogger().removeHandler(handler)
    return rt, sink, records


def test_every_message_validates_against_the_contracts(e2e):
    _rt, sink, _logs = e2e
    kinds = Counter()
    for m in sink.messages:
        parsed = parse_message(m.model_dump_json())
        kinds[parsed.kind] += 1
    for kind in ("event", "metrics", "visits", "segments", "crossings", "heatmap", "health", "live_state", "tables"):
        assert kinds[kind] > 0, kind


def test_forced_anomalies_raise_events_with_media(e2e):
    _rt, sink, _logs = e2e
    events = [m.event for m in sink.of_kind("event")]
    opened = {e.type for e in events if e.action is EventAction.OPENED}
    assert {"phone_use", "outside_assigned_zone", "occupancy_pct"} <= opened, opened
    by_id = defaultdict(list)
    for e in events:
        by_id[e.event_id].append(e)
    for msgs in by_id.values():
        assert msgs[0].action is EventAction.OPENED
        closed = [i for i, e in enumerate(msgs) if e.action is EventAction.CLOSED]
        assert len(closed) <= 1 and (not closed or closed[0] == len(msgs) - 1)  # closed is always last
    phone = next(e for e in events if e.type == "phone_use" and e.action is EventAction.OPENED)
    assert phone.subject_role.value == "employee" and phone.track_id and phone.bbox and phone.triggered_at > phone.started_at
    assert sink.media, "media uploads were queued"
    for _event_msg, files in sink.media:
        for f in files:
            assert Path(f.path).exists() and Path(f.path).stat().st_size > 0
    with_clip = [e for e in events if e.clip_status is MediaStatus.READY]
    assert with_clip and all(e.snapshot_status in (MediaStatus.READY, MediaStatus.FAILED) for e in with_clip)


def test_crossings_in_both_directions_and_balanced_counts(e2e):
    rt, sink, _logs = e2e
    crossings = [c for m in sink.of_kind("crossings") for c in m.crossings if not c.duplicate_of]
    ins = sum(c.direction is Direction.IN for c in crossings)
    outs = sum(c.direction is Direction.OUT for c in crossings)
    w = rt.sim_world
    assert ins > 0 and outs > 0
    assert abs(ins - w.entered) <= max(2, 0.1 * w.entered), (ins, w.entered)
    assert abs((ins - outs) - (w.entered - w.exited)) <= 3


def test_occupancy_never_negative_and_metrics_present(e2e):
    _rt, sink, _logs = e2e
    states = sink.of_kind("live_state")
    assert all(s.occupancy >= 0 for s in states) and max(s.occupancy for s in states) > 20  # the crowd burst
    pts = [p for m in sink.of_kind("metrics") for p in m.points]
    store_occ = [p for p in pts if p.metric is MetricName.STORE_OCCUPANCY]
    assert store_occ and min(p.min for p in store_occ) >= 0
    names = {p.metric for p in pts}
    assert {MetricName.ENTRIES, MetricName.QUEUE_LENGTH, MetricName.STAFF_COVERAGE_PCT, MetricName.OCCUPANCY} <= names


def test_no_errors_logged(e2e):
    _rt, _sink, logs = e2e
    errors = [r.getMessage() for r in logs if r.levelno >= logging.ERROR]
    assert errors == []


def test_shutdown_closes_open_events_and_flushes(e2e):
    _rt, sink, _logs = e2e
    events = [m.event for m in sink.of_kind("event")]
    open_ids = {e.event_id for e in events if e.action is EventAction.OPENED}
    closed_ids = {e.event_id for e in events if e.action is EventAction.CLOSED}
    assert open_ids == closed_ids  # every event is closed by the end of the run
    reasons = {e.attributes.get("closed_reason") for e in events if e.action is EventAction.CLOSED}
    assert reasons <= {None, "simulation_end"}


def test_hot_reload_keeps_unchanged_state_and_closes_changed_rules(settings: Settings):
    clock = ManualClock(jkt(9, 0))
    sink = MemorySink()
    rt = Runtime(settings, clock, sink, inline_media=True, system_monitor=False)
    cfg = build_demo_config("kemang", analysis_fps=2.0)
    rt.apply_config(cfg)
    for _ in range(60):
        rt.tick()
        clock.advance(0.5)
    bar = next(c for c in rt.cameras.values() if c.cfg.stream_url.endswith("cam_bar"))
    tracks_before = set(bar.persons)
    assert tracks_before
    # Same cameras/zones, one rule changed, one zone moved.
    data = cfg.model_dump(mode="json")
    data["rules"][0]["version"] = 2
    moved = next(z for z in data["zones"] if z["name"] == "Order queue")
    moved["version"] = 2
    moved["points"] = [[p[0] * 0.99, p[1]] for p in moved["points"]]
    from cctv_contracts.config import EdgeConfig

    new_cfg = EdgeConfig.model_validate(data).with_version()
    rt.apply_config(new_cfg)
    assert set(bar.persons) & tracks_before  # tracks survive the reload (camera unchanged)
    assert any(z.version == 2 for z in bar.zone_engine.zones)
    for _ in range(10):
        rt.tick()
        clock.advance(0.5)
    # A changed stream URL restarts the camera: its tracks end.
    data2 = new_cfg.model_dump(mode="json")
    for c in data2["cameras"]:
        if c["stream_url"].endswith("cam_bar"):
            c["stream_url"] = "sim://cam_seating"
    rt.apply_config(EdgeConfig.model_validate(data2).with_version())
    bar2 = rt.cameras[bar.cfg.id]
    assert bar2 is not bar and not (set(bar2.persons) & tracks_before)
    rt.shutdown()
    health = sink.of_kind("health")[-1]
    assert health.device.config_version == rt.config.version


def test_shutdown_closes_events_with_edge_shutdown_reason(settings: Settings):
    clock = ManualClock(jkt(9, 0))
    sink = MemorySink()
    rt = Runtime(settings, clock, sink, inline_media=True, system_monitor=False)
    cfg = build_demo_config("kemang", analysis_fps=2.0)
    data = cfg.model_dump(mode="json")
    data["rules"].append(
        {"id": "00000000-0000-0000-0000-00000000abcd", "name": "anyone", "subject": "store", "metric": "occupancy_count", "operator": ">=", "threshold": 0, "duration_seconds": 0, "cooldown_seconds": 0}
    )
    from cctv_contracts.config import EdgeConfig

    rt.apply_config(EdgeConfig.model_validate(data))
    for _ in range(20):
        rt.tick()
        clock.advance(0.5)
    rt.shutdown()
    closed = [m.event for m in sink.of_kind("event") if m.event.action is EventAction.CLOSED and m.event.rule_name == "anyone"]
    assert closed and closed[0].attributes["closed_reason"] == "edge_shutdown"


@pytest.mark.slow
def test_counting_and_occupancy_accuracy_over_an_hour(tmp_path: Path):
    """PRD accuracy targets on the simulator: entries/exits within 5 %, occupancy error <= 10 %."""
    samples: list[tuple[int, int]] = []
    last = {"s": -1}

    def on_tick(rt, t):
        s = int(t)
        if s % 5 or s == last["s"]:
            return
        last["s"] = s
        samples.append((rt.sim_world.inside_count(), rt.occupancy.occupancy))

    sink = MemorySink()
    rt, _ = run_simulation(minutes=65, fps=5.0, width=320, start=jkt(6, 55), force_anomalies=True, sink=sink, data_dir=tmp_path, on_tick=on_tick)
    crossings = [c for m in sink.of_kind("crossings") for c in m.crossings if not c.duplicate_of]
    ins = sum(c.direction is Direction.IN for c in crossings)
    outs = sum(c.direction is Direction.OUT for c in crossings)
    w = rt.sim_world
    assert w.entered >= 40 and w.exited >= 20
    assert abs(ins - w.entered) <= max(1, 0.05 * w.entered), (ins, w.entered)
    assert abs(outs - w.exited) <= max(1, 0.05 * w.exited), (outs, w.exited)
    steady = samples[60:]  # skip the first 5 minutes
    truth = sum(t for t, _o in steady)
    err = sum(abs(o - t) for t, o in steady)
    assert truth > 0 and err / truth <= 0.10, err / truth
