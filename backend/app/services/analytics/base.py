"""Analytics store abstraction (architecture decision 6).

High-volume analytics (rollups, visits, segments, crossings, heatmaps, table sessions) go to
ClickHouse in production; :mod:`.sql_store` implements the same queries on PostgreSQL/SQLite for
small deployments and tests. Every query used by analytics, reports, dashboards, chat and KPIs
goes through this protocol so both backends return identical shapes.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from cctv_contracts.messages import ActivitySegment, HeatmapGrid, LineCrossing, MetricPoint, TableSession, ZoneVisit
from cctv_contracts.schedule import get_zone

Bucket = Literal["15m", "1h", "1d"]
GroupBy = Literal["shift", "zone", "day", "none"]

BUCKET_SECONDS: dict[str, int] = {"15m": 900, "1h": 3600, "1d": 86400}


@dataclass(frozen=True, slots=True)
class RollupRow:
    store_id: UUID
    zone_id: UUID | None
    metric: str
    ts: datetime  # bucket start, UTC
    sum: float
    avg_sum: float  # sum of per-row averages (each row = one metric bucket from the edge)
    n: int
    max: float
    min: float

    @property
    def avg(self) -> float:
        return self.avg_sum / self.n if self.n else 0.0


@dataclass(frozen=True, slots=True)
class VisitStat:
    zone_id: UUID | None
    visits: int
    median_seconds: float | None
    p90_seconds: float | None
    avg_seconds: float | None


@dataclass(slots=True)
class HeatmapAgg:
    space: Literal["floor", "image"]
    cell_size: float
    grid_w: int
    grid_h: int
    cells: list[tuple[int, int, float, float]] = field(default_factory=list)  # ix, iy, value, speed_sum


@dataclass(frozen=True, slots=True)
class TableStat:
    zone_id: UUID
    sessions: int
    total_seconds: float
    avg_seconds: float | None


@dataclass(frozen=True, slots=True)
class SegmentAgg:
    key: str | None
    state: str
    seconds: float


@dataclass(frozen=True, slots=True)
class SegmentRow:
    track_id: str
    person_id: str | None
    camera_id: UUID
    role: str
    state: str
    started_at: datetime
    ended_at: datetime
    confidence: float
    zone_id: UUID | None
    assigned_zone_id: UUID | None
    in_assigned_zone: bool | None
    shift_id: UUID | None


@dataclass(frozen=True, slots=True)
class LatestValue:
    zone_id: UUID | None
    metric: str
    value: float
    ts: datetime


@runtime_checkable
class AnalyticsStore(Protocol):
    name: str

    async def start(self) -> None: ...
    async def close(self) -> None: ...
    async def ping(self) -> bool: ...

    # ---------------------------------------------------------------- inserts
    # Inserts are idempotent per ``msg_id`` (ClickHouse insert de-duplication tokens) and SQL
    # implementations join the caller's transaction when ``conn`` (an AsyncSession) is given.
    async def insert_metrics(self, store_id: UUID, bucket_seconds: int, points: Sequence[MetricPoint], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def insert_visits(self, store_id: UUID, visits: Sequence[ZoneVisit], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def insert_segments(self, store_id: UUID, segments: Sequence[ActivitySegment], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def insert_crossings(self, store_id: UUID, crossings: Sequence[LineCrossing], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def insert_heatmaps(self, store_id: UUID, grids: Sequence[HeatmapGrid], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def insert_tables(self, store_id: UUID, sessions: Sequence[TableSession], msg_id: UUID | None = None, conn: Any = None) -> int: ...
    async def bulk_insert(self, table: str, rows: list[dict[str, Any]]) -> int: ...

    # ---------------------------------------------------------------- queries
    async def rollups(
        self,
        *,
        store_ids: Sequence[UUID],
        metrics: Sequence[str],
        start: datetime,
        end: datetime,
        bucket: Bucket,
        tz: str,
        zone_ids: Sequence[UUID] | None = None,
        store_level: bool = False,
    ) -> list[RollupRow]: ...

    async def metric_peak(
        self, *, store_id: UUID, metric: str, start: datetime, end: datetime, zone_id: UUID | None = None
    ) -> tuple[float, datetime] | None: ...

    async def latest_values(self, *, store_id: UUID, since: datetime) -> list[LatestValue]: ...

    async def visit_stats(
        self,
        *,
        store_id: UUID,
        start: datetime,
        end: datetime,
        zone_ids: Sequence[UUID] | None = None,
        role: str | None = None,
        overall: bool = False,
    ) -> list[VisitStat]: ...

    async def heatmap(
        self,
        *,
        start: datetime,
        end: datetime,
        floor_id: UUID | None = None,
        camera_id: UUID | None = None,
        role: str | None = None,
        store_id: UUID | None = None,
    ) -> HeatmapAgg | None: ...

    async def table_stats(self, *, store_id: UUID, start: datetime, end: datetime) -> list[TableStat]: ...

    async def segment_totals(
        self, *, store_id: UUID, start: datetime, end: datetime, group_by: GroupBy, tz: str, role: str = "employee"
    ) -> tuple[list[SegmentAgg], dict[str | None, int]]: ...

    async def segments(
        self,
        *,
        store_id: UUID,
        start: datetime,
        end: datetime,
        role: str = "employee",
        shift_id: UUID | None = None,
        limit: int = 50_000,
    ) -> list[SegmentRow]: ...

    async def crossing_count(self, *, store_id: UUID, start: datetime, end: datetime) -> dict[str, int]: ...

    # ---------------------------------------------------------------- maintenance
    async def purge_before(self, *, store_ids: Sequence[UUID], before: datetime) -> dict[str, int]: ...
    async def delete_range(self, *, store_ids: Sequence[UUID], start: datetime, end: datetime) -> None: ...


# ------------------------------------------------------------------------------------------------
# Time bucketing helpers (shared by the SQL store and the services)
# ------------------------------------------------------------------------------------------------


def ensure_aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def epoch15(dt: datetime) -> int:
    """15-minute bucket index (all real-world UTC offsets are multiples of 15 minutes)."""
    return int(ensure_aware(dt).timestamp()) // 900


def bucket_start(dt: datetime, bucket: Bucket, tz: str) -> datetime:
    """Start of the bucket containing ``dt``; hour/day buckets align to the store's local time."""
    dt = ensure_aware(dt)
    if bucket == "15m":
        return datetime.fromtimestamp((int(dt.timestamp()) // 900) * 900, UTC)
    local = dt.astimezone(get_zone(tz))
    if bucket == "1h":
        # Subtracting the local minutes keeps both instances of a repeated (DST) hour distinct.
        return dt - timedelta(minutes=local.minute, seconds=local.second, microseconds=local.microsecond)
    floored = local.replace(hour=0, minute=0, second=0, microsecond=0)
    # Re-attach the zone to resolve the correct offset for local midnight (DST safe).
    floored = floored.replace(tzinfo=None).replace(tzinfo=get_zone(tz))
    return floored.astimezone(UTC)


def iter_buckets(start: datetime, end: datetime, bucket: Bucket, tz: str) -> list[datetime]:
    """All bucket starts (UTC) overlapping ``[start, end)``."""
    start = ensure_aware(start)
    end = ensure_aware(end)
    if end <= start:
        return []
    out: list[datetime] = []
    cur = bucket_start(start, bucket, tz)
    zone = get_zone(tz)
    guard = 0
    while cur < end and guard < 200_000:
        out.append(cur)
        if bucket == "15m":
            cur = cur + timedelta(minutes=15)
        elif bucket == "1h":
            cur = cur + timedelta(hours=1)
        else:
            local = cur.astimezone(zone)
            nxt = (local.replace(tzinfo=None) + timedelta(days=1)).replace(tzinfo=zone)
            cur = bucket_start(nxt.astimezone(UTC), "1d", tz)
        guard += 1
    return out


def local_day_start(dt: datetime, tz: str) -> datetime:
    return bucket_start(dt, "1d", tz)


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in [0, 1]); ``None`` for empty input."""
    if not values:
        return None
    data = sorted(values)
    if len(data) == 1:
        return float(data[0])
    pos = q * (len(data) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(data[lo])
    return float(data[lo] + (data[hi] - data[lo]) * (pos - lo))


def merge_rollups(rows: Iterable[RollupRow], bucket: Bucket, tz: str) -> list[RollupRow]:
    """Merge 15-minute rows into hour/day buckets in the store's local timezone."""
    if bucket == "15m":
        return list(rows)
    acc: dict[tuple[UUID, UUID | None, str, datetime], list[float]] = {}
    for r in rows:
        key = (r.store_id, r.zone_id, r.metric, bucket_start(r.ts, bucket, tz))
        cur = acc.get(key)
        if cur is None:
            acc[key] = [r.sum, r.avg_sum, float(r.n), r.max, r.min]
        else:
            cur[0] += r.sum
            cur[1] += r.avg_sum
            cur[2] += r.n
            cur[3] = max(cur[3], r.max)
            cur[4] = min(cur[4], r.min)
    return [
        RollupRow(k[0], k[1], k[2], k[3], v[0], v[1], int(v[2]), v[3], v[4])
        for k, v in sorted(acc.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]), kv[0][2], kv[0][3]))
    ]


def overlap_seconds(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> float:
    lo = max(a_start, b_start)
    hi = min(a_end, b_end)
    return max(0.0, (hi - lo).total_seconds())
