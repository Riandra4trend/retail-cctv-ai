"""Repeat throttle for log lines written inside hot loops (a pipeline tick, a frame, a reconnect loop)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

FIELD_SUPPRESSED = "suppressed"
THROTTLE_SECONDS = 60.0


class ThrottledLogger:
    """Writes a repeating line at most once per key every ``interval`` seconds.

    Calls read like a logger's (``warning(msg, *args, key=..., exc_info=..., extra=...)``); the key
    defaults to the message template, and a per-entity key (``f"source:{camera_id}"``) keeps one
    failing camera from hiding another. The first failure for a key is logged at once; repeats
    inside the interval are counted and the next line that goes out carries the count as
    ``suppressed``. A recovered failure that comes back after the interval is logged immediately.
    """

    def __init__(self, logger: logging.Logger, interval: float = THROTTLE_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self.logger = logger
        self.interval = interval
        self._clock = clock
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._suppressed: dict[str, int] = {}

    def _admit(self, key: str) -> int | None:
        now = self._clock()
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < self.interval:
                self._suppressed[key] = self._suppressed.get(key, 0) + 1
                return None
            self._last[key] = now
            return self._suppressed.pop(key, 0)

    def log(
        self,
        level: int,
        msg: str,
        *args: Any,
        key: str | None = None,
        exc_info: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        """Log unless the key was logged less than ``interval`` seconds ago; returns whether it was written."""
        suppressed = self._admit(key or msg)
        if suppressed is None:
            return False
        fields = dict(extra or {})
        if suppressed:
            fields[FIELD_SUPPRESSED] = suppressed
        self.logger.log(level, msg, *args, exc_info=exc_info, extra=fields or None)
        return True

    def warning(self, msg: str, *args: Any, **kwargs: Any) -> bool:
        return self.log(logging.WARNING, msg, *args, **kwargs)

    def error(self, msg: str, *args: Any, **kwargs: Any) -> bool:
        return self.log(logging.ERROR, msg, *args, **kwargs)

    def exception(self, msg: str, *args: Any, **kwargs: Any) -> bool:
        return self.log(logging.ERROR, msg, *args, exc_info=True, **kwargs)
