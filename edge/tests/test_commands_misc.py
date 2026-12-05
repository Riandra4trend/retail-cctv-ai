from __future__ import annotations

import base64
import json
import logging
import socket
import threading
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
from cctv_contracts.commands import CommandType, EdgeCommand
from cctv_contracts.enums import LabelSource, PersonRole, ZoneType
from cctv_contracts.messages import LiveFrameMeta
from cctv_contracts.subjects import LIVE_META_HEADER

from edge_agent.clock import ManualClock
from edge_agent.commands import CommandHandler
from edge_agent.demo_config import build_demo_config
from edge_agent.ingest.onvif import build_probe, discover, guess_rtsp_urls, parse_probe_matches, parse_scopes
from edge_agent.ingest.probe import probe_stream
from edge_agent.ingest.source import file_url_to_path, fourcc_to_str
from edge_agent.logging import JsonFormatter, SecretScrubber, mask_url, register_secret, scrub, setup_logging
from edge_agent.runtime import Runtime
from edge_agent.settings import Settings
from edge_agent.sim.render import SceneRenderer
from edge_agent.sim.world import SimWorld
from edge_agent.sink import MemorySink
from tests.conftest import jkt


@pytest.fixture
def runtime(settings: Settings):
    clock = ManualClock(jkt(9, 0))
    rt = Runtime(settings, clock, MemorySink(), inline_media=True, system_monitor=False)
    rt.apply_config(build_demo_config("kemang", analysis_fps=2.0))
    for _ in range(40):  # 20 s
        rt.tick()
        clock.advance(0.5)
    yield rt
    rt.shutdown()


def cam_id(rt: Runtime, key: str) -> uuid.UUID:
    return next(c.cfg.id for c in rt.cameras.values() if c.cfg.stream_url.endswith(key))


async def _cmd(handler: CommandHandler, type_: CommandType, payload: dict) -> dict:
    raw = await handler.handle_raw(EdgeCommand(type=type_, payload=payload).model_dump_json())
    return json.loads(raw)


# ---------------------------------------------------------------------------------- commands


async def test_ping_and_invalid_requests(runtime: Runtime):
    h = CommandHandler(runtime)
    rep = await _cmd(h, CommandType.PING, {})
    assert rep["ok"] and rep["data"]["config_version"] == runtime.config.version
    bad = json.loads(await h.handle_raw(b'{"type": "snapshot", "request_id": "%s", "payload": {}}' % str(uuid.uuid4()).encode()))
    assert not bad["ok"] and bad["code"] == "invalid_payload" and "camera_id" in bad["error"]
    not_json = json.loads(await h.handle_raw(b"not json"))
    assert not not_json["ok"] and not_json["code"] == "invalid_json"
    unsupported = json.loads(await h.handle_raw(b'{"type": "self_destruct"}'))
    assert not unsupported["ok"] and unsupported["code"] == "invalid_payload"
    unknown = await _cmd(h, CommandType.SNAPSHOT, {"camera_id": str(uuid.uuid4())})
    assert not unknown["ok"] and unknown["code"] == "unknown_camera" and "unknown camera" in unknown["error"]


async def test_crashing_command_replies_with_a_code_not_the_exception_text(runtime: Runtime):
    def crash(timeout: float, username: str | None, password: str | None):
        raise RuntimeError(f"cannot reach rtsp://admin:{password}@10.0.0.9/stream with password={password}")

    h = CommandHandler(runtime, discover_fn=crash)
    rep = await _cmd(h, CommandType.DISCOVER_ONVIF, {"username": "admin", "password": "hunter2"})
    assert not rep["ok"] and rep["code"] == "internal_error"
    assert rep["error"].startswith("RuntimeError") and "hunter2" not in rep["error"] and "rtsp" not in rep["error"]


async def test_snapshot_masked_unmasked_and_stale(runtime: Runtime):
    h = CommandHandler(runtime)
    cid = cam_id(runtime, "cam_seating")  # the demo config masks its top-left corner
    rep = await _cmd(h, CommandType.SNAPSHOT, {"camera_id": str(cid), "width": 320})
    assert rep["ok"], rep
    img = cv2.imdecode(np.frombuffer(base64.b64decode(rep["data"]["jpeg_b64"]), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] == 320 and img[2:10, 2:30].max() < 30  # masked corner is black
    raw = await _cmd(h, CommandType.SNAPSHOT, {"camera_id": str(cid), "width": 320, "apply_masks": False})
    img2 = cv2.imdecode(np.frombuffer(base64.b64decode(raw["data"]["jpeg_b64"]), np.uint8), cv2.IMREAD_COLOR)
    assert img2[2:10, 2:30].max() > 30
    runtime.clock.advance(15.0)  # no new frames for 15 s
    stale = await _cmd(h, CommandType.SNAPSHOT, {"camera_id": str(cid)})
    assert not stale["ok"] and stale["code"] == "camera_offline" and "10 s" in stale["error"]


async def test_probe_command_on_a_generated_file(runtime: Runtime, tmp_path: Path):
    path = tmp_path / "sample.avi"
    wr = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), 10.0, (160, 120))
    for k in range(20):
        wr.write(np.full((120, 160, 3), k * 10, np.uint8))
    wr.release()
    h = CommandHandler(runtime)
    rep = await _cmd(h, CommandType.PROBE_CAMERA, {"url": "file:///" + str(path).replace("\\", "/"), "timeout_seconds": 10})
    data = rep["data"]
    assert rep["ok"] and data["ok"] and data["width"] == 160 and data["height"] == 120
    assert data["codec"] == "mjpg" and data["fps"] == pytest.approx(10.0) and data["snapshot_jpeg_b64"]
    missing = probe_stream("file:///" + str(tmp_path / "nope.mp4").replace("\\", "/"))
    assert not missing.ok and "does not exist" in missing.error
    assert not probe_stream("ftp://camera/1").ok
    sim = probe_stream("sim://cam_bar")
    assert sim.ok and sim.width == 1280 and sim.codec == "sim"


async def test_label_correction_and_reset_reference(runtime: Runtime):
    h = CommandHandler(runtime)
    cam = next(c for c in runtime.cameras.values() if c.persons)
    tid, ps = next(iter(cam.persons.items()))
    rep = await _cmd(h, CommandType.LABEL_CORRECTION, {"camera_id": str(cam.cfg.id), "track_id": tid, "role": "customer"})
    assert rep["ok"] and rep["data"]["applied"] is True
    assert ps.role.role is PersonRole.CUSTOMER and ps.role.source is LabelSource.MANUAL
    gone = await _cmd(h, CommandType.LABEL_CORRECTION, {"camera_id": str(cam.cfg.id), "track_id": "x:999", "role": "employee"})
    assert gone["ok"] and gone["data"]["applied"] is False
    reset = await _cmd(h, CommandType.RESET_CAMERA_REFERENCE, {"camera_id": str(cam.cfg.id)})
    assert reset["ok"] and reset["data"]["ok"]


async def test_live_start_ttl_expiry_and_camera_limit(runtime: Runtime):
    published: list[tuple[str, bytes, dict]] = []
    runtime.live.publisher = lambda subj, payload, headers: published.append((subj, payload, headers))
    runtime.live.max_cameras = 1
    h = CommandHandler(runtime)
    bar = cam_id(runtime, "cam_bar")
    rep = await _cmd(h, CommandType.LIVE_START, {"camera_id": str(bar), "max_fps": 2, "width": 320, "ttl_seconds": 5})
    assert rep["ok"]
    other = await _cmd(h, CommandType.LIVE_START, {"camera_id": str(cam_id(runtime, "cam_seating")), "ttl_seconds": 5})
    assert not other["ok"] and "limited" in other["error"]
    for _ in range(8):  # 4 s
        runtime.tick()
        runtime.clock.advance(0.5)
    assert published
    subj, jpeg, headers = published[-1]
    assert subj == f"cctv.live.{runtime.store_id}.{bar}"
    meta = LiveFrameMeta.model_validate_json(headers[LIVE_META_HEADER])
    assert meta.camera_id == bar and meta.width == 320 and cv2.imdecode(np.frombuffer(jpeg, np.uint8), 1) is not None
    n = len(published)
    for _ in range(10):  # TTL (5 s) passes without renewal
        runtime.tick()
        runtime.clock.advance(0.5)
    assert not runtime.live.is_live(bar) and len(published) <= n + 2
    stop = await _cmd(h, CommandType.LIVE_STOP, {"camera_id": str(bar)})
    assert stop["ok"] and stop["data"]["stopped"] is False


async def test_config_changed_triggers_refresh(runtime: Runtime):
    class Sync:
        refreshed = 0

        def trigger_refresh(self):
            Sync.refreshed += 1

    h = CommandHandler(runtime, config_sync=Sync())
    rep = await _cmd(h, CommandType.CONFIG_CHANGED, {"version": "new"})
    assert rep["ok"] and rep["data"]["refresh"] and Sync.refreshed == 1
    same = await _cmd(h, CommandType.CONFIG_CHANGED, {"version": runtime.config.version})
    assert same["data"]["refresh"] is False


# ---------------------------------------------------------------------------------- ONVIF

PROBE_MATCH = b"""<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
<SOAP-ENV:Body><d:ProbeMatches><d:ProbeMatch>
<d:Types>dn:NetworkVideoTransmitter</d:Types>
<d:Scopes>onvif://www.onvif.org/type/video_encoder onvif://www.onvif.org/name/HIKVISION%20DS-2CD2043 onvif://www.onvif.org/hardware/DS-2CD2043G0-I onvif://www.onvif.org/location/city/jakarta</d:Scopes>
<d:XAddrs>http://192.168.1.64/onvif/device_service http://[fe80::1]/onvif/device_service</d:XAddrs>
</d:ProbeMatch></d:ProbeMatches></SOAP-ENV:Body></SOAP-ENV:Envelope>"""


def test_parse_probe_matches_and_guesses():
    cams = parse_probe_matches(PROBE_MATCH, "192.168.1.64")
    assert len(cams) == 1
    c = cams[0]
    assert c.address == "192.168.1.64" and c.xaddr.startswith("http://192.168.1.64")
    assert c.manufacturer == "HIKVISION" and c.hardware == "DS-2CD2043G0-I" and c.name == "HIKVISION DS-2CD2043"
    assert guess_rtsp_urls("10.0.0.5", "Hikvision")[0] == "rtsp://10.0.0.5:554/Streaming/Channels/101"
    assert parse_scopes("onvif://www.onvif.org/mfr/Axis_Communications")["mfr"] == "Axis Communications"
    assert parse_probe_matches(b"<not-xml") == [] and parse_probe_matches(b'<!DOCTYPE x [<!ENTITY a "b">]><x/>') == []
    assert b"NetworkVideoTransmitter" in build_probe("abc") and b"uuid:abc" in build_probe("abc")


def test_discover_against_a_fake_camera():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def responder():
        seen = set()
        srv.settimeout(3.0)
        try:
            while len(seen) < 2:
                data, addr = srv.recvfrom(65535)
                assert b"Probe" in data
                srv.sendto(PROBE_MATCH, addr)
                seen.add(len(seen))
        except OSError:
            pass

    th = threading.Thread(target=responder, daemon=True)
    th.start()
    res = discover(timeout=1.0, target=("127.0.0.1", port))
    srv.close()
    assert [c.address for c in res.cameras] == ["192.168.1.64"]  # de-duplicated
    assert res.cameras[0].stream_urls and res.cameras[0].requires_auth


# ---------------------------------------------------------------------------------- misc


def test_logging_never_leaks_credentials():
    assert mask_url("rtsp://admin:s3cret@10.0.0.2:554/stream") == "rtsp://***@10.0.0.2:554/stream"
    register_secret("super-secret-token")
    text = scrub("auth Bearer abc.def.ghi with super-secret-token and password=hunter2 rtsp://u:p@h/x")
    assert "abc.def" not in text and "super-secret-token" not in text and "hunter2" not in text and "u:p@" not in text
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "opening %s", ("rtsp://a:b@cam/1",), None)
    rec.url = "http://user:pw@host/"
    rec.creds = {"password": "pw-plain", "user": "admin"}
    SecretScrubber().filter(rec)
    out = json.loads(JsonFormatter("production").format(rec))
    assert out["msg"] == "opening rtsp://***@cam/1" and out["url"] == "http://***@host/" and out["level"] == "info"
    assert out["service"] == "cctv-edge" and out["env"] == "production" and out["version"]
    assert out["creds"] == {"password": "***", "user": "admin"}


def test_service_logs_go_to_stdout_and_cli_logs_to_stderr(capsys: pytest.CaptureFixture[str]):
    root = logging.getLogger()
    level = root.level
    try:
        setup_logging("INFO", json_output=True, env="production")
        logging.getLogger("edge_agent.test").info("tick", extra={"camera_id": "cam-1"})
        out, err = capsys.readouterr()
        line = json.loads(out.strip().splitlines()[-1])
        assert line["msg"] == "tick" and line["camera_id"] == "cam-1" and line["service"] == "cctv-edge" and "tick" not in err
        setup_logging("INFO", json_output=False)
        logging.getLogger("edge_agent.test").warning("probe slow")
        out, err = capsys.readouterr()
        assert "probe slow" in err and "probe slow" not in out
    finally:
        for h in list(root.handlers):
            if getattr(h, "_edge_handler", False):
                root.removeHandler(h)
        root.setLevel(level)


def test_settings_from_environment(monkeypatch):
    monkeypatch.setenv("EDGE_DEVICE_ID", "box-7")
    monkeypatch.setenv("EDGE_UNIFORM_COLORS", '[{"name": "red", "lower": [170, 80, 40], "upper": [10, 255, 255]}]')
    monkeypatch.setenv("EDGE_TOKEN", "tok")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.device_id == "box-7" and s.uniform_colors[0].name == "red" and s.has_backend
    assert s.transport == "http"  # no NATS URL: the only possible uplink
    assert s.model_path(None, "x.onnx") == Path("models") / "x.onnx"
    assert "tok" in s.secrets()
    with pytest.raises(ValueError):
        Settings(log_level="LOUD", _env_file=None)  # type: ignore[call-arg]
    for name in ("EDGE_LOG_LEVEL", "LOG_LEVEL", "EDGE_ENV"):
        monkeypatch.delenv(name, raising=False)
    assert Settings(_env_file=None).logging_level == "DEBUG"  # type: ignore[call-arg]
    assert Settings(env="production", _env_file=None).logging_level == "INFO"  # type: ignore[call-arg]
    monkeypatch.setenv("LOG_LEVEL", "warn")
    assert Settings(env="production", _env_file=None).logging_level == "WARNING"  # type: ignore[call-arg]
    monkeypatch.setenv("EDGE_LOG_LEVEL", "error")
    assert Settings(_env_file=None).logging_level == "ERROR"  # type: ignore[call-arg]


def test_source_helpers():
    assert fourcc_to_str(cv2.VideoWriter.fourcc(*"H264")) == "h264"
    assert fourcc_to_str(0) is None and fourcc_to_str(-1) is None
    assert file_url_to_path("file:///data/x.mp4").as_posix().endswith("data/x.mp4")


def test_demo_config_geometry():
    cfg = build_demo_config("kemang")
    line = next(z for z in cfg.zones if z.type is ZoneType.ENTRANCE_LINE)
    assert line.in_side == "left" and line.counting_group == "main-door"
    assert any(z.type is ZoneType.DEVICE for z in cfg.zones)
    assert {c.stream_url for c in cfg.cameras} == {"sim://cam_entrance", "sim://cam_bar", "sim://cam_seating"}
    assert all(c.homography for c in cfg.cameras)
    assert build_demo_config("kemang").version == cfg.version  # stable ids
    with pytest.raises(KeyError):
        build_demo_config("nowhere")


def test_simulator_is_deterministic_and_renders_ground_truth():
    w1, w2 = SimWorld(jkt(8), seed=7), SimWorld(jkt(8), seed=7)
    for w in (w1, w2):
        w.advance_to(jkt(8, 5))
    pos1 = sorted((a.aid, round(a.x, 6), round(a.y, 6)) for a in w1.agents.values())
    pos2 = sorted((a.aid, round(a.x, 6), round(a.y, 6)) for a in w2.agents.values())
    assert pos1 == pos2 and len(pos1) > 3
    assert w1.force_anomaly("phone", duration=60) and w1.force_anomaly("crowd_burst", count=6)
    w1.advance_to(jkt(8, 6))
    assert w1.entered >= 1
    img, gt = SceneRenderer("cam_bar", 320).render(w1)
    assert img.shape == (180, 320, 3) and gt["persons"]
    for p in gt["persons"]:
        b = p["box"]
        assert 0 <= b[0] < b[2] <= 1 and 0 <= b[1] < b[3] <= 1 and p["keypoints"].shape == (17, 3)
    assert any(p["employee"] for p in gt["persons"])
    closed = SimWorld(jkt(23), seed=1)
    closed.advance_to(jkt(23, 30))
    assert closed.customers() == []  # store closed: no arrivals
