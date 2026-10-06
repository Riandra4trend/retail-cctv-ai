"""Production entry point and local HTTP endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from cctv_contracts.messages import parse_message

from edge_agent.cli import anomaly_schedule, benchmark_config, build_parser, main, run_agent
from edge_agent.clock import ManualClock
from edge_agent.demo_config import build_demo_config
from edge_agent.live.server import create_app
from edge_agent.outbox.store import Outbox
from edge_agent.runtime import Runtime
from edge_agent.settings import Settings
from edge_agent.sink import MemorySink
from tests.conftest import jkt


@pytest.fixture
def stepped(settings: Settings):
    clock = ManualClock(jkt(10, 0))
    rt = Runtime(settings, clock, MemorySink(), inline_media=True, system_monitor=False)
    rt.apply_config(build_demo_config("kemang", analysis_fps=2.0))
    for _ in range(10):
        rt.tick()
        clock.advance(0.5)
    yield rt
    rt.shutdown()


async def test_local_endpoints(stepped: Runtime):
    app = create_app(stepped, local_token="lan-secret")
    async with TestClient(TestServer(app)) as client:
        r = await client.get("/healthz")
        assert r.status == 200 and (await r.json())["status"] == "ok"
        m = await client.get("/metrics")
        text = await m.text()
        assert "edge_pipeline_fps" in text and "edge_camera_status" in text and "edge_outbox_depth" in text
        st = await (await client.get("/status")).json()
        assert st["config_version"] == stepped.config.version and len(st["cameras"]) == 3
        cam = next(iter(stepped.cameras))
        assert (await client.get(f"/live/{cam}")).status == 401
        assert (await client.get(f"/live/{cam}?token=wrong")).status == 401
        assert (await client.get("/live/not-a-uuid?token=lan-secret")).status == 400
        resp = await client.get(f"/live/{cam}?token=lan-secret")
        assert resp.status == 200 and resp.headers["Content-Type"].startswith("multipart/x-mixed-replace")
        chunk = await resp.content.read(4096)
        assert b"--frame" in chunk and b"image/jpeg" in chunk
        resp.close()


async def test_live_mjpeg_disabled_without_token(stepped: Runtime):
    async with TestClient(TestServer(create_app(stepped, local_token=None))) as client:
        cam = next(iter(stepped.cameras))
        assert (await client.get(f"/live/{cam}?token=x")).status == 404


async def test_run_agent_offline_demo_buffers_in_the_outbox(tmp_path: Path):
    settings = Settings(
        demo_store="kemang",
        data_dir=tmp_path,
        http_port=0,
        sim_render_width=320,
        token=None,
        nats_url=None,
        _env_file=None,  # type: ignore[call-arg]
    )
    stop = asyncio.Event()
    task = asyncio.create_task(run_agent(settings, stop))
    await asyncio.sleep(4.0)
    stop.set()
    assert await asyncio.wait_for(task, 60) == 0
    ob = Outbox(tmp_path / "outbox.db")
    kinds = ob.depth_by_kind()
    assert kinds.get("health", 0) >= 1  # no uplink configured: everything stays buffered
    for item in ob.next_batch(100):
        parse_message(item.payload)


def test_cli_parser_and_helpers():
    p = build_parser()
    a = p.parse_args(["simulate", "--minutes", "5", "--force-anomalies"])
    assert a.minutes == 5 and a.force_anomalies and a.fps == 5.0
    b = p.parse_args(["benchmark", "--cameras", "4", "--json"])
    assert b.json and b.cameras == 4
    sched = anomaly_schedule(1800)
    assert [k for _t, k, _kw in sched] == ["phone", "leave_zone", "customer_staff_area", "crowd_burst"]
    assert all(kw.get("duration", 300) >= 200 for _t, k, kw in sched if k in ("phone", "leave_zone"))
    cfg = benchmark_config(5, 5.0, None)
    assert len(cfg.cameras) == 5 and len({c.id for c in cfg.cameras}) == 5
    assert json.loads(cfg.model_dump_json())["cameras"][4]["name"] == "BENCH-05"


def test_benchmark_json_is_one_object_on_the_last_stdout_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        rc = main(["benchmark", "--cameras", "2", "--fps", "2", "--seconds", "2", "--json", "--data-dir", str(tmp_path)])
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    assert rc == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    keys = {"achieved_fps_per_camera", "inference_ms_p50", "inference_ms_p95", "dropped_frames", "gpu_util_pct"}
    assert keys | {"cameras", "fps", "seconds", "detector"} <= out.keys()
    assert out["cameras"] == 2 and out["fps"] == 2.0 and out["detector"] == "sim"
    assert out["achieved_fps_per_camera"] > 0 and out["dropped_frames"] >= 0
