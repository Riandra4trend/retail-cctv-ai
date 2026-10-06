"""Injectable clocks.

Every component receives timestamps as float epoch seconds (UTC) from the runtime, which reads
exactly one clock. Production uses :class:`SystemClock`; the simulator and the tests use
:class:`ManualClock` (stepped deterministically) or :class:`AcceleratedClock` (simulated time
running ``speed`` times faster than the wall clock).
"""

from __future__ import annotations

import asyncio
import threading
import time as _time
from abc import ABC, abstractmethod
from datetime import UTC, datetime


def to_datetime(t: float) -> datetime:
    """Epoch seconds -> aware UTC datetime."""
    return datetime.fromtimestamp(t, tz=UTC)


def to_epoch(dt: datetime) -> float:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


class Clock(ABC):
    """Source of time for the whole pipeline."""

    @abstractmethod
    def time(self) -> float:
        """Current time as epoch seconds (UTC)."""

    def now(self) -> datetime:
        return to_datetime(self.time())

    @abstractmethod
    async def sleep(self, seconds: float) -> None:
        """Sleep for ``seconds`` of *clock* time."""

    @abstractmethod
    def sleep_sync(self, seconds: float) -> None:
        """Blocking variant used by worker threads."""

    @property
    def is_simulated(self) -> bool:
        return False

    def to_wall(self, seconds: float) -> float:
        """Wall-clock seconds that correspond to ``seconds`` of clock time."""
        return max(0.0, seconds)


class SystemClock(Clock):
    def time(self) -> float:
        return _time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    def sleep_sync(self, seconds: float) -> None:
        _time.sleep(max(0.0, seconds))


class ManualClock(Clock):
    """Deterministic clock advanced explicitly (tests, ``simulate``).

    ``sleep`` advances the clock instead of waiting, so asyncio code driven by this clock runs
    as fast as the CPU allows while observing consistent simulated time.
    """

    def __init__(self, start: float | datetime) -> None:
        self._t = to_epoch(start) if isinstance(start, datetime) else float(start)
        self._lock = threading.Lock()

    def time(self) -> float:
        with self._lock:
            return self._t

    def set(self, t: float | datetime) -> None:
        with self._lock:
            self._t = to_epoch(t) if isinstance(t, datetime) else float(t)

    def advance(self, seconds: float) -> float:
        with self._lock:
            self._t += seconds
            return self._t

    async def sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))
        await asyncio.sleep(0)

    def sleep_sync(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))

    def to_wall(self, seconds: float) -> float:
        return 0.0

    @property
    def is_simulated(self) -> bool:
        return True


class AcceleratedClock(Clock):
    """Simulated time = ``start + speed * (wall elapsed)``."""

    def __init__(self, start: float | datetime, speed: float = 1.0) -> None:
        if speed <= 0:
            raise ValueError("speed must be positive")
        self._start = to_epoch(start) if isinstance(start, datetime) else float(start)
        self._speed = float(speed)
        self._wall0 = _time.monotonic()

    @property
    def speed(self) -> float:
        return self._speed

    def time(self) -> float:
        return self._start + (_time.monotonic() - self._wall0) * self._speed

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds) / self._speed)

    def sleep_sync(self, seconds: float) -> None:
        _time.sleep(max(0.0, seconds) / self._speed)

    def to_wall(self, seconds: float) -> float:
        return max(0.0, seconds) / self._speed

    @property
    def is_simulated(self) -> bool:
        return True
