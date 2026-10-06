"""Latest ``LiveStateMessage`` per store, kept only in memory (never persisted)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from cctv_contracts.messages import LiveStateMessage


@dataclass
class _Entry:
    message: LiveStateMessage
    received_monotonic: float


class LiveStateCache:
    def __init__(self) -> None:
        self._latest: dict[uuid.UUID, _Entry] = {}

    def put(self, msg: LiveStateMessage) -> bool:
        """Store if newer than what we have; returns True when stored."""
        cur = self._latest.get(msg.store_id)
        if cur is not None and cur.message.ts > msg.ts:
            return False
        self._latest[msg.store_id] = _Entry(msg, time.monotonic())
        return True

    def get(self, store_id: uuid.UUID, max_age_seconds: float) -> LiveStateMessage | None:
        entry = self._latest.get(store_id)
        if entry is None:
            return None
        if time.monotonic() - entry.received_monotonic > max_age_seconds:
            return None
        return entry.message

    def clear(self) -> None:
        self._latest.clear()
