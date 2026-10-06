"""Metric rollups (MetricRollup entity, CV-FR-52): per ``metrics_bucket_seconds`` buckets.

* **Gauges** (occupancy, queue length, density, coverage, ...) are sampled at 1 Hz and reported
  as ``avg / min / max / last / samples``; unknown values are not sampled.
* **Counters** (entries / exits) are summed per bucket of the event time and reported with every
  statistic equal to the bucket total and ``samples = 1``. Registered counters are always
  reported, so traffic charts get explicit zeros.
* Buckets are aligned to wall-clock multiples of the bucket size and flushed
  :data:`FLUSH_GRACE_SECONDS` after they end, which leaves room for crossings that are confirmed
  a few seconds late (role deferral). Events arriving after their bucket was flushed are booked
  into the current bucket.

Keys are ``(metric, camera_id, zone_id, zone_version)``; store-level metrics have no camera/zone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from cctv_contracts.messages import MetricName, MetricPoint

from ..clock import to_datetime

FLUSH_GRACE_SECONDS = 15.0
MAX_ZERO_FILL_BUCKETS = 60

Key = tuple[MetricName, UUID | None, UUID | None, int | None]


@dataclass(slots=True)
class _Gauge:
    total: float = 0.0
    lo: float = math.inf
    hi: float = -math.inf
    last: float = 0.0
    n: int = 0


class RollupAggregator:
    def __init__(self, bucket_seconds: int) -> None:
        self.bucket_seconds = int(bucket_seconds)
        self._gauges: dict[float, dict[Key, _Gauge]] = {}
        self._counters: dict[float, dict[Key, float]] = {}
        self._registered: set[Key] = set()
        self._flushed_until = -math.inf

    def bucket(self, t: float) -> float:
        return math.floor(t / self.bucket_seconds) * self.bucket_seconds

    def configure(self, bucket_seconds: int, t: float) -> list[tuple[int, list[MetricPoint]]]:
        if int(bucket_seconds) == self.bucket_seconds:
            return []
        out = self.flush_all(t)
        self.bucket_seconds = int(bucket_seconds)
        return out

    def register_counter(self, metric: MetricName, camera_id: UUID | None = None, zone_id: UUID | None = None, zone_version: int | None = None) -> None:
        self._registered.add((metric, camera_id, zone_id, zone_version))

    def unregister_counters(self, keep: set[Key]) -> None:
        self._registered &= keep

    def sample(
        self,
        t: float,
        metric: MetricName,
        value: float | None,
        camera_id: UUID | None = None,
        zone_id: UUID | None = None,
        zone_version: int | None = None,
    ) -> None:
        if value is None or not math.isfinite(float(value)):
            return
        b = self.bucket(t)
        if not math.isfinite(self._flushed_until):
            self._flushed_until = b
        g = self._gauges.setdefault(b, {}).setdefault((metric, camera_id, zone_id, zone_version), _Gauge())
        v = float(value)
        g.total += v
        g.lo = min(g.lo, v)
        g.hi = max(g.hi, v)
        g.last = v
        g.n += 1

    def count(
        self,
        t_event: float,
        metric: MetricName,
        camera_id: UUID | None = None,
        zone_id: UUID | None = None,
        zone_version: int | None = None,
        n: float = 1.0,
        now: float | None = None,
    ) -> None:
        b = self.bucket(t_event)
        if not math.isfinite(self._flushed_until):
            self._flushed_until = b
        if b < self._flushed_until:
            b = self.bucket(now if now is not None else t_event)
            b = max(b, self._flushed_until)
        bucket = self._counters.setdefault(b, {})
        key = (metric, camera_id, zone_id, zone_version)
        bucket[key] = bucket.get(key, 0.0) + n

    def _points(self, b: float) -> list[MetricPoint]:
        ts = to_datetime(b)
        pts: list[MetricPoint] = []
        for (metric, cam, zone, ver), g in self._gauges.pop(b, {}).items():
            if g.n == 0:
                continue
            pts.append(
                MetricPoint(
                    ts=ts,
                    metric=metric,
                    camera_id=cam,
                    zone_id=zone,
                    zone_version=ver,
                    avg=round(g.total / g.n, 4),
                    min=round(g.lo, 4),
                    max=round(g.hi, 4),
                    last=round(g.last, 4),
                    sum=round(g.total, 4),
                    samples=g.n,
                )
            )
        counters = self._counters.pop(b, {})
        for key in self._registered:
            counters.setdefault(key, 0.0)
        for (metric, cam, zone, ver), total in counters.items():
            pts.append(
                MetricPoint(
                    ts=ts, metric=metric, camera_id=cam, zone_id=zone, zone_version=ver,
                    avg=total, min=total, max=total, last=total, sum=total, samples=1,
                )
            )
        return pts

    def flush(self, t: float, grace: float = FLUSH_GRACE_SECONDS) -> list[tuple[int, list[MetricPoint]]]:
        """Completed buckets (ended at least ``grace`` seconds ago)."""
        size = self.bucket_seconds
        candidates = set(self._gauges) | set(self._counters)
        if self._registered and math.isfinite(self._flushed_until):
            # Buckets without any sample still report registered counters (explicit zeros).
            b = max(self._flushed_until, self.bucket(t) - MAX_ZERO_FILL_BUCKETS * size)
            while b + size + grace <= t:
                candidates.add(b)
                b += size
        out: list[tuple[int, list[MetricPoint]]] = []
        for b in sorted(c for c in candidates if c + size + grace <= t):
            pts = self._points(b)
            if pts:
                out.append((size, pts))
            self._flushed_until = max(self._flushed_until, b + size)
        return out

    def flush_all(self, t: float) -> list[tuple[int, list[MetricPoint]]]:
        """Everything, including the current partial bucket (shutdown / reconfiguration)."""
        out: list[tuple[int, list[MetricPoint]]] = []
        for b in sorted(set(self._gauges) | set(self._counters)):
            pts = self._points(b)
            if pts:
                out.append((self.bucket_seconds, pts))
            self._flushed_until = max(self._flushed_until, b + self.bucket_seconds)
        return out
