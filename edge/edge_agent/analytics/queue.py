"""Queue length and estimated wait per queue zone (CV-FR-64).

* **Length** – non-employee members of the queue zone.
* **Throughput** – customers leaving the queue per minute, an exponentially weighted event rate
  (time constant :data:`THROUGHPUT_TAU_SECONDS`) fed by completed queue visits, bias-corrected
  during warm-up.
* **Wait** – Little's law ``length / throughput`` when the throughput exceeds
  :data:`MIN_THROUGHPUT_PER_MIN`; otherwise the median of the last :data:`RECENT_WAITS` completed
  queue waits; otherwise unknown (``None``). An empty queue waits 0 s. Clamped to 1 h.
"""

from __future__ import annotations

import math
from collections import deque
from statistics import median

THROUGHPUT_TAU_SECONDS = 300.0
MIN_THROUGHPUT_PER_MIN = 0.05
RECENT_WAITS = 20
MAX_WAIT_SECONDS = 3600.0


class QueueEstimator:
    def __init__(self, tau: float = THROUGHPUT_TAU_SECONDS) -> None:
        self.tau = tau
        self._rate = 0.0  # events per second (EW)
        self._t: float | None = None
        self._t0: float | None = None
        self.waits: deque[float] = deque(maxlen=RECENT_WAITS)
        self.length = 0
        self.wait: float | None = 0.0
        self.throughput_per_min = 0.0

    def _decay(self, t: float) -> None:
        if self._t is None:
            self._t = t
            self._t0 = t
            return
        dt = t - self._t
        if dt > 0:
            self._rate *= math.exp(-dt / self.tau)
            self._t = t

    def on_exit(self, t: float, wait_seconds: float) -> None:
        """A non-employee left the queue zone after ``wait_seconds``."""
        self._decay(t)
        self._rate += 1.0 / self.tau
        if wait_seconds >= 0:
            self.waits.append(float(wait_seconds))

    def _rate_per_min(self, t: float) -> float:
        if self._t0 is None:
            return 0.0
        elapsed = max(0.0, t - self._t0)
        if elapsed <= 0:
            return 0.0
        correction = 1.0 - math.exp(-elapsed / self.tau)
        return 60.0 * self._rate / max(correction, 1e-3)

    def update(self, t: float, length: int) -> tuple[int, float | None, float]:
        self._decay(t)
        self.length = max(0, int(length))
        self.throughput_per_min = self._rate_per_min(t)
        if self.length == 0:
            wait: float | None = 0.0
        elif self.throughput_per_min > MIN_THROUGHPUT_PER_MIN:
            wait = self.length / self.throughput_per_min * 60.0
        elif self.waits:
            wait = float(median(self.waits))
        else:
            wait = None
        if wait is not None:
            wait = min(MAX_WAIT_SECONDS, max(0.0, wait))
        self.wait = wait
        return self.length, wait, self.throughput_per_min
