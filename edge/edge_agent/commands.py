"""Cloud -> edge commands over NATS request/reply (``cctv.cmd.<store_id>``).

Every request is an :class:`~cctv_contracts.commands.EdgeCommand`; every reply is a
:class:`~cctv_contracts.commands.CommandReply`. The edge never leaves a request unanswered: a failure
is ``ok=false`` with a stable :class:`~cctv_contracts.commands.CommandErrorCode` in ``code`` and a
short, scrubbed technical ``error`` for the cloud's logs. Exception messages stay in the local log.

* ``ping`` – identity, version, uptime and config version.
* ``config_changed`` – triggers an immediate config refresh.
* ``live_start`` / ``live_stop`` – start or renew (TTL) / stop live frames for a camera; at most
  ``EDGE_LIVE_MAX_CAMERAS`` (8) cameras at a time; sessions expire unless renewed.
* ``discover_onvif`` – WS-Discovery on the store LAN.
* ``probe_camera`` – open a stream URL and report resolution / fps / codec / snapshot.
* ``snapshot`` – the latest privacy-masked frame (unmasked only with ``apply_masks=false``); fails
  when the camera produced no frame in the last 10 s.
* ``label_correction`` – a manager's employee/customer correction; reply ``{applied: bool}``.
* ``reset_camera_reference`` – accept the current view as the new reference after a "moved" alert.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from typing import Any
from uuid import UUID

import cv2
from cctv_contracts.commands import (
    CameraRefPayload,
    CommandErrorCode,
    CommandReply,
    CommandType,
    ConfigChangedPayload,
    DiscoverPayload,
    EdgeCommand,
    LabelCorrectionPayload,
    LiveStartPayload,
    LiveStopPayload,
    ProbeCameraPayload,
    SnapshotPayload,
    SnapshotResult,
)
from cctv_contracts.subjects import command_subject
from pydantic import ValidationError

from . import __version__
from .clock import to_datetime
from .ingest.onvif import discover
from .ingest.probe import probe_stream
from .logging import scrub

log = logging.getLogger(__name__)

SNAPSHOT_MAX_AGE = 10.0
CALL_TIMEOUT = 5.0
NO_REQUEST_ID = UUID(int=0)
MAX_ERROR_CHARS = 300


def _validation_message(exc: ValidationError) -> str:
    errs = exc.errors()
    first = errs[0] if errs else {}
    loc = ".".join(str(p) for p in first.get("loc", ()))
    msg = first.get("msg", "invalid payload")
    return f"invalid payload: {loc + ': ' if loc else ''}{msg}"


def failure(request_id: UUID, code: CommandErrorCode, detail: str) -> CommandReply:
    return CommandReply(request_id=request_id, ok=False, code=code, error=scrub(detail)[:MAX_ERROR_CHARS])


class CommandHandler:
    def __init__(
        self,
        runtime: Any,
        *,
        config_sync: Any = None,
        discover_fn: Any = discover,
        probe_fn: Any = probe_stream,
    ) -> None:
        self.runtime = runtime
        self.config_sync = config_sync
        self.discover_fn = discover_fn
        self.probe_fn = probe_fn
        self._started = time.monotonic()

    # ------------------------------------------------------------------ entry points

    async def handle_raw(self, data: bytes | str) -> bytes:
        try:
            raw = json.loads(data)
        except (ValueError, TypeError):
            return failure(NO_REQUEST_ID, CommandErrorCode.INVALID_JSON, "request is not valid JSON").model_dump_json().encode()
        rid = NO_REQUEST_ID
        if isinstance(raw, dict) and raw.get("request_id"):
            try:
                rid = UUID(str(raw["request_id"]))
            except ValueError:
                pass
        try:
            cmd = EdgeCommand.model_validate(raw)
        except ValidationError as exc:
            return failure(rid, CommandErrorCode.INVALID_PAYLOAD, _validation_message(exc)).model_dump_json().encode()
        reply = await self.handle(cmd)
        return reply.model_dump_json().encode()

    async def subscribe(self, conn: Any, store_id: UUID | str) -> Any:
        """Subscribe on the command subject; called after every NATS (re)connect."""
        subject = command_subject(store_id)

        async def on_msg(msg: Any) -> None:
            try:
                reply = await self.handle_raw(msg.data)
            except Exception:
                log.exception("command handling crashed")
                reply = failure(NO_REQUEST_ID, CommandErrorCode.INTERNAL_ERROR, "command handling crashed").model_dump_json().encode()
            if msg.reply:
                try:
                    await msg.respond(reply)
                except Exception as exc:
                    log.warning("could not send command reply: %s", exc)

        sub = await conn.nc.subscribe(subject, cb=on_msg)
        log.info("listening for commands", extra={"subject": subject})
        return sub

    async def handle(self, cmd: EdgeCommand) -> CommandReply:
        handler = {
            CommandType.PING: self._ping,
            CommandType.CONFIG_CHANGED: self._config_changed,
            CommandType.LIVE_START: self._live_start,
            CommandType.LIVE_STOP: self._live_stop,
            CommandType.DISCOVER_ONVIF: self._discover,
            CommandType.PROBE_CAMERA: self._probe,
            CommandType.SNAPSHOT: self._snapshot,
            CommandType.LABEL_CORRECTION: self._label,
            CommandType.RESET_CAMERA_REFERENCE: self._reset_reference,
        }.get(cmd.type)
        if handler is None:
            return failure(cmd.request_id, CommandErrorCode.UNSUPPORTED_COMMAND, f"unsupported command {cmd.type}")
        try:
            data = await handler(cmd.payload)
            return CommandReply(request_id=cmd.request_id, ok=True, data=data)
        except ValidationError as exc:
            return failure(cmd.request_id, CommandErrorCode.INVALID_PAYLOAD, _validation_message(exc))
        except CommandError as exc:
            return failure(cmd.request_id, exc.code, str(exc))
        except TimeoutError:
            return failure(cmd.request_id, CommandErrorCode.TIMEOUT, "timed out")
        except Exception as exc:
            log.exception("command %s failed", cmd.type)
            return failure(cmd.request_id, CommandErrorCode.INTERNAL_ERROR, f"{type(exc).__name__} (details in the edge log)")

    # ------------------------------------------------------------------ helpers

    async def _call(self, fn: Any) -> Any:
        fut = self.runtime.submit(fn)
        return await asyncio.wait_for(asyncio.wrap_future(fut), CALL_TIMEOUT)

    def _require_camera(self, camera_id: UUID) -> Any:
        cam = self.runtime.cameras.get(camera_id)
        if cam is None:
            raise CommandError(CommandErrorCode.UNKNOWN_CAMERA, f"unknown camera {camera_id}")
        return cam

    # ------------------------------------------------------------------ commands

    async def _ping(self, payload: dict[str, Any]) -> dict[str, Any]:
        rt = self.runtime
        return {
            "device_id": rt.settings.device_id,
            "version": __version__,
            "uptime_seconds": round(time.monotonic() - self._started, 1),
            "config_version": rt.config.version if rt.config else None,
            "time": to_datetime(rt.clock.time()).isoformat(),
        }

    async def _config_changed(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = ConfigChangedPayload.model_validate(payload)
        current = self.runtime.config.version if self.runtime.config else None
        refresh = self.config_sync is not None and p.version != current
        if refresh:
            self.config_sync.trigger_refresh()
        return {"current_version": current, "requested_version": p.version, "refresh": refresh}

    async def _live_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = LiveStartPayload.model_validate(payload)
        self._require_camera(p.camera_id)
        now = self.runtime.clock.time()
        ok, err = self.runtime.live.start(p.camera_id, max_fps=p.max_fps, width=p.width, ttl=p.ttl_seconds, now=now)
        if not ok:
            raise CommandError(CommandErrorCode.LIVE_LIMIT, err or "live view unavailable")
        return {"camera_id": str(p.camera_id), "expires_in": p.ttl_seconds}

    async def _live_stop(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = LiveStopPayload.model_validate(payload)
        return {"camera_id": str(p.camera_id), "stopped": self.runtime.live.stop(p.camera_id)}

    async def _discover(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = DiscoverPayload.model_validate(payload)
        result = await asyncio.to_thread(self.discover_fn, p.timeout_seconds, p.username, p.password)
        return result.model_dump(mode="json")

    async def _probe(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = ProbeCameraPayload.model_validate(payload)
        result = await asyncio.to_thread(self.probe_fn, p.url, p.timeout_seconds)
        return result.model_dump(mode="json")

    async def _snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = SnapshotPayload.model_validate(payload)
        self._require_camera(p.camera_id)
        latest = self.runtime.latest_frame(p.camera_id)
        now = self.runtime.clock.time()
        if latest is None or now - latest.ts > SNAPSHOT_MAX_AGE:
            raise CommandError(CommandErrorCode.CAMERA_OFFLINE, "no frame from this camera in the last 10 s (camera offline?)")
        img = latest.image if p.apply_masks or latest.raw is None else latest.raw
        h, w = img.shape[:2]
        if w > p.width:
            img = cv2.resize(img, (p.width, max(1, int(round(h * p.width / w)))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            raise CommandError(CommandErrorCode.SNAPSHOT_FAILED, "snapshot encoding failed")
        res = SnapshotResult(
            camera_id=p.camera_id,
            taken_at=to_datetime(latest.ts),
            width=int(img.shape[1]),
            height=int(img.shape[0]),
            jpeg_b64=base64.b64encode(buf.tobytes()).decode("ascii"),
        )
        return res.model_dump(mode="json")

    async def _label(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = LabelCorrectionPayload.model_validate(payload)
        applied = await self._call(lambda: self.runtime.label_correction(p.camera_id, p.track_id, p.role))
        return {"applied": bool(applied), "camera_id": str(p.camera_id), "track_id": p.track_id, "role": p.role.value}

    async def _reset_reference(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = CameraRefPayload.model_validate(payload)
        self._require_camera(p.camera_id)
        ok = await self._call(lambda: self.runtime.reset_camera_reference(p.camera_id))
        return {"ok": bool(ok), "camera_id": str(p.camera_id)}


class CommandError(Exception):
    """A command failed for a known reason: ``code`` for the cloud, the message for its logs."""

    def __init__(self, code: CommandErrorCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
