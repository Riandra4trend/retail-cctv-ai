"""Analytics on ClickHouse (production). Same results as :mod:`.sql_store`.

* Inserts pass ``insert_deduplication_token = msg_id`` so JetStream redeliveries never double
  count (tables enable ``non_replicated_deduplication_window``).
* Hour/day buckets are computed in ClickHouse with ``toTimeZone`` in the store's timezone and
  returned as epoch seconds; percentiles use ``quantilesExactInclusive`` (linear interpolation,
  identical to the SQL backend).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.messages import ActivitySegment, HeatmapGrid, LineCrossing, MetricPoint, TableSession, ZoneVisit
from cctv_contracts.schedule import validate_timezone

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
)
from .clickhouse_ddl import ddl_statements

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

_TZ_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")

_COLUMNS: dict[str, list[str]] = {
    "metric_rollups": [
        "store_id", "ts", "bucket_seconds", "metric", "camera_id", "zone_id", "zone_version",
        "avg", "min", "max", "last", "sum", "samples",
    ],
    "zone_visits": [
        "store_id", "zone_id", "zone_version", "camera_id", "track_id", "person_id", "role",
        "entered_at", "exited_at", "duration_seconds",
    ],
    "activity_segments": [
        "store_id", "track_id", "person_id", "camera_id", "role", "state", "started_at", "ended_at",
        "duration_seconds", "confidence", "zone_id", "assigned_zone_id", "in_assigned_zone", "shift_id",
    ],
    "line_crossings": [
        "store_id", "line_id", "zone_version", "camera_id", "counting_group", "direction", "ts",
        "track_id", "person_id", "role", "duplicate_of",
    ],
    "heatmap_cells": [
        "store_id", "bucket_start", "bucket_seconds", "space", "floor_id", "camera_id", "cell_size",
        "grid_w", "grid_h", "role", "ix", "iy", "value", "speed_sum",
    ],
    "table_sessions": [
        "store_id", "zone_id", "zone_version", "camera_id", "occupied_at", "vacated_at",
        "duration_seconds", "max_people",
    ],
}

_TIME_COLUMN = {
    "metric_rollups": "ts",
    "zone_visits": "entered_at",
    "activity_segments": "started_at",
    "line_crossings": "ts",
    "heatmap_cells": "bucket_start",
    "table_sessions": "occupied_at",
}


def _tz_literal(tz: str) -> str:
    validate_timezone(tz)
    if not _TZ_RE.match(tz):  # pragma: no cover - zoneinfo names always match
        raise ValueError(f"unsupported timezone {tz!r}")
    return f"'{tz}'"


def _naive_utc(dt: datetime) -> datetime:
    return ensure_aware(dt).replace(tzinfo=None)


def _as_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return ensure_aware(value)
    return datetime.fromtimestamp(float(value), UTC)


class ClickHouseAnalyticsStore:
    name = "clickhouse"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        database: str,
        secure: bool = False,
        apply_ddl: bool = True,
        client: Any = None,
    ) -> None:
        self._params = {
            "host": host,
            "port": port,
            "username": username,
            "password": password,
            "secure": secure,
        }
        self.database = database
        self.apply_ddl = apply_ddl
        self._client = client

    async def start(self) -> None:
        if self._client is None:
            import clickhouse_connect

            self._client = await clickhouse_connect.get_async_client(**self._params)
        if self.apply_ddl:
            for stmt in ddl_statements(self.database):
                await self._client.command(stmt)
        log.info("clickhouse analytics store ready (database %s)", self.database)

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.close()
            except Exception:  # pragma: no cover
                log.debug("clickhouse close failed", exc_info=True)

    @property
    def client(self) -> Any:
        if self._client is None:
            raise RuntimeError("ClickHouse store not started")
        return self._client

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:  # pragma: no cover - infrastructure
            _throttled_logger.warning("ClickHouse ping failed", exc_info=True)
            return False

    def _t(self, table: str) -> str:
        return f"{self.database}.{table}"

    async def _query(self, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        result = await self.client.query(sql, parameters=params)
        return [tuple(r) for r in result.result_rows]

    # ------------------------------------------------------------------ inserts
    async def _insert(self, table: str, rows: list[list[Any]], msg_id: UUID | None) -> int:
        if not rows:
            return 0
        settings = {"insert_deduplication_token": str(msg_id)} if msg_id else None
        await self.client.insert(self._t(table), rows, column_names=_COLUMNS[table], settings=settings)
        return len(rows)

    async def insert_metrics(
        self, store_id: UUID, bucket_seconds: int, points: Sequence[MetricPoint], msg_id: UUID | None = None, conn: Any = None
    ) -> int:
        rows = [
            [store_id, _naive_utc(p.ts), bucket_seconds, p.metric.value, p.camera_id, p.zone_id, p.zone_version,
             p.avg, p.min, p.max, p.last, p.sum, p.samples]
            for p in points
        ]
        return await self._insert("metric_rollups", rows, msg_id)

    async def insert_visits(self, store_id: UUID, visits: Sequence[ZoneVisit], msg_id: UUID | None = None, conn: Any = None) -> int:
        rows = [
            [store_id, v.zone_id, v.zone_version, v.camera_id, v.track_id, v.person_id, v.role.value,
             _naive_utc(v.entered_at), _naive_utc(v.exited_at), v.duration_seconds]
            for v in visits
        ]
        return await self._insert("zone_visits", rows, msg_id)

    async def insert_segments(
        self, store_id: UUID, segments: Sequence[ActivitySegment], msg_id: UUID | None = None, conn: Any = None
    ) -> int:
        rows = [
            [store_id, s.track_id, s.person_id, s.camera_id, s.role.value, s.state.value, _naive_utc(s.started_at),
             _naive_utc(s.ended_at), max(0.0, (s.ended_at - s.started_at).total_seconds()), s.confidence,
             s.zone_id, s.assigned_zone_id, s.in_assigned_zone, s.shift_id]
            for s in segments
        ]
        return await self._insert("activity_segments", rows, msg_id)

    async def insert_crossings(
        self, store_id: UUID, crossings: Sequence[LineCrossing], msg_id: UUID | None = None, conn: Any = None
    ) -> int:
        rows = [
            [store_id, c.line_id, c.zone_version, c.camera_id, c.counting_group, c.direction.value, _naive_utc(c.ts),
             c.track_id, c.person_id, c.role.value, c.duplicate_of]
            for c in crossings
        ]
        return await self._insert("line_crossings", rows, msg_id)

    async def insert_heatmaps(self, store_id: UUID, grids: Sequence[HeatmapGrid], msg_id: UUID | None = None, conn: Any = None) -> int:
        rows = [
            [store_id, _naive_utc(g.bucket_start), g.bucket_seconds, g.space, g.floor_id, g.camera_id, g.cell_size,
             g.grid_w, g.grid_h, g.role.value, c.ix, c.iy, c.value, c.speed_sum]
            for g in grids
            for c in g.cells
            if c.value > 0
        ]
        return await self._insert("heatmap_cells", rows, msg_id)

    async def insert_tables(self, store_id: UUID, sessions: Sequence[TableSession], msg_id: UUID | None = None, conn: Any = None) -> int:
        rows = [
            [store_id, s.zone_id, s.zone_version, s.camera_id, _naive_utc(s.occupied_at), _naive_utc(s.vacated_at),
             s.duration_seconds, s.max_people]
            for s in sessions
        ]
        return await self._insert("table_sessions", rows, msg_id)

    async def bulk_insert(self, table: str, rows: list[dict[str, Any]]) -> int:
        cols = _COLUMNS[table]
        data: list[list[Any]] = []
        for r in rows:
            if table == "activity_segments":
                r.setdefault("duration_seconds", max(0.0, (r["ended_at"] - r["started_at"]).total_seconds()))
            data.append([_naive_utc(r[c]) if isinstance(r.get(c), datetime) else r.get(c) for c in cols])
        for i in range(0, len(data), 50_000):
            await self.client.insert(self._t(table), data[i : i + 50_000], column_names=cols)
        return len(data)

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
        tzl = _tz_literal(tz)
        if bucket == "15m":
            bexpr = "toUnixTimestamp(toStartOfFifteenMinutes(ts))"
        elif bucket == "1h":
            bexpr = f"toUnixTimestamp(toStartOfHour(toTimeZone(ts, {tzl})))"
        else:
            bexpr = f"toUnixTimestamp(toStartOfDay(toTimeZone(ts, {tzl})))"
        where = [
            "store_id IN {store_ids:Array(UUID)}",
            "metric IN {metrics:Array(String)}",
            "ts >= {start:DateTime64(3)}",
            "ts < {end:DateTime64(3)}",
        ]
        params: dict[str, Any] = {
            "store_ids": list(store_ids),
            "metrics": list(metrics),
            "start": _naive_utc(start),
            "end": _naive_utc(end),
        }
        if store_level:
            where.append("zone_id IS NULL")
        elif zone_ids is not None:
            if not zone_ids:
                return []
            where.append("zone_id IN {zone_ids:Array(UUID)}")
            params["zone_ids"] = list(zone_ids)
        sql = (
            f"SELECT store_id, zone_id, metric, {bexpr} AS b, sum(sum), sum(avg), count(), max(max), min(min) "
            f"FROM {self._t('metric_rollups')} WHERE {' AND '.join(where)} "
            "GROUP BY store_id, zone_id, metric, b ORDER BY store_id, zone_id, metric, b"
        )
        rows = await self._query(sql, params)
        return [
            RollupRow(r[0], r[1], r[2], _as_utc(r[3]), float(r[4]), float(r[5]), int(r[6]), float(r[7]), float(r[8]))
            for r in rows
        ]

    async def metric_peak(
        self, *, store_id: UUID, metric: str, start: datetime, end: datetime, zone_id: UUID | None = None
    ) -> tuple[float, datetime] | None:
        zone_cond = "zone_id = {zone_id:UUID}" if zone_id is not None else "zone_id IS NULL"
        sql = (
            f"SELECT max, toUnixTimestamp64Milli(ts) FROM {self._t('metric_rollups')} "
            "WHERE store_id = {store_id:UUID} AND metric = {metric:String} "
            "AND ts >= {start:DateTime64(3)} AND ts < {end:DateTime64(3)} "
            f"AND {zone_cond} ORDER BY max DESC, ts ASC LIMIT 1"
        )
        params: dict[str, Any] = {"store_id": store_id, "metric": metric, "start": _naive_utc(start), "end": _naive_utc(end)}
        if zone_id is not None:
            params["zone_id"] = zone_id
        rows = await self._query(sql, params)
        if not rows:
            return None
        return float(rows[0][0]), datetime.fromtimestamp(int(rows[0][1]) / 1000, UTC)

    async def latest_values(self, *, store_id: UUID, since: datetime) -> list[LatestValue]:
        sql = (
            f"SELECT zone_id, metric, argMax(last, ts), toUnixTimestamp64Milli(max(ts)) FROM {self._t('metric_rollups')} "
            "WHERE store_id = {store_id:UUID} AND ts >= {since:DateTime64(3)} GROUP BY zone_id, metric"
        )
        rows = await self._query(sql, {"store_id": store_id, "since": _naive_utc(since)})
        return [LatestValue(r[0], r[1], float(r[2]), datetime.fromtimestamp(int(r[3]) / 1000, UTC)) for r in rows]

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
        where = ["store_id = {store_id:UUID}", "entered_at >= {start:DateTime64(3)}", "entered_at < {end:DateTime64(3)}"]
        params: dict[str, Any] = {"store_id": store_id, "start": _naive_utc(start), "end": _naive_utc(end)}
        if zone_ids is not None:
            if not zone_ids:
                return [VisitStat(None, 0, None, None, None)] if overall else []
            where.append("zone_id IN {zone_ids:Array(UUID)}")
            params["zone_ids"] = list(zone_ids)
        if role:
            where.append("role = {role:String}")
            params["role"] = role
        group = "" if overall else "GROUP BY zone_id"
        key = "NULL" if overall else "zone_id"
        sql = (
            f"SELECT {key}, count(), quantilesExactInclusive(0.5, 0.9)(duration_seconds), avg(duration_seconds) "
            f"FROM {self._t('zone_visits')} WHERE {' AND '.join(where)} {group}"
        )
        rows = await self._query(sql, params)
        out: list[VisitStat] = []
        for r in rows:
            n = int(r[1])
            q = list(r[2]) if r[2] is not None else []
            out.append(
                VisitStat(
                    None if overall else r[0],
                    n,
                    float(q[0]) if n and q else None,
                    float(q[1]) if n and len(q) > 1 else None,
                    float(r[3]) if n else None,
                )
            )
        if overall and not out:
            out.append(VisitStat(None, 0, None, None, None))
        return out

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
        where = ["bucket_start >= {start:DateTime64(3)}", "bucket_start < {end:DateTime64(3)}"]
        params: dict[str, Any] = {"start": _naive_utc(start), "end": _naive_utc(end)}
        if floor_id is not None:
            where += ["space = 'floor'", "floor_id = {floor_id:UUID}"]
            params["floor_id"] = floor_id
        elif camera_id is not None:
            where += ["space = 'image'", "camera_id = {camera_id:UUID}"]
            params["camera_id"] = camera_id
        else:
            return None
        if role:
            where.append("role = {role:String}")
            params["role"] = role
        if store_id is not None:
            where.insert(0, "store_id = {store_id:UUID}")
            params["store_id"] = store_id
        cond = " AND ".join(where)
        meta = await self._query(
            f"SELECT space, cell_size, grid_w, grid_h FROM {self._t('heatmap_cells')} WHERE {cond} "
            "ORDER BY bucket_start DESC LIMIT 1",
            params,
        )
        if not meta:
            return None
        agg = HeatmapAgg(space=meta[0][0], cell_size=float(meta[0][1]), grid_w=int(meta[0][2]), grid_h=int(meta[0][3]))
        rows = await self._query(
            f"SELECT ix, iy, sum(value), sum(speed_sum) FROM {self._t('heatmap_cells')} WHERE {cond} GROUP BY ix, iy",
            params,
        )
        for ix, iy, value, speed in rows:
            if int(ix) < agg.grid_w and int(iy) < agg.grid_h:
                agg.cells.append((int(ix), int(iy), float(value), float(speed)))
        return agg

    async def table_stats(self, *, store_id: UUID, start: datetime, end: datetime) -> list[TableStat]:
        rows = await self._query(
            f"SELECT zone_id, count(), sum(duration_seconds), avg(duration_seconds) FROM {self._t('table_sessions')} "
            "WHERE store_id = {store_id:UUID} AND occupied_at >= {start:DateTime64(3)} AND occupied_at < {end:DateTime64(3)} "
            "GROUP BY zone_id",
            {"store_id": store_id, "start": _naive_utc(start), "end": _naive_utc(end)},
        )
        return [TableStat(r[0], int(r[1]), float(r[2]), float(r[3]) if int(r[1]) else None) for r in rows]

    async def segment_totals(
        self, *, store_id: UUID, start: datetime, end: datetime, group_by: GroupBy, tz: str, role: str = "employee"
    ) -> tuple[list[SegmentAgg], dict[str | None, int]]:
        if group_by == "shift":
            key = "ifNull(toString(shift_id), '')"
        elif group_by == "zone":
            key = "ifNull(toString(coalesce(assigned_zone_id, zone_id)), '')"
        elif group_by == "day":
            key = f"toString(toDate(toTimeZone(greatest(started_at, {{start:DateTime64(3)}}), {_tz_literal(tz)})))"
        else:
            key = "''"
        track = "if(person_id IS NULL OR person_id = '', concat(toString(camera_id), ':', track_id), person_id)"
        overlap = (
            "greatest(0, dateDiff('millisecond', greatest(started_at, {start:DateTime64(3)}), "
            "least(ended_at, {end:DateTime64(3)}))) / 1000.0"
        )
        cond = (
            "store_id = {store_id:UUID} AND role = {role:String} AND started_at < {end:DateTime64(3)} "
            "AND ended_at > {start:DateTime64(3)}"
        )
        params = {"store_id": store_id, "role": role, "start": _naive_utc(start), "end": _naive_utc(end)}
        rows = await self._query(
            f"SELECT {key} AS k, state, sum({overlap}) FROM {self._t('activity_segments')} WHERE {cond} GROUP BY k, state",
            params,
        )
        tracks = await self._query(
            f"SELECT {key} AS k, uniqExact({track}) FROM {self._t('activity_segments')} WHERE {cond} GROUP BY k",
            params,
        )
        aggs = [SegmentAgg(r[0] or None, r[1], float(r[2])) for r in rows if float(r[2]) > 0]
        return aggs, {(r[0] or None): int(r[1]) for r in tracks}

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
        where = (
            "store_id = {store_id:UUID} AND role = {role:String} AND started_at < {end:DateTime64(3)} "
            "AND ended_at > {start:DateTime64(3)}"
        )
        params: dict[str, Any] = {"store_id": store_id, "role": role, "start": _naive_utc(start), "end": _naive_utc(end), "limit": limit}
        if shift_id is not None:
            where += " AND shift_id = {shift_id:UUID}"
            params["shift_id"] = shift_id
        rows = await self._query(
            "SELECT track_id, person_id, camera_id, role, state, toUnixTimestamp64Milli(started_at), "
            "toUnixTimestamp64Milli(ended_at), confidence, zone_id, assigned_zone_id, in_assigned_zone, shift_id "
            f"FROM {self._t('activity_segments')} WHERE {where} ORDER BY started_at LIMIT {{limit:UInt32}}",
            params,
        )
        return [
            SegmentRow(
                r[0], r[1], r[2], r[3], r[4],
                datetime.fromtimestamp(int(r[5]) / 1000, UTC),
                datetime.fromtimestamp(int(r[6]) / 1000, UTC),
                float(r[7]), r[8], r[9], r[10], r[11],
            )
            for r in rows
        ]

    async def crossing_count(self, *, store_id: UUID, start: datetime, end: datetime) -> dict[str, int]:
        rows = await self._query(
            f"SELECT direction, role, count() FROM {self._t('line_crossings')} WHERE store_id = {{store_id:UUID}} "
            "AND ts >= {start:DateTime64(3)} AND ts < {end:DateTime64(3)} AND duplicate_of IS NULL GROUP BY direction, role",
            {"store_id": store_id, "start": _naive_utc(start), "end": _naive_utc(end)},
        )
        out = {"in": 0, "out": 0, "employee_in": 0, "employee_out": 0}
        for direction, role, n in rows:
            k = direction if role != "employee" else f"employee_{direction}"
            out[k] = out.get(k, 0) + int(n)
        return out

    # ------------------------------------------------------------------ maintenance
    async def purge_before(self, *, store_ids: Sequence[UUID], before: datetime) -> dict[str, int]:
        if not store_ids:
            return {}
        counts: dict[str, int] = {}
        for table, col in _TIME_COLUMN.items():
            params = {"store_ids": list(store_ids), "before": _naive_utc(before)}
            n = await self._query(
                f"SELECT count() FROM {self._t(table)} WHERE store_id IN {{store_ids:Array(UUID)}} AND {col} < {{before:DateTime64(3)}}",
                params,
            )
            counts[table] = int(n[0][0]) if n else 0
            if counts[table]:
                await self.client.command(
                    f"ALTER TABLE {self._t(table)} DELETE WHERE store_id IN {{store_ids:Array(UUID)}} AND {col} < {{before:DateTime64(3)}}",
                    parameters=params,
                )
        return counts

    async def delete_range(self, *, store_ids: Sequence[UUID], start: datetime, end: datetime) -> None:
        if not store_ids:
            return
        for table, col in _TIME_COLUMN.items():
            await self.client.command(
                f"ALTER TABLE {self._t(table)} DELETE WHERE store_id IN {{store_ids:Array(UUID)}} "
                f"AND {col} >= {{start:DateTime64(3)}} AND {col} < {{end:DateTime64(3)}}",
                parameters={"store_ids": list(store_ids), "start": _naive_utc(start), "end": _naive_utc(end)},
                settings={"mutations_sync": 1},
            )
