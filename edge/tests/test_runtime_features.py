from __future__ import annotations

import uuid
from pathlib import Path

import cv2
import numpy as np
from cctv_contracts.config import EdgeConfig, EdgeSettings
from cctv_contracts.enums import MediaStatus, PersonRole
from cctv_contracts.messages import EventAction, parse_message

from edge_agent.clock import ManualClock
from edge_agent.demo_config import build_demo_config
from edge_agent.events.manager import EventManager
from edge_agent.health.system import SystemMonitor
from edge_agent.media.ring_buffer import RingBuffer
from edge_agent.rules.engine import RuleEvent, SubjectContext
from edge_agent.runtime import Runtime
from edge_agent.settings import Settings
from edge_agent.sink import MemorySink
from tests.conftest import jkt, make_rule


def _ring() -> RingBuffer:
    rb = RingBuffer(10.0)
    rng = np.random.default_rng(0)
    for k in range(60):
        img = (rng.random((90, 160, 3)) * 255).astype(np.uint8)
        rb.append(1000.0 + k * 0.2, img, [("c:1", (0.1, 0.1, 0.4, 0.9))], [(0.15, 0.1, 0.35, 0.3)])
    return rb


def _rev(kind: str, metric: str = "phone_use", camera: uuid.UUID | None = None, episode: int = 1, t: float = 1010.0) -> RuleEvent:
    rule = make_rule(metric=metric, subject="camera" if metric.startswith("camera") else "person")
    ctx = SubjectContext(camera_id=camera, track_id="c:1", subject_role=PersonRole.EMPLOYEE, bbox=(0.1, 0.1, 0.4, 0.9), confidence=0.8, attributes={"value": True})
    return RuleEvent(kind=kind, episode=episode, rule=rule, subject_key="track:c:1", started_at=t - 5, triggered_at=t, ended_at=t + 2 if kind == "close" else None, value=True, peak=None, context=ctx)


def test_event_manager_media_lifecycle(tmp_path: Path):
    cam = uuid.uuid4()
    ring = _ring()
    sink = MemorySink()
    em = EventManager(
        store_id=uuid.uuid4(), device_id="d", sink=sink, data_dir=tmp_path, ring_lookup=lambda c: ring if c == cam else None,
        fps_lookup=lambda c: 5.0, settings=lambda: EdgeSettings(clip_pre_seconds=4, clip_post_seconds=4), inline_media=True,
    )
    em.handle(_rev("open", camera=cam, t=1010.0), 1010.0)
    em.handle(_rev("close", camera=cam, t=1010.0), 1012.0)  # closes before the clip is ready
    msgs = [m.event for m in sink.of_kind("event")]
    assert [m.action for m in msgs] == [EventAction.OPENED]
    assert msgs[0].clip_status is MediaStatus.PENDING and msgs[0].snapshot_status is MediaStatus.PENDING
    for k in range(25):  # post-roll frames arrive
        ring.append(1012.0 + k * 0.2, np.zeros((90, 160, 3), np.uint8), [], [])
        em.tick(1012.0 + k * 0.2)
    actions = [m.event.action for m in sink.of_kind("event")]
    assert actions == [EventAction.OPENED, EventAction.UPDATED, EventAction.CLOSED]  # closed is last
    final = sink.of_kind("event")[-1].event
    assert final.clip_status is MediaStatus.READY and final.snapshot_status is MediaStatus.READY
    assert final.ended_at is not None and final.duration_seconds == 7.0
    fields = sorted(f.field for _ev, files in sink.media for f in files)
    assert fields == ["clip", "snapshot"]
    for ev_msg, files in sink.media:
        parse_message(ev_msg.model_dump_json())
        assert all(Path(f.path).exists() for f in files)


def test_camera_offline_events_have_no_media_and_missing_frames_fail(tmp_path: Path):
    sink = MemorySink()
    em = EventManager(
        store_id=uuid.uuid4(), device_id="d", sink=sink, data_dir=tmp_path, ring_lookup=lambda c: None,
        fps_lookup=lambda c: 5.0, settings=EdgeSettings, inline_media=True,
    )
    em.handle(_rev("open", metric="camera_offline", camera=uuid.uuid4()), 1010.0)
    ev = sink.of_kind("event")[0].event
    assert ev.clip_status is MediaStatus.NONE and ev.snapshot_status is MediaStatus.NONE
    em.handle(_rev("open", camera=uuid.uuid4(), episode=2), 1011.0)
    failed = sink.of_kind("event")[-1].event
    assert failed.action is EventAction.UPDATED and failed.clip_status is MediaStatus.FAILED
    assert "no frames" in failed.attributes["media_error"]
    em.shutdown(1020.0)


def _stepped(settings: Settings, fps: float = 2.0, **edge: object) -> tuple[Runtime, ManualClock, MemorySink]:
    clock = ManualClock(jkt(9, 0))
    sink = MemorySink()
    rt = Runtime(settings, clock, sink, inline_media=True, system_monitor=False)
    rt.apply_config(build_demo_config("kemang", analysis_fps=fps, settings=EdgeSettings(**edge)))
    return rt, clock, sink


def test_positions_for_the_digital_twin(settings: Settings):
    rt, clock, sink = _stepped(settings, send_positions=True, positions_hz=1.0)
    for _ in range(30):
        rt.tick()
        clock.advance(0.5)
    pos = sink.of_kind("positions")
    assert pos and any(p.positions for p in pos)
    floor = rt.config.store.floors[0]
    for msg in pos:
        parse_message(msg.model_dump_json())
        for p in msg.positions:
            assert p.floor_id == floor.id and -0.5 <= p.x <= floor.width_m + 0.5 and -0.5 <= p.y <= floor.height_m + 0.5
    rt.shutdown()


def test_reid_assigns_anonymous_day_scoped_person_ids(settings: Settings):
    rt, clock, sink = _stepped(settings, reid_enabled=True)
    for _ in range(40):
        rt.tick()
        clock.advance(0.5)
    ids = [ps.person_id for cam in rt.cameras.values() for ps in cam.persons.values() if ps.person_id]
    assert ids and all(i.startswith("P-20261005-") for i in ids)
    rt.shutdown()
    segs = [s for m in sink.of_kind("segments") for s in m.segments]
    assert any(s.person_id for s in segs)


def test_load_shedding_lowers_and_restores_fps(settings: Settings):
    slow, _c, _s = _stepped(settings)  # 2 fps cameras are already at the floor: never shed
    for k in range(100):
        slow._load_shedding(k * 0.5, 5.0)
    assert slow.fps_scale == 1.0
    slow.shutdown()
    rt, _clock, _sink = _stepped(settings, fps=5.0)
    budget = rt.tick_interval()
    t = 0.0
    while t < 12.0:
        rt._load_shedding(t, budget * 3)
        t += budget
    assert rt.fps_scale < 1.0
    assert all(c.effective_fps(rt.fps_scale) >= 2.0 - 1e-9 for c in rt.cameras.values())
    while t < 600.0:  # recovers gradually: x1.1 per 30 s of headroom
        rt._load_shedding(t, budget * 0.1)
        t += budget
    assert rt.fps_scale == 1.0
    rt.shutdown()


def test_system_monitor_samples(tmp_path: Path):
    s = SystemMonitor(tmp_path).sample()
    assert s.cpu_pct is not None and 0 <= s.mem_pct <= 100 and s.disk_free_gb and s.disk_free_gb > 0


def test_privacy_masked_frames_reach_the_ring_buffer(settings: Settings):
    rt, clock, _sink = _stepped(settings)
    for _ in range(6):
        rt.tick()
        clock.advance(0.5)
    seating = next(c for c in rt.cameras.values() if c.cfg.stream_url.endswith("cam_seating"))
    frame = seating.ring.latest().decode()
    h, w = frame.shape[:2]
    assert frame[: int(0.08 * h) - 2, : int(0.12 * w) - 2].max() < 25  # masked corner stays black (JPEG)
    assert cv2.mean(frame)[0] > 30
    rt.shutdown()


def test_config_with_uncalibrated_camera_without_zones(settings: Settings):
    data = build_demo_config("kemang", analysis_fps=2.0).model_dump(mode="json")
    for c in data["cameras"]:
        if c["stream_url"].endswith("cam_seating"):
            c["homography"] = None
            seat_id = c["id"]
    data["zones"] = [z for z in data["zones"] if z["camera_id"] != seat_id]
    data["shifts"] = [s for s in data["shifts"] if all(any(z["id"] == zid for z in data["zones"]) for zid in s["zone_ids"])]
    clock = ManualClock(jkt(9, 0))
    sink = MemorySink()
    rt = Runtime(settings, clock, sink, inline_media=True, system_monitor=False)
    rt.apply_config(EdgeConfig.model_validate(data))
    for _ in range(40):
        rt.tick()
        clock.advance(0.5)
    rt.shutdown()
    assert rt.errors == 0
    grids = [g for m in sink.of_kind("heatmap") for g in m.grids]
    assert any(g.space == "image" for g in grids) and any(g.space == "floor" for g in grids)
