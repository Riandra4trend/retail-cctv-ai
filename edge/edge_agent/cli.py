"""Command line entry points: ``python -m edge_agent <command>``.

* ``run`` – production agent (config sync, pipeline, outbox forwarder, commands, local HTTP).
* ``simulate`` – the full pipeline on the demo café with a simulated clock; every outgoing message
  is written as JSON lines and a summary is printed at the end. No backend needed.
* ``probe <url>`` – open a stream and report resolution / fps / codec.
* ``discover`` – ONVIF WS-Discovery on the local network.
* ``benchmark`` – sizing benchmark (week-2 benchmark of the PRD) with the configured detector.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
import time
from datetime import datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any

from cctv_contracts.config import EdgeConfig, EdgeSettings
from cctv_contracts.schedule import get_zone

from . import __version__
from .clock import AcceleratedClock, Clock, ManualClock, SystemClock
from .logging import register_secret, setup_logging
from .settings import Settings, load_settings

log = logging.getLogger("edge_agent")


def _out(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------------------------


def _initial_config(settings: Settings, sync: Any) -> EdgeConfig | None:
    if sync is not None:
        cfg = sync.load_cache()
        if cfg is not None:
            return cfg
    if settings.config_file:
        try:
            cfg = EdgeConfig.model_validate_json(Path(settings.config_file).read_bytes())
            return cfg if cfg.version else cfg.with_version()
        except (OSError, ValueError) as exc:
            log.error("cannot load EDGE_CONFIG_FILE %s: %s", settings.config_file, exc)
    if settings.demo_store and sync is None:
        from .demo_config import build_demo_config

        return build_demo_config(settings.demo_store)
    return None


async def run_agent(settings: Settings, stop: asyncio.Event | None = None) -> int:
    """The production agent. ``stop`` (tests) ends it like SIGTERM does."""
    from .commands import CommandHandler
    from .config_sync import ConfigSync
    from .live.server import create_app, start_server
    from .outbox.forwarder import Forwarder
    from .outbox.store import Outbox
    from .outbox.transport import (
        HttpTransport,
        NatsConnection,
        NatsTransport,
        NullTransport,
    )
    from .runtime import Runtime
    from .sink import OutboxSink

    loop = asyncio.get_running_loop()
    stop = stop or asyncio.Event()
    clock: Clock = SystemClock()
    if settings.sim_speed not in (0.0, 1.0):
        log.warning("EDGE_SIM_SPEED=%s: the agent runs on an accelerated clock (timestamps are simulated)", settings.sim_speed)
        clock = AcceleratedClock(time.time(), settings.sim_speed)
    data_dir = Path(settings.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    outbox = Outbox(data_dir / "outbox.db", clock=clock.time)
    token = settings.secret("token")
    http = HttpTransport(settings.backend_url, token) if token else None
    nats_conn = None
    if settings.nats_url:
        nats_conn = NatsConnection(
            settings.nats_url,
            name=f"edge-{settings.device_id}",
            user=settings.nats_user,
            password=settings.secret("nats_password"),
            token=settings.secret("nats_token"),
            creds=settings.nats_creds,
        )
    if settings.transport == "nats" and nats_conn is not None:
        transport: Any = NatsTransport(nats_conn, http)
    elif http is not None:
        transport = http
    else:
        transport = NullTransport()

    sync = ConfigSync(backend_url=settings.backend_url, token=token, data_dir=data_dir, poll_seconds=settings.config_poll_seconds) if token else None
    eph_queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=200)

    def on_ephemeral(msg: Any) -> None:
        def put() -> None:
            if not eph_queue.full():
                eph_queue.put_nowait(msg)

        loop.call_soon_threadsafe(put)

    forwarder = Forwarder(outbox, transport, store_id="unknown", clock=clock.time)
    sink = OutboxSink(outbox, "unknown", ephemeral=on_ephemeral, wake=lambda: loop.call_soon_threadsafe(forwarder.wake))
    runtime = Runtime(
        settings,
        clock,
        sink,
        outbox_stats=lambda: (outbox.depth(), outbox.oldest_age(clock.time()), outbox.dropped),
        config_error=(lambda: sync.config_error) if sync else None,
    )
    if nats_conn is not None:
        def live_publisher(subject: str, payload: bytes, headers: dict[str, str]) -> None:
            asyncio.run_coroutine_threadsafe(
                NatsTransport(nats_conn).publish_live(subject, payload, headers), loop
            )

        runtime.live.publisher = live_publisher
    handler = CommandHandler(runtime, config_sync=sync)
    subscribed: dict[str, Any] = {}

    async def subscribe_commands() -> None:
        if nats_conn is None or runtime.config is None or not nats_conn.connected:
            return
        sid = str(runtime.config.store.id)
        old = subscribed.pop("sub", None)
        if old is not None:
            try:
                await old.unsubscribe()
            except Exception:
                log.debug("unsubscribing the old command subject failed", exc_info=True)
        subscribed["sub"] = await handler.subscribe(nats_conn, sid)
        subscribed["store"] = sid

    def set_store(cfg: EdgeConfig) -> None:
        sid = str(cfg.store.id)
        sink.store_id = sid
        forwarder.store_id = sid

    async def on_config(cfg: EdgeConfig) -> None:
        set_store(cfg)
        await asyncio.wrap_future(runtime.submit(lambda: runtime.apply_config(cfg)))
        if subscribed.get("store") != str(cfg.store.id):
            await subscribe_commands()

    cfg0 = _initial_config(settings, sync)
    if cfg0 is not None:
        set_store(cfg0)
        runtime.apply_config(cfg0)
    elif sync is None:
        log.error("no configuration: set EDGE_TOKEN (backend), EDGE_CONFIG_FILE or EDGE_DEMO_STORE")
        return 2
    if sync is not None:
        sync.on_config = on_config
    if nats_conn is not None:
        nats_conn.on_connect(subscribe_commands)

    def request_stop() -> None:
        if not stop.is_set():
            log.info("shutdown requested")
            stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError, ValueError):
            pass  # Windows: KeyboardInterrupt / CancelledError path below

    runner = None
    if settings.http_port:
        try:
            runner = await start_server(create_app(runtime, forwarder=forwarder, config_sync=sync, local_token=settings.secret("local_token")), settings.http_port)
        except OSError as exc:
            log.error("local HTTP server could not start on port %s: %s", settings.http_port, exc)

    async def drain_ephemeral() -> None:
        while not stop.is_set():
            try:
                msg = await asyncio.wait_for(eph_queue.get(), 1.0)
            except TimeoutError:
                continue
            try:
                await forwarder.publish_ephemeral(msg)
            except Exception as exc:
                log.debug("ephemeral publish failed: %s", exc)

    if nats_conn is not None:
        await nats_conn.start()
    tasks = [
        asyncio.create_task(runtime.run(stop), name="pipeline"),
        asyncio.create_task(forwarder.run(stop), name="forwarder"),
        asyncio.create_task(drain_ephemeral(), name="ephemeral"),
    ]
    if sync is not None:
        tasks.append(asyncio.create_task(sync.run(stop), name="config-sync"))
    log.info("edge agent started", extra={"version": __version__, "device_id": settings.device_id, "transport": transport.name})
    try:
        await stop.wait()
    except asyncio.CancelledError:
        stop.set()
    finally:
        stop.set()
        pipeline = tasks[0]
        try:
            await asyncio.wait_for(asyncio.shield(pipeline), 30.0)
        except (TimeoutError, asyncio.CancelledError, Exception):
            log.debug("pipeline did not stop within 30 s", exc_info=True)
        # Give the forwarder a moment to push the final flush.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and outbox.depth() > 0 and forwarder.online:
            try:
                if await forwarder.step() == 0:
                    break
            except Exception:
                break
        for tk in tasks[1:]:
            tk.cancel()
        await asyncio.gather(*tasks[1:], return_exceptions=True)
        if runner is not None:
            await runner.cleanup()
        if sync is not None:
            await sync.close()
        await transport.close()
        if nats_conn is not None:
            await nats_conn.close()
        outbox.close()
        log.info("edge agent stopped")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings()
    setup_logging(settings.log_level, json_output=True)
    register_secret(*settings.secrets())
    try:
        return asyncio.run(run_agent(settings))
    except KeyboardInterrupt:
        return 0


# ---------------------------------------------------------------------------------------------
# simulate
# ---------------------------------------------------------------------------------------------


def _parse_start(value: str | None, tz: str) -> float:
    zone = get_zone(tz)
    if not value:
        today = datetime.now(zone).date()
        return datetime.combine(today, dtime(8, 0), tzinfo=zone).timestamp()
    try:
        if len(value) <= 5 and ":" in value:
            hh, mm = value.split(":")
            today = datetime.now(zone).date()
            return datetime.combine(today, dtime(int(hh), int(mm)), tzinfo=zone).timestamp()
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        return dt.timestamp()
    except ValueError as exc:
        raise SystemExit(f"invalid --start {value!r}: use HH:MM or an ISO date-time") from exc


def anomaly_schedule(duration: float) -> list[tuple[float, str, dict[str, Any]]]:
    """When the forced anomalies happen (seconds after the start), scaled to short runs.

    Employee anomalies start only after employees were assigned to their work zone
    (``employee_assignment_seconds`` = 60 s by default): an unassigned employee never raises
    outside-zone alerts, and shift-scheduled employee rules need the assignment.
    """
    k = min(1.0, duration / 1800.0)
    return [
        (max(75.0, 60.0 * k + 30.0), "phone", {"duration": max(200.0, 330.0 * k)}),
        (max(100.0, 90.0 * k + 30.0), "leave_zone", {"duration": max(330.0, 480.0 * k)}),
        (max(110.0, 200.0 * k + 30.0), "customer_staff_area", {"duration": 30.0}),
        (max(150.0, 600.0 * k + 60.0), "crowd_burst", {"count": 32}),
    ]


def run_simulation(
    *,
    minutes: float,
    store: str = "kemang",
    out: Path | None = None,
    speed: float = 0.0,
    start: float | None = None,
    fps: float = 5.0,
    width: int = 640,
    seed: int = 42,
    traffic: float = 1.0,
    anomaly_rate: float = 1.0,
    force_anomalies: bool = False,
    data_dir: Path | None = None,
    sink: Any = None,
    settings_overrides: dict[str, Any] | None = None,
    edge_settings: EdgeSettings | None = None,
    inline_media: bool = False,
    on_tick: Any = None,
) -> tuple[Any, Any]:
    """Run the full pipeline on the demo scene. Returns ``(runtime, sink)``."""
    from .demo_config import build_demo_config
    from .runtime import Runtime
    from .sink import JsonlSink

    cfg = build_demo_config(store, analysis_fps=fps, settings=edge_settings)
    t0 = start if start is not None else _parse_start(None, cfg.store.timezone)
    clock = ManualClock(t0)
    overrides: dict[str, Any] = {
        "detector": "sim",
        "pose": "sim",
        "role": "color",
        "sim_seed": seed,
        "sim_traffic": traffic,
        "sim_anomaly_rate": anomaly_rate,
        "sim_render_width": width,
        "data_dir": data_dir or Path("data") / "simulate",
        "transport": "http",
        "token": None,
        "activity_model": None,
        "reid_model": None,
        "face_model": None,
    }
    overrides.update(settings_overrides or {})
    settings = Settings(**overrides)
    sink = sink if sink is not None else JsonlSink(out)
    runtime = Runtime(settings, clock, sink, inline_media=inline_media, system_monitor=False)
    runtime.apply_config(cfg)
    duration = minutes * 60.0
    schedule = anomaly_schedule(duration) if force_anomalies else []
    interval = runtime.tick_interval()
    wall0 = time.perf_counter()
    end = t0 + duration
    while clock.time() < end:
        t = clock.time()
        while schedule and t - t0 >= schedule[0][0]:
            _when, kind, kw = schedule.pop(0)
            ok = runtime.sim_world.force_anomaly(kind, **kw) if runtime.sim_world is not None else False
            log.info("forced anomaly %s: %s", kind, "started" if ok else "no eligible person")
        runtime.tick(t)
        if on_tick is not None:
            on_tick(runtime, t)
        clock.advance(interval)
        if speed > 0:
            ahead = (clock.time() - t0) / speed - (time.perf_counter() - wall0)
            if ahead > 0:
                time.sleep(ahead)
    runtime.shutdown("simulation_end")
    return runtime, sink


def cmd_simulate(args: argparse.Namespace) -> int:
    setup_logging(args.log_level, json_output=False)
    edge_settings = EdgeSettings(p1_activity_states=args.p1, reid_enabled=args.reid, bottleneck_detection=args.bottleneck)
    out = Path(args.out) if args.out else None
    wall0 = time.perf_counter()
    runtime, sink = run_simulation(
        minutes=args.minutes,
        store=args.store,
        out=out,
        speed=args.speed,
        start=_parse_start(args.start, "Asia/Jakarta") if args.start else None,
        fps=args.fps,
        width=args.width,
        seed=args.seed,
        traffic=args.traffic,
        anomaly_rate=args.anomaly_rate,
        force_anomalies=args.force_anomalies,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        edge_settings=edge_settings,
    )
    sink.close()
    wall = time.perf_counter() - wall0
    world = runtime.sim_world
    lines = [
        "",
        f"Simulated {args.minutes:g} min of {args.store} in {wall:.1f} s wall time ({args.minutes * 60 / max(wall, 1e-6):.0f}x real time)",
        "",
        f"{'message kind':<16}{'count':>8}",
        "-" * 24,
    ]
    for kind, n in sorted(sink.counts.items()):
        lines.append(f"{kind:<16}{n:>8}")
    lines += ["", f"{'events opened by type':<28}{'count':>8}", "-" * 36]
    for typ, n in sorted(sink.events_by_type.items()):
        lines.append(f"{typ:<28}{n:>8}")
    if not sink.events_by_type:
        lines.append("(none)")
    lines += ["", f"{'crossings':<28}{'count':>8}", "-" * 36]
    for key, n in sorted(sink.crossings.items()):
        lines.append(f"{key:<28}{n:>8}")
    if world is not None:
        lines += ["", f"ground truth: {world.entered} entered / {world.exited} exited, {world.inside_count()} inside at the end"]
    lines.append(f"store occupancy at the end: {runtime.occupancy.occupancy} (peak {runtime.occupancy.peak})")
    if out is not None:
        lines.append(f"messages written to {out}")
    _out("\n".join(lines))
    return 0


# ---------------------------------------------------------------------------------------------
# probe / discover / benchmark
# ---------------------------------------------------------------------------------------------


def cmd_probe(args: argparse.Namespace) -> int:
    from .ingest.probe import probe_stream

    setup_logging("WARNING", json_output=False)
    res = probe_stream(args.url, timeout=args.timeout)
    data = res.model_dump(mode="json")
    if args.snapshot and res.snapshot_jpeg_b64:
        import base64

        Path(args.snapshot).write_bytes(base64.b64decode(res.snapshot_jpeg_b64))
        data["snapshot_jpeg_b64"] = f"<written to {args.snapshot}>"
    elif data.get("snapshot_jpeg_b64"):
        data["snapshot_jpeg_b64"] = f"<{len(data['snapshot_jpeg_b64'])} base64 chars>"
    _out(json.dumps(data, indent=2))
    return 0 if res.ok else 1


def cmd_discover(args: argparse.Namespace) -> int:
    from .ingest.onvif import discover

    setup_logging("WARNING", json_output=False)
    res = discover(args.timeout, args.username, args.password)
    _out(json.dumps(res.model_dump(mode="json"), indent=2))
    return 0


def benchmark_config(cameras: int, fps: float, source: str | None) -> EdgeConfig:
    from .demo_config import build_demo_config, demo_id

    base = build_demo_config("kemang", analysis_fps=fps, privacy_mask=False, rule_keys=("employee_phone_use", "store_occupancy_high"))
    data = json.loads(base.model_dump_json())
    cams = data["cameras"]
    zones = data["zones"]
    new_cams = []
    new_zones = []
    for i in range(cameras):
        src = cams[i % len(cams)]
        c = dict(src)
        c["id"] = str(demo_id("bench-camera", str(i)))
        c["name"] = f"BENCH-{i + 1:02d}"
        c["overlaps_with"] = []
        if source:
            c["stream_url"] = source
            c["homography"] = None
        new_cams.append(c)
        for z in zones:
            if z["camera_id"] == src["id"]:
                nz = dict(z)
                nz["id"] = str(demo_id("bench-zone", str(i), z["id"]))
                nz["camera_id"] = c["id"]
                new_zones.append(nz)
    data["cameras"] = new_cams
    data["zones"] = new_zones
    data["shifts"] = []
    return EdgeConfig.model_validate(data).with_version()


def cmd_benchmark(args: argparse.Namespace) -> int:
    from .runtime import Runtime
    from .sink import MemorySink

    settings = load_settings(data_dir=Path(args.data_dir) if args.data_dir else Path("data") / "benchmark", token=None)
    setup_logging("WARNING", json_output=False)
    cfg = benchmark_config(args.cameras, args.fps, args.source)
    clock = SystemClock()

    class _CountingSink(MemorySink):
        def emit(self, msg: Any) -> None:  # keep memory flat during long runs
            pass

    runtime = Runtime(settings, clock, _CountingSink(), system_monitor=True)
    gpu_samples: list[float] = []
    runtime.apply_config(cfg)
    t_end = time.time() + args.seconds
    frames = 0
    ticks = 0
    max_tick = 0.0
    wall0 = time.perf_counter()
    while time.time() < t_end:
        start = time.time()
        stats = runtime.tick(start)
        frames += stats.frames
        ticks += 1
        max_tick = max(max_tick, stats.duration)
        if runtime.system is not None and ticks % 50 == 0:
            g = runtime.system.sample().gpu_util_pct
            if g is not None:
                gpu_samples.append(g)
        delay = start + runtime.tick_interval() - time.time()
        if delay > 0:
            time.sleep(delay)
    wall = time.perf_counter() - wall0
    p50, p95 = runtime.detector.percentiles()
    expected = args.cameras * args.fps * wall
    result = {
        "detector": runtime.detector.name,
        "cameras": args.cameras,
        "fps": args.fps,
        "seconds": round(wall, 1),
        "frames_analysed": frames,
        "achieved_fps_total": round(frames / wall, 2),
        "achieved_fps_per_camera": round(frames / wall / max(1, args.cameras), 2),
        "dropped_frames": max(0, int(round(expected - frames))),
        "dropped_pct": round(100.0 * max(0.0, expected - frames) / max(expected, 1.0), 1),
        "inference_ms_p50": None if p50 is None else round(p50, 1),
        "inference_ms_p95": None if p95 is None else round(p95, 1),
        "max_tick_ms": round(max_tick * 1000.0, 1),
        "load_shedding_scale": round(runtime.fps_scale, 2),
        "gpu_util_pct": round(sum(gpu_samples) / len(gpu_samples), 1) if gpu_samples else None,
    }
    runtime.shutdown("benchmark_end")
    if args.json:
        _out(json.dumps(result, separators=(",", ":")))  # one JSON object on the last line
    else:
        width = max(len(k) for k in result)
        _out("\n".join(f"{k:<{width}}  {v}" for k, v in result.items()))
    return 0


# ---------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="edge_agent", description="Retail/Cafe CCTV AI edge agent")
    p.add_argument("--version", action="version", version=f"edge-agent {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("run", help="run the edge agent (production)").set_defaults(func=cmd_run)

    s = sub.add_parser("simulate", help="run the full pipeline on the simulated demo café")
    s.add_argument("--minutes", type=float, default=30.0)
    s.add_argument("--speed", type=float, default=0.0, help="simulated seconds per wall second (0 = as fast as possible)")
    s.add_argument("--store", default="kemang")
    s.add_argument("--out", default="sim.jsonl")
    s.add_argument("--start", default=None, help="local start time HH:MM or ISO date-time (default today 08:00)")
    s.add_argument("--fps", type=float, default=5.0)
    s.add_argument("--width", type=int, default=640, help="render width of the simulated cameras")
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--traffic", type=float, default=1.0)
    s.add_argument("--anomaly-rate", type=float, default=1.0)
    s.add_argument("--force-anomalies", action="store_true")
    s.add_argument("--p1", action="store_true", help="enable P1 activity states")
    s.add_argument("--reid", action="store_true", help="enable cross-camera re-ID")
    s.add_argument("--bottleneck", action="store_true", help="enable bottleneck detection")
    s.add_argument("--data-dir", default=None)
    s.add_argument("--log-level", default="WARNING")
    s.set_defaults(func=cmd_simulate)

    pr = sub.add_parser("probe", help="probe a camera stream URL")
    pr.add_argument("url")
    pr.add_argument("--timeout", type=float, default=8.0)
    pr.add_argument("--snapshot", default=None, help="write the snapshot JPEG to this file")
    pr.set_defaults(func=cmd_probe)

    d = sub.add_parser("discover", help="ONVIF WS-Discovery on the local network")
    d.add_argument("--timeout", type=float, default=4.0)
    d.add_argument("--username", default=None)
    d.add_argument("--password", default=None)
    d.set_defaults(func=cmd_discover)

    b = sub.add_parser("benchmark", help="sizing benchmark with the configured detector")
    b.add_argument("--cameras", type=int, default=16)
    b.add_argument("--fps", type=float, default=5.0)
    b.add_argument("--seconds", type=float, default=60.0)
    b.add_argument("--source", default=None, help="stream/file URL for every camera (default: simulated cameras)")
    b.add_argument("--data-dir", default=None)
    b.add_argument("--json", action="store_true", help="print one JSON object on the last stdout line")
    b.set_defaults(func=cmd_benchmark)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


__all__ = ["anomaly_schedule", "benchmark_config", "main", "run_simulation"]
