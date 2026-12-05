"""Analytics on PostgreSQL / SQLite via SQLAlchemy Core.

Aggregation happens in SQL down to 15-minute buckets (``b15``); hour/day bucketing in the store's
local timezone and percentiles are finished in Python so the implementation stays portable.
Inserts can join the caller's transaction (``conn=``) so the ingest path stores the msg_id
de-duplication row and the analytics rows atomically.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.messages import ActivitySegment, HeatmapGrid, LineCrossing, MetricPoint, TableSession, ZoneVisit
from cctv_contracts.schedule import get_zone

from .base import (
    Bucket,
    GroupBy,
    HeatmapAgg,
    LatestValue,
    RollupRow,
    SegmentAgg,
    SegmentRow,
    TableStat,
    VisitStat,
    ensure_aware,
    epoch15,
    merge_rollups,
    overlap_seconds,
    percentile,
)
from .sql_tables import (
    ALL_TABLES,
    TIME_COLUMN,
    activity_segments,
    heatmap_cells,
    line_crossings,
    metric_rollups,
    table_sessions,
    zone_visits,
)

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

_TABLES = {t.name: t for t in ALL_TABLES}
_CHUNK = 5_000


class SqlAnalyticsStore:
    name = "sql"

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def start(self) -> None:  # tables are created by migrations / create_all
        return None

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(select(func.count()).select_from(metric_rollups).limit(1))
            return True
        except Exception:  # pragma: no cover - infrastructure
            _throttled_logger.warning("analytics ping failed", exc_info=True)
            return False

    # ------------------------------------------------------------------ inserts
    async def _insert(self, table_name: str, rows: list[dict[str, Any]], conn: AsyncSession | None) -> int:
        if not rows:
            return 0
        table = _TABLES[table_name]
        if conn is not None:
            for i in range(0, len(rows), _CHUNK):
                await conn.execute(table.insert(), rows[i : i + _CHUNK])
        else:
            async with self.engine.begin() as c:
                for i in range(0, len(rows), _CHUNK):
                    await c.execute(table.insert(), rows[i : i + _CHUNK])
        return len(rows)

    async def insert_metrics(
        self,
        store_id: UUID,
        bucket_seconds: int,
        points: Sequence[MetricPoint],
        msg_id: UUID | None = None,
        conn: AsyncSession | None = None,
    ) -> int:
        rows = [
            {
                "store_id": store_id,
                "ts": p.ts,
                "b15": epoch15(p.ts),
                "bucket_seconds": bucket_seconds,
                "metric": p.metric.value,
                "camera_id": p.camera_id,
                "zone_id": p.zone_id,
                "zone_version": p.zone_version,
                "avg": p.avg,
                "min": p.min,
                "max": p.max,
                "last": p.last,
                "sum": p.sum,
                "samples": p.samples,
            }
            for p in points
        ]
        return await self._insert("metric_rollups", rows, conn)

    async def insert_visits(
        self, store_id: UUID, visits: Sequence[ZoneVisit], msg_id: UUID | None = None, conn: AsyncSession | None = None
    ) -> int:
        rows = [
            {
                "store_id": store_id,
                "zone_id": v.zone_id,
                "zone_version": v.zone_version,
                "camera_id": v.camera_id,
                "track_id": v.track_id,
                "person_id": v.person_id,
                "role": v.role.value,
                "entered_at": v.entered_at,
                "exited_at": v.exited_at,
                "duration_seconds": v.duration_seconds,
            }
            for v in visits
        ]
        return await self._insert("zone_visits", rows, conn)

    async def insert_segments(
        self,
        store_id: UUID,
        segments: Sequence[ActivitySegment],
        msg_id: UUID | None = None,
        conn: AsyncSession | None = None,
    ) -> int:
        rows = [
            {
                "store_id": store_id,
                "track_id": s.track_id,
                "person_id": s.person_id,
                "camera_id": s.camera_id,
                "role": s.role.value,
                "state": s.state.value,
                "started_at": s.started_at,
                "ended_at": s.ended_at,
                "duration_seconds": max(0.0, (s.ended_at - s.started_at).total_seconds()),
                "confidence": s.confidence,
                "zone_id": s.zone_id,
                "assigned_zone_id": s.assigned_zone_id,
                "in_assigned_zone": s.in_assigned_zone,
                "shift_id": s.shift_id,
            }
            for s in segments
        ]
        return await self._insert("activity_segments", rows, conn)

    async def insert_crossings(
        self,
        store_id: UUID,
        crossings: Sequence[LineCrossing],
        msg_id: UUID | None = None,
        conn: AsyncSession | None = None,
    ) -> int:
        rows = [
            {
                "store_id": store_id,
                "line_id": c.line_id,
                "zone_version": c.zone_version,
                "camera_id": c.camera_id,
                "counting_group": c.counting_group,
                "direction": c.direction.value,
                "ts": c.ts,
                "b15": epoch15(c.ts),
                "track_id": c.track_id,
                "person_id": c.person_id,
                "role": c.role.value,
                "duplicate_of": c.duplicate_of,
            }
            for c in crossings
        ]
        return await self._insert("line_crossings", rows, conn)

    async def insert_heatmaps(
        self, store_id: UUID, grids: Sequence[HeatmapGrid], msg_id: UUID | None = None, conn: AsyncSession | None = None
    ) -> int:
        rows: list[dict[str, Any]] = []
        for g in grids:
            for c in g.cells:
                if c.value <= 0:
                    continue
                rows.append(
                    {
                        "store_id": store_id,
                        "bucket_start": g.bucket_start,
                        "bucket_seconds": g.bucket_seconds,
                        "space": g.space,
                        "floor_id": g.floor_id,
                        "camera_id": g.camera_id,
                        "cell_size": g.cell_size,
                        "grid_w": g.grid_w,
                        "grid_h": g.grid_h,
                        "role": g.role.value,
                        "ix": c.ix,
                        "iy": c.iy,
                        "value": c.value,
                        "speed_sum": c.speed_sum,
                    }
                )
        return await self._insert("heatmap_cells", rows, conn)

    async def insert_tables(
        self,
        store_id: UUID,
        sessions: Sequence[TableSession],
        msg_id: UUID | None = None,
        conn: AsyncSession | None = None,
    ) -> int:
        rows = [
            {
                "store_id": store_id,
                "zone_id": s.zone_id,
                "zone_version": s.zone_version,
                "camera_id": s.camera_id,
                "occupied_at": s.occupied_at,
                "vacated_at": s.vacated_at,
                "duration_seconds": s.duration_seconds,
                "max_people": s.max_people,
            }
            for s in sessions
        ]
        return await self._insert("table_sessions", rows, conn)

    async def bulk_insert(self, table: str, rows: list[dict[str, Any]]) -> int:
        """Raw bulk insert (demo seeder). ``b15`` is derived when the table has it."""
        if table in ("metric_rollups", "line_crossings"):
            for r in rows:
                r.setdefault("b15", epoch15(r["ts"]))
        if table == "activity_segments":
            for r in rows:
                r.setdefault("duration_seconds", max(0.0, (r["ended_at"] - r["started_at"]).total_seconds()))
        return await self._insert(table, rows, None)

    # ------------------------------------------------------------------ queries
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
    ) -> list[RollupRow]:
        if not store_ids or not metrics:
            return []
        start, end = ensure_aware(start), ensure_aware(end)
        t = metric_rollups
        conds = [
            t.c.store_id.in_(list(store_ids)),
            t.c.metric.in_(list(metrics)),
            t.c.b15 >= epoch15(start),
            t.c.b15 <= epoch15(end),
            t.c.ts >= start,
            t.c.ts < end,
        ]
        if store_level:
            conds.append(t.c.zone_id.is_(None))
        elif zone_ids is not None:
            if not zone_ids:
                return []
            conds.append(t.c.zone_id.in_(list(zone_ids)))
        stmt = (
            select(
                t.c.store_id,
                t.c.zone_id,
                t.c.metric,
                t.c.b15,
                func.sum(t.c.sum),
                func.sum(t.c.avg),
                func.count(),
                func.max(t.c.max),
                func.min(t.c.min),
            )
            .where(and_(*conds))
            .group_by(t.c.store_id, t.c.zone_id, t.c.metric, t.c.b15)
        )
        async with self.engine.connect() as conn:
            result = await conn.execute(stmt)
            raw = [
                RollupRow(
                    r[0],
                    r[1],
                    r[2],
                    datetime.fromtimestamp(int(r[3]) * 900, UTC),
                    float(r[4] or 0.0),
                    float(r[5] or 0.0),
                    int(r[6] or 0),
                    float(r[7] or 0.0),
                    float(r[8] or 0.0),
                )
                for r in result.all()
            ]
        return merge_rollups(raw, bucket, tz)

    async def metric_peak(
        self, *, store_id: UUID, metric: str, start: datetime, end: datetime, zone_id: UUID | None = None
    ) -> tuple[float, datetime] | None:
        t = metric_rollups
        conds = [t.c.store_id == store_id, t.c.metric == metric, t.c.ts >= ensure_aware(start), t.c.ts < ensure_aware(end)]
        conds.append(t.c.zone_id == zone_id if zone_id is not None else t.c.zone_id.is_(None))
        stmt = select(t.c.max, t.c.ts).where(and_(*conds)).order_by(t.c.max.desc(), t.c.ts.asc()).limit(1)
        async with self.engine.connect() as conn:
            row = (await conn.execute(stmt)).first()
        if row is None:
            return None
        return float(row[0]), ensure_aware(row[1])

    async def latest_values(self, *, store_id: UUID, since: datetime) -> list[LatestValue]:
        t = metric_rollups
        stmt = (
            select(t.c.zone_id, t.c.metric, t.c.last, t.c.ts)
            .where(and_(t.c.store_id == store_id, t.c.ts >= ensure_aware(since)))
            .order_by(t.c.ts.desc())
            .limit(20_000)
        )
        out: dict[tuple[UUID | None, str], LatestValue] = {}
        async with self.engine.connect() as conn:
            for zone_id, metric, last, ts in (await conn.execute(stmt)).all():
                key = (zone_id, metric)
                if key not in out:
                    out[key] = LatestValue(zone_id, metric, float(last or 0.0), ensure_aware(ts))
        return list(out.values())

    async def visit_stats(
        self,
        *,
        store_id: UUID,
        start: datetime,
        end: datetime,
        zone_ids: Sequence[UUID] | None = None,
        role: str | None = None,
        overall: bool = False,
    ) -> list[VisitStat]:
        t = zone_visits
        conds = [t.c.store_id == store_id, t.c.entered_at >= ensure_aware(start), t.c.entered_at < ensure_aware(end)]
        if zone_ids is not None:
            if not zone_ids:
                return [VisitStat(None, 0, None, None, None)] if overall else []
            conds.append(t.c.zone_id.in_(list(zone_ids)))
        if role:
            conds.append(t.c.role == role)
        stmt = select(t.c.zone_id, t.c.duration_seconds).where(and_(*conds))
        groups: dict[UUID | None, list[float]] = defaultdict(list)
        async with self.engine.connect() as conn:
            for zone_id, duration in (await conn.execute(stmt)).all():
                groups[None if overall else zone_id].append(float(duration))
        if overall and None not in groups:
            groups[None] = []
        return [
            VisitStat(
                zone_id,
                len(values),
                percentile(values, 0.5),
                percentile(values, 0.9),
                (sum(values) / len(values)) if values else None,
            )
            for zone_id, values in groups.items()
        ]

    async def heatmap(
        self,
        *,
        start: datetime,
        end: datetime,
        floor_id: UUID | None = None,
        camera_id: UUID | None = None,
        role: str | None = None,
        store_id: UUID | None = None,
    ) -> HeatmapAgg | None:
        t = heatmap_cells
        conds = [t.c.bucket_start >= ensure_aware(start), t.c.bucket_start < ensure_aware(end)]
        if floor_id is not None:
            conds += [t.c.space == "floor", t.c.floor_id == floor_id]
        elif camera_id is not None:
            conds += [t.c.space == "image", t.c.camera_id == camera_id]
        else:
            return None
        if role:
            conds.append(t.c.role == role)
        if store_id is not None:
            conds.append(t.c.store_id == store_id)
        meta_stmt = (
            select(t.c.space, t.c.cell_size, t.c.grid_w, t.c.grid_h)
            .where(and_(*conds))
            .order_by(t.c.bucket_start.desc())
            .limit(1)
        )
        cells_stmt = (
            select(t.c.ix, t.c.iy, func.sum(t.c.value), func.sum(t.c.speed_sum))
            .where(and_(*conds))
            .group_by(t.c.ix, t.c.iy)
        )
        async with self.engine.connect() as conn:
            meta = (await conn.execute(meta_stmt)).first()
            if meta is None:
                return None
            agg = HeatmapAgg(space=meta[0], cell_size=float(meta[1]), grid_w=int(meta[2]), grid_h=int(meta[3]))
            for ix, iy, value, speed_sum in (await conn.execute(cells_stmt)).all():
                if ix < agg.grid_w and iy < agg.grid_h:
                    agg.cells.append((int(ix), int(iy), float(value or 0.0), float(speed_sum or 0.0)))
        return agg

    async def table_stats(self, *, store_id: UUID, start: datetime, end: datetime) -> list[TableStat]:
        t = table_sessions
        stmt = (
            select(t.c.zone_id, func.count(), func.sum(t.c.duration_seconds), func.avg(t.c.duration_seconds))
            .where(and_(t.c.store_id == store_id, t.c.occupied_at >= ensure_aware(start), t.c.occupied_at < ensure_aware(end)))
            .group_by(t.c.zone_id)
        )
        async with self.engine.connect() as conn:
            return [
                TableStat(r[0], int(r[1]), float(r[2] or 0.0), float(r[3]) if r[3] is not None else None)
                for r in (await conn.execute(stmt)).all()
            ]

    async def _segment_rows(
        self, store_id: UUID, start: datetime, end: datetime, role: str, shift_id: UUID | None, limit: int
    ) -> list[SegmentRow]:
        t = activity_segments
        start, end = ensure_aware(start), ensure_aware(end)
        conds = [
            t.c.store_id == store_id,
            t.c.role == role,
            t.c.started_at < end,
            t.c.ended_at > start,
            # Segments are short (minutes); bounding the start keeps the index usable.
            t.c.started_at >= start - timedelta(hours=24),
        ]
        if shift_id is not None:
            conds.append(t.c.shift_id == shift_id)
        stmt = (
            select(
                t.c.track_id,
                t.c.person_id,
                t.c.camera_id,
                t.c.role,
                t.c.state,
                t.c.started_at,
                t.c.ended_at,
                t.c.confidence,
                t.c.zone_id,
                t.c.assigned_zone_id,
                t.c.in_assigned_zone,
                t.c.shift_id,
            )
            .where(and_(*conds))
            .order_by(t.c.started_at.asc())
            .limit(limit)
        )
        async with self.engine.connect() as conn:
            return [
                SegmentRow(
                    r[0], r[1], r[2], r[3], r[4], ensure_aware(r[5]), ensure_aware(r[6]), float(r[7]), r[8], r[9], r[10], r[11]
                )
                for r in (await conn.execute(stmt)).all()
            ]

    async def segment_totals(
        self, *, store_id: UUID, start: datetime, end: datetime, group_by: GroupBy, tz: str, role: str = "employee"
    ) -> tuple[list[SegmentAgg], dict[str | None, int]]:
        start, end = ensure_aware(start), ensure_aware(end)
        rows = await self._segment_rows(store_id, start, end, role, None, 2_000_000)
        seconds: dict[tuple[str | None, str], float] = defaultdict(float)
        tracks: dict[str | None, set[str]] = defaultdict(set)
        zone = get_zone(tz)
        for r in rows:
            track_key = r.person_id or f"{r.camera_id}:{r.track_id}"
            s = max(r.started_at, start)
            e = min(r.ended_at, end)
            if e <= s:
                continue
            if group_by == "day":
                cur = s
                while cur < e:
                    local = cur.astimezone(zone)
                    next_midnight = (local.replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None) + timedelta(days=1)).replace(tzinfo=zone)
                    part_end = min(e, next_midnight.astimezone(UTC))
                    key = local.date().isoformat()
                    seconds[(key, r.state)] += (part_end - cur).total_seconds()
                    tracks[key].add(track_key)
                    cur = part_end
                continue
            if group_by == "shift":
                key = str(r.shift_id) if r.shift_id else None
            elif group_by == "zone":
                zid = r.assigned_zone_id or r.zone_id
                key = str(zid) if zid else None
            else:
                key = None
            seconds[(key, r.state)] += overlap_seconds(r.started_at, r.ended_at, start, end)
            tracks[key].add(track_key)
        aggs = [SegmentAgg(k[0], k[1], v) for k, v in seconds.items() if v > 0]
        return aggs, {k: len(v) for k, v in tracks.items()}

    async def segments(
        self,
        *,
        store_id: UUID,
        start: datetime,
        end: datetime,
        role: str = "employee",
        shift_id: UUID | None = None,
        limit: int = 50_000,
    ) -> list[SegmentRow]:
        return await self._segment_rows(store_id, start, end, role, shift_id, limit)

    async def crossing_count(self, *, store_id: UUID, start: datetime, end: datetime) -> dict[str, int]:
        t = line_crossings
        stmt = (
            select(t.c.direction, t.c.role, func.count())
            .where(
                and_(
                    t.c.store_id == store_id,
                    t.c.ts >= ensure_aware(start),
                    t.c.ts < ensure_aware(end),
                    t.c.duplicate_of.is_(None),
                )
            )
            .group_by(t.c.direction, t.c.role)
        )
        out = {"in": 0, "out": 0, "employee_in": 0, "employee_out": 0}
        async with self.engine.connect() as conn:
            for direction, role, n in (await conn.execute(stmt)).all():
                key = direction if role != "employee" else f"employee_{direction}"
                out[key] = out.get(key, 0) + int(n)
        return out

    # ------------------------------------------------------------------ maintenance
    async def purge_before(self, *, store_ids: Sequence[UUID], before: datetime) -> dict[str, int]:
        if not store_ids:
            return {}
        counts: dict[str, int] = {}
        async with self.engine.begin() as conn:
            for table in ALL_TABLES:
                col = table.c[TIME_COLUMN[table.name]]
                res = await conn.execute(
                    delete(table).where(and_(table.c.store_id.in_(list(store_ids)), col < ensure_aware(before)))
                )
                counts[table.name] = int(res.rowcount or 0)
        return counts

    async def delete_range(self, *, store_ids: Sequence[UUID], start: datetime, end: datetime) -> None:
        if not store_ids:
            return
        async with self.engine.begin() as conn:
            for table in ALL_TABLES:
                col = table.c[TIME_COLUMN[table.name]]
                await conn.execute(
                    delete(table).where(
                        and_(table.c.store_id.in_(list(store_ids)), col >= ensure_aware(start), col < ensure_aware(end))
                    )
                )
