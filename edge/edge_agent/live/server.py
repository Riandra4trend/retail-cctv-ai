"""Local HTTP endpoints on ``EDGE_HTTP_PORT`` (default 8090).

* ``GET /healthz`` – liveness: 200 while the pipeline ticks (or is waiting for its first config),
  503 when the loop has stalled for 30 s.
* ``GET /metrics`` – Prometheus metrics (pipeline fps, inference latency, outbox depth / age /
  drops, uplink, per-camera status, achieved fps and tracks, events opened/closed).
* ``GET /status`` – JSON status of the pipeline, cameras, uplink and config sync.
* ``GET /live/{camera_id}`` – MJPEG stream of the privacy-masked view with a server-drawn overlay
  (zones, boxes, roles, states). Protected by ``EDGE_LOCAL_TOKEN`` (``?token=`` or
  ``Authorization: Bearer``); disabled (404) when no token is configured. Heads are blurred when
  ``live_face_blur`` is on.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from typing import Any
from uuid import UUID

import cv2
import numpy as np
from aiohttp import web
from cctv_contracts.enums import CameraStatus, PersonRole
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Gauge,
    generate_latest,
)

from ..media.blur import blur_boxes

log = logging.getLogger(__name__)

STALL_SECONDS = 30.0
_STATUS_VALUE = {CameraStatus.ONLINE: 1, CameraStatus.DEGRADED: 2, CameraStatus.OFFLINE: 3, CameraStatus.DISABLED: 4, CameraStatus.UNKNOWN: 0}
_ROLE_COLOR = {PersonRole.EMPLOYEE: (80, 200, 60), PersonRole.CUSTOMER: (230, 160, 40), PersonRole.UNKNOWN: (180, 180, 180)}


class EdgeMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        r = self.registry
        self.pipeline_fps = Gauge("edge_pipeline_fps", "Analysed frames per second (all cameras)", registry=r)
        self.ticks = Gauge("edge_pipeline_ticks", "Pipeline ticks since start", registry=r)
        self.errors = Gauge("edge_pipeline_errors", "Pipeline errors since start", registry=r)
        self.fps_scale = Gauge("edge_pipeline_fps_scale", "Load-shedding factor applied to analysis fps", registry=r)
        self.inference_p50 = Gauge("edge_inference_ms_p50", "Detector latency p50 (ms)", registry=r)
        self.inference_p95 = Gauge("edge_inference_ms_p95", "Detector latency p95 (ms)", registry=r)
        self.outbox_depth = Gauge("edge_outbox_depth", "Messages waiting in the outbox", registry=r)
        self.outbox_age = Gauge("edge_outbox_oldest_age_seconds", "Age of the oldest queued message", registry=r)
        self.outbox_dropped = Gauge("edge_outbox_dropped", "Messages dropped (retention / poison)", registry=r)
        self.uplink_online = Gauge("edge_uplink_online", "1 when the uplink accepts messages", registry=r)
        self.camera_status = Gauge("edge_camera_status", "0 unknown, 1 online, 2 degraded, 3 offline, 4 disabled", ["camera_id"], registry=r)
        self.camera_fps = Gauge("edge_camera_analysis_fps", "Achieved analysis fps", ["camera_id"], registry=r)
        self.camera_tracks = Gauge("edge_camera_tracks", "Active tracks", ["camera_id"], registry=r)
        self.events_opened = Gauge("edge_events_opened", "Events opened since start", registry=r)
        self.events_closed = Gauge("edge_events_closed", "Events closed since start", registry=r)
        self.occupancy = Gauge("edge_store_occupancy", "Current store occupancy", registry=r)

    def update(self, runtime: Any, forwarder: Any = None) -> None:
        t = runtime.clock.time()
        health = runtime.build_health(t)
        d = health.device
        self.pipeline_fps.set(d.pipeline_fps or 0.0)
        self.ticks.set(runtime.ticks)
        self.errors.set(runtime.errors)
        self.fps_scale.set(runtime.fps_scale)
        self.inference_p50.set(d.inference_ms_p50 or 0.0)
        self.inference_p95.set(d.inference_ms_p95 or 0.0)
        self.outbox_depth.set(d.outbox_depth)
        self.outbox_age.set(d.outbox_oldest_age_seconds)
        self.outbox_dropped.set(d.outbox_dropped)
        self.uplink_online.set(1.0 if (forwarder is not None and forwarder.online) else 0.0)
        for ch in health.cameras:
            cid = str(ch.camera_id)
            self.camera_status.labels(cid).set(_STATUS_VALUE.get(ch.status, 0))
            self.camera_fps.labels(cid).set(ch.analysis_fps or 0.0)
        for cid, cam in runtime.cameras.items():
            self.camera_tracks.labels(str(cid)).set(len(cam.persons))
        self.events_opened.set(runtime.events.opened)
        self.events_closed.set(runtime.events.closed)
        self.occupancy.set(runtime.occupancy.occupancy)


def draw_overlay(image: np.ndarray, cam: Any, latest: Any, blur: bool) -> np.ndarray:
    img = image.copy()
    h, w = img.shape[:2]
    if blur and latest.heads:
        blur_boxes(img, latest.heads)
    for z in cam.zone_engine.zones:
        pts = (np.asarray(z.points) * [w, h]).astype(np.int32)
        cv2.polylines(img, [pts], True, (200, 200, 60), max(1, w // 640))
        cv2.putText(img, z.name, tuple(int(v) for v in pts[0]), cv2.FONT_HERSHEY_SIMPLEX, max(0.4, w / 2000), (200, 200, 60), 1, cv2.LINE_AA)
    for lc in cam.lines.values():
        a = (int(lc.a[0] * w), int(lc.a[1] * h))
        b = (int(lc.b[0] * w), int(lc.b[1] * h))
        cv2.line(img, a, b, (60, 160, 255), max(2, w // 480))
    for o in latest.overlay:
        x1, y1, x2, y2 = o["box"]
        color = (0, 0, 255) if o["phone"] or o["outside"] else _ROLE_COLOR.get(o["role"], (180, 180, 180))
        cv2.rectangle(img, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), color, max(1, w // 640))
        label = f"{o['track_id'].split(':')[-1]} {o['role'].value[:3]} {o['state'].value}"
        cv2.putText(img, label, (int(x1 * w), max(12, int(y1 * h) - 4)), cv2.FONT_HERSHEY_SIMPLEX, max(0.4, w / 2200), color, 1, cv2.LINE_AA)
    return img


def create_app(runtime: Any, *, forwarder: Any = None, config_sync: Any = None, local_token: str | None = None) -> web.Application:
    metrics = EdgeMetrics()
    app = web.Application()

    async def healthz(_req: web.Request) -> web.Response:
        last = runtime.last_tick_wall
        if runtime.config is None:
            return web.json_response({"status": "waiting_for_config"})
        if last is None or time.monotonic() - last > STALL_SECONDS:
            return web.json_response({"status": "stalled", "ticks": runtime.ticks}, status=503)
        return web.json_response({"status": "ok", "ticks": runtime.ticks})

    async def metrics_handler(_req: web.Request) -> web.Response:
        try:
            metrics.update(runtime, forwarder)
        except Exception as exc:  # metrics must never break the scrape
            log.debug("metrics update failed: %s", exc)
        return web.Response(body=generate_latest(metrics.registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    async def status(_req: web.Request) -> web.Response:
        data = runtime.status()
        if forwarder is not None:
            data["uplink"] = forwarder.stats()
        if config_sync is not None:
            data["config_sync"] = {
                "etag": config_sync.etag,
                "config_error": config_sync.config_error,
                "auth_error": config_sync.auth_error,
                "last_success": config_sync.last_success,
            }
        return web.json_response(data)

    def _authorized(req: web.Request) -> bool:
        if not local_token:
            return False
        supplied = req.query.get("token") or ""
        auth = req.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        return hmac.compare_digest(supplied.encode(), local_token.encode())

    async def live(req: web.Request) -> web.StreamResponse:
        if not local_token:
            raise web.HTTPNotFound(text="local live view is disabled (set EDGE_LOCAL_TOKEN)")
        if not _authorized(req):
            raise web.HTTPUnauthorized(text="missing or wrong token")
        try:
            camera_id = UUID(req.match_info["camera_id"])
        except ValueError as exc:
            raise web.HTTPBadRequest(text="invalid camera id") from exc
        cam = runtime.cameras.get(camera_id)
        if cam is None:
            raise web.HTTPNotFound(text="unknown camera")
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame", "Cache-Control": "no-store"})
        await resp.prepare(req)
        last_seq = -1
        try:
            while True:
                s = runtime.edge_settings
                latest = cam.latest
                if latest is not None and latest.seq != last_seq:
                    last_seq = latest.seq
                    img = await asyncio.to_thread(draw_overlay, latest.image, cam, latest, s.live_face_blur)
                    if img.shape[1] > s.live_width:
                        img = cv2.resize(img, (s.live_width, int(img.shape[0] * s.live_width / img.shape[1])), interpolation=cv2.INTER_AREA)
                    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                    if ok:
                        data = buf.tobytes()
                        await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                await asyncio.sleep(1.0 / max(0.5, s.live_max_fps))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    app.router.add_get("/healthz", healthz)
    app.router.add_get("/metrics", metrics_handler)
    app.router.add_get("/status", status)
    app.router.add_get("/live/{camera_id}", live)
    return app


async def start_server(app: web.Application, port: int, host: str = "0.0.0.0") -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    log.info("local HTTP server listening", extra={"port": port})
    return runner
