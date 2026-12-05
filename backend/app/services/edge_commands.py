"""Request/reply commands to an edge box over core NATS (``cctv.cmd.<store_id>``)."""

from __future__ import annotations

import base64
import binascii
import logging
import time
import uuid
from typing import Any

from pydantic import ValidationError

from cctv_contracts.commands import CommandReply, CommandType, EdgeCommand, SnapshotPayload, SnapshotResult
from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.subjects import command_subject

from app.config import Settings
from app.errors import EdgeError, EdgeTimeout, EdgeUnavailable
from app.messages import EDGE_INVALID_REPLY, EDGE_INVALID_SNAPSHOT, edge_failure_message

from .bus import Bus, BusTimeout, BusUnavailable

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

EDGE_CODE_DETAIL = "edge_code"


def edge_failure(store_id: uuid.UUID, ctype: CommandType, reply: CommandReply) -> EdgeError:
    """A 502 with fixed, user-facing text; the edge's own (technical) error text is only logged."""
    log.warning(
        "edge command %s failed",
        ctype.value,
        extra={"store_id": str(store_id), "edge_code": reply.code, "edge_error": reply.error},
    )
    return EdgeError(edge_failure_message(reply.code), details={EDGE_CODE_DETAIL: reply.code})


class EdgeCommandClient:
    def __init__(self, bus: Bus, settings: Settings) -> None:
        self.bus = bus
        self.settings = settings
        self._snapshots: dict[tuple[uuid.UUID, bool, int], tuple[float, bytes, SnapshotResult]] = {}

    @property
    def available(self) -> bool:
        return bool(self.bus.connected)

    async def send(
        self, store_id: uuid.UUID, ctype: CommandType, payload: dict[str, Any] | None = None, timeout: float | None = None
    ) -> CommandReply:
        cmd = EdgeCommand(type=ctype, payload=payload or {})
        try:
            raw = await self.bus.request(
                command_subject(store_id),
                cmd.model_dump_json().encode("utf-8"),
                timeout or self.settings.edge_command_timeout_seconds,
            )
        except BusUnavailable as exc:
            raise EdgeUnavailable() from exc
        except BusTimeout as exc:
            raise EdgeTimeout() from exc
        try:
            reply = CommandReply.model_validate_json(raw)
        except ValidationError as exc:
            _throttled_logger.warning(
                "invalid %s reply from the edge box",
                ctype.value,
                key=f"invalid-reply:{store_id}:{ctype.value}",
                exc_info=True,
                extra={"store_id": str(store_id)},
            )
            raise EdgeError(EDGE_INVALID_REPLY) from exc
        return reply

    async def call(
        self, store_id: uuid.UUID, ctype: CommandType, payload: dict[str, Any] | None = None, timeout: float | None = None
    ) -> dict[str, Any]:
        """Send a command and return ``data``; a negative reply raises 502 ``edge_error``."""
        reply = await self.send(store_id, ctype, payload, timeout)
        if not reply.ok:
            raise edge_failure(store_id, ctype, reply)
        return reply.data

    async def snapshot(self, store_id: uuid.UUID, camera_id: uuid.UUID, *, width: int, masked: bool) -> tuple[bytes, SnapshotResult]:
        key = (camera_id, masked, width)
        cached = self._snapshots.get(key)
        now = time.monotonic()
        if cached and now - cached[0] < self.settings.snapshot_cache_seconds:
            return cached[1], cached[2]
        payload = SnapshotPayload(camera_id=camera_id, width=width, apply_masks=masked).model_dump(mode="json")
        data = await self.call(store_id, CommandType.SNAPSHOT, payload)
        try:
            result = SnapshotResult.model_validate(data)
            jpeg = base64.b64decode(result.jpeg_b64, validate=True)
        except (ValidationError, binascii.Error, ValueError) as exc:
            log.warning("invalid snapshot from the edge box", exc_info=True, extra={"store_id": str(store_id), "camera_id": str(camera_id)})
            raise EdgeError(EDGE_INVALID_SNAPSHOT) from exc
        self._snapshots[key] = (now, jpeg, result)
        # Bound the cache.
        if len(self._snapshots) > 256:
            for k in sorted(self._snapshots, key=lambda k: self._snapshots[k][0])[:64]:
                self._snapshots.pop(k, None)
        return jpeg, result

    async def notify(self, store_id: uuid.UUID, ctype: CommandType, payload: dict[str, Any], timeout: float = 2.0) -> bool:
        """Best-effort command (config_changed, live_stop): failures are logged, never raised."""
        try:
            reply = await self.send(store_id, ctype, payload, timeout)
            return reply.ok
        except (EdgeUnavailable, EdgeTimeout, EdgeError) as exc:
            log.debug("%s to store %s not delivered: %s", ctype.value, store_id, exc.code)
            return False
