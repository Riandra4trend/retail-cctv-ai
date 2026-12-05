"""Live view relay (CV-FR-90): edge JPEG frames on core NATS -> browser WebSockets.

* One relay per camera with viewer ref-counting: the first viewer subscribes to
  ``cctv.live.<store>.<camera>`` and starts a renew loop that sends ``live_start`` every 10 s
  (the edge stops publishing when the TTL lapses); the last viewer leaving sends ``live_stop``.
* Binary frame to the browser: ``[uint32 BE N][N bytes LiveFrameMeta JSON][JPEG]``.
* Slow clients only ever get the latest frame (older frames are dropped).
* Status messages carry fixed text and a stable ``code``; what the edge box answered is only logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cctv_contracts.commands import (
    CommandErrorCode,
    CommandReply,
    CommandType,
    LiveStartPayload,
    LiveStopPayload,
)
from cctv_contracts.subjects import LIVE_META_HEADER, live_subject

from app.errors import EdgeError, EdgeTimeout, EdgeUnavailable
from app.messages import (
    EDGE_TIMEOUT,
    EDGE_UNAVAILABLE,
    INTERNAL_ERROR,
    LIVE_EDGE_OFFLINE,
    LIVE_EDGE_TIMEOUT,
    LIVE_INTERNAL_ERROR,
    LIVE_NO_FRAMES,
    edge_failure_message,
)

from .bus import BusMessage, Subscription

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)

NO_FRAME_TIMEOUT = 15.0
STATE_CONNECTING = "connecting"
STATE_LIVE = "live"
STATE_EDGE_OFFLINE = "edge_offline"
STATE_CAMERA_OFFLINE = "camera_offline"
STATE_ERROR = "error"
_LEGACY_OFFLINE_HINTS = ("offline", "no frame", "not running")


def pack_frame(meta_json: bytes, jpeg: bytes) -> bytes:
    return struct.pack(">I", len(meta_json)) + meta_json + jpeg


def unpack_frame(data: bytes) -> tuple[dict[str, Any], bytes]:
    (n,) = struct.unpack(">I", data[:4])
    return json.loads(data[4 : 4 + n]), data[4 + n :]


def status_message(state: str, message: str | None = None, code: str | None = None) -> str:
    return json.dumps({"type": "status", "state": state, "message": message, "code": code})


def refused_state(reply: CommandReply) -> tuple[str, str]:
    """Live state and code for a refused ``live_start``; agents without reply codes are matched on their text."""
    code = reply.code
    if code is None:
        legacy = (reply.error or "").lower()
        offline = any(hint in legacy for hint in _LEGACY_OFFLINE_HINTS)
        code = CommandErrorCode.CAMERA_OFFLINE if offline else CommandErrorCode.INTERNAL_ERROR
    state = STATE_CAMERA_OFFLINE if code == CommandErrorCode.CAMERA_OFFLINE else STATE_ERROR
    return state, str(code)


@dataclass(eq=False)
class LiveViewer:
    camera_id: uuid.UUID
    fps: float | None = None
    width: int | None = None
    frame: bytes | None = None
    statuses: list[str] = field(default_factory=list)
    signal: asyncio.Event = field(default_factory=asyncio.Event)
    frames_sent: int = 0
    frames_dropped: int = 0

    def push_frame(self, data: bytes) -> None:
        if self.frame is not None:
            self.frames_dropped += 1
        self.frame = data
        self.signal.set()

    def push_status(self, text: str) -> None:
        self.statuses.append(text)
        self.signal.set()

    def take(self) -> tuple[list[str], bytes | None]:
        statuses, frame = self.statuses, self.frame
        self.statuses, self.frame = [], None
        self.signal.clear()
        return statuses, frame


@dataclass(eq=False)
class CameraLive:
    store_id: uuid.UUID
    camera_id: uuid.UUID
    viewers: set[LiveViewer] = field(default_factory=set)
    sub: Subscription | None = None
    renew_task: asyncio.Task[None] | None = None
    state: str = STATE_CONNECTING
    message: str | None = None
    code: str | None = None
    last_frame: float = 0.0
    started_ok: float = 0.0

    def settings(self) -> tuple[float, int]:
        fps = max((v.fps for v in self.viewers if v.fps), default=5.0)
        width = max((v.width for v in self.viewers if v.width), default=960)
        return min(max(fps, 0.5), 15.0), min(max(int(width), 160), 1920)


class LiveRelay:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.cameras: dict[uuid.UUID, CameraLive] = {}
        self._lock = asyncio.Lock()

    @property
    def viewer_count(self) -> int:
        return sum(len(c.viewers) for c in self.cameras.values())

    async def join(self, store_id: uuid.UUID, camera_id: uuid.UUID, viewer: LiveViewer) -> None:
        async with self._lock:
            cam = self.cameras.get(camera_id)
            first = cam is None
            if cam is None:
                cam = CameraLive(store_id=store_id, camera_id=camera_id)
                self.cameras[camera_id] = cam
            cam.viewers.add(viewer)
        viewer.push_status(status_message(cam.state, cam.message, cam.code))
        if first:
            try:
                cam.sub = await self.ctx.bus.subscribe(live_subject(store_id, camera_id), self._frame_handler(cam))
            except Exception:
                log.warning("live subscription for camera %s failed", camera_id, exc_info=True)
            cam.renew_task = asyncio.create_task(self._renew_loop(cam), name=f"live-renew-{camera_id}")
        self._gauge()

    async def leave(self, viewer: LiveViewer) -> None:
        async with self._lock:
            cam = self.cameras.get(viewer.camera_id)
            if cam is None:
                return
            cam.viewers.discard(viewer)
            if cam.viewers:
                self._gauge()
                return
            self.cameras.pop(viewer.camera_id, None)
        if cam.renew_task:
            cam.renew_task.cancel()
        if cam.sub is not None:
            try:
                await cam.sub.unsubscribe()
            except Exception:
                log.debug("live unsubscribe failed", exc_info=True)
        await self.ctx.commands.notify(
            cam.store_id, CommandType.LIVE_STOP, LiveStopPayload(camera_id=cam.camera_id).model_dump(mode="json")
        )
        self._gauge()

    async def update_settings(self, viewer: LiveViewer, fps: float | None, width: int | None) -> None:
        if fps is not None:
            viewer.fps = float(fps)
        if width is not None:
            viewer.width = int(width)
        cam = self.cameras.get(viewer.camera_id)
        if cam is not None:
            await self._start(cam)

    def _gauge(self) -> None:
        try:
            from app.metrics import LIVE_VIEWERS

            LIVE_VIEWERS.set(self.viewer_count)
        except Exception:  # pragma: no cover
            pass

    def _set_state(self, cam: CameraLive, state: str, message: str | None = None, code: str | None = None) -> None:
        if cam.state == state and cam.message == message and cam.code == code:
            return
        cam.state, cam.message, cam.code = state, message, code
        text = status_message(state, message, code)
        for v in list(cam.viewers):
            v.push_status(text)

    def _frame_handler(self, cam: CameraLive) -> Any:
        async def handler(msg: BusMessage) -> None:
            meta = msg.headers.get(LIVE_META_HEADER) if msg.headers else None
            if not meta:
                return
            data = pack_frame(meta.encode("utf-8"), msg.data)
            cam.last_frame = time.monotonic()
            if cam.state != STATE_LIVE:
                self._set_state(cam, STATE_LIVE)
            for v in list(cam.viewers):
                v.push_frame(data)

        return handler

    async def _start(self, cam: CameraLive) -> None:
        fps, width = cam.settings()
        payload = LiveStartPayload(
            camera_id=cam.camera_id, max_fps=fps, width=width, ttl_seconds=max(5.0, self.ctx.settings.live_renew_seconds * 2)
        ).model_dump(mode="json")
        try:
            reply = await self.ctx.commands.send(cam.store_id, CommandType.LIVE_START, payload, timeout=5.0)
        except EdgeUnavailable:
            self._set_state(cam, STATE_EDGE_OFFLINE, LIVE_EDGE_OFFLINE, EDGE_UNAVAILABLE)
            return
        except EdgeTimeout:
            self._set_state(cam, STATE_EDGE_OFFLINE, LIVE_EDGE_TIMEOUT, EDGE_TIMEOUT)
            return
        except EdgeError as exc:
            self._set_state(cam, STATE_ERROR, exc.message, exc.code)
            return
        if not reply.ok:
            state, code = refused_state(reply)
            if (cam.state, cam.code) != (state, code):
                log.warning(
                    "live view refused by the edge box",
                    extra={"camera_id": str(cam.camera_id), "edge_code": reply.code, "edge_error": reply.error},
                )
            self._set_state(cam, state, edge_failure_message(code), code)
            return
        now = time.monotonic()
        if not cam.started_ok:
            cam.started_ok = now
        if cam.state in (STATE_EDGE_OFFLINE, STATE_ERROR) and cam.last_frame < now - NO_FRAME_TIMEOUT:
            self._set_state(cam, STATE_CONNECTING)
        if cam.state == STATE_LIVE and cam.last_frame and now - cam.last_frame > NO_FRAME_TIMEOUT:
            self._set_state(cam, STATE_CAMERA_OFFLINE, LIVE_NO_FRAMES, CommandErrorCode.CAMERA_OFFLINE)
        elif cam.state == STATE_CONNECTING and now - cam.started_ok > NO_FRAME_TIMEOUT and not cam.last_frame:
            self._set_state(cam, STATE_CAMERA_OFFLINE, LIVE_NO_FRAMES, CommandErrorCode.CAMERA_OFFLINE)

    async def _renew_loop(self, cam: CameraLive) -> None:
        try:
            while True:
                await self._start(cam)
                await asyncio.sleep(self.ctx.settings.live_renew_seconds)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("live renew loop crashed", extra={"camera_id": str(cam.camera_id)})
            self._set_state(cam, STATE_ERROR, LIVE_INTERNAL_ERROR, INTERNAL_ERROR)

    async def close(self) -> None:
        for cam in list(self.cameras.values()):
            if cam.renew_task:
                cam.renew_task.cancel()
        self.cameras.clear()
