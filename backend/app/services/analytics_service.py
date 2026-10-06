"""Analytics endpoints logic (CV-FR-50..64, 73) on top of the analytics store.

Time buckets align to the store's local timezone; returned ``ts`` values are bucket starts in
UTC. Counts are zero-filled; averages are only returned for buckets that have data, and empty
data yields ``null``s rather than errors.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.schedule import TimeWindow, get_zone, to_local

from app.errors import BadRequest
from app.models import AlertDelivery, Event, Floor, ManualCount, Store, Zone

from .analytics.base import Bucket, iter_buckets, local_day_start, percentile

if TYPE_CHECKING:
    from app.context import AppContext

TRAFFIC_METRICS = ("entries", "exits", "employee_entries", "employee_exits")
MAX_BUCKETS = 20_000


def _check_buckets(start: datetime, end: datetime, bucket: Bucket) -> None:
    seconds = {"15m": 900, "1h": 3600, "1d": 86400}[bucket]
    if (end - start).total_seconds() / seconds > MAX_BUCKETS:
        raise BadRequest("too many buckets for this range; use a larger bucket")


def local_days(start: datetime, end: datetime, tz: str) -> list[date]:
    return [to_local(ts, tz).date() for ts in iter_buckets(start, end, "1d", tz)]


# ------------------------------------------------------------------ traffic
async def traffic(ctx: AppContext, stores: list[Store], start: datetime, end: datetime, bucket: Bucket) -> dict[str, Any]:
    _check_buckets(start, end, bucket)
    series: list[dict[str, Any]] = []
    totals: list[dict[str, Any]] = []
    for store in stores:
        rows = await ctx.analytics.rollups(
            store_ids=[store.id], metrics=TRAFFIC_METRICS, start=start, end=end, bucket=bucket, tz=store.timezone, store_level=True
        )
        by_ts: dict[datetime, dict[str, float]] = defaultdict(dict)
        for r in rows:
            by_ts[r.ts][r.metric] = by_ts[r.ts].get(r.metric, 0.0) + r.sum
        points = []
        for ts in iter_buckets(start, end, bucket, store.timezone):
            vals = by_ts.get(ts, {})
            points.append(
                {
                    "ts": ts,
                    "entries": int(round(vals.get("entries", 0))),
                    "exits": int(round(vals.get("exits", 0))),
                    "employee_entries": int(round(vals.get("employee_entries", 0))),
                    "employee_exits": int(round(vals.get("employee_exits", 0))),
                }
            )
        series.append({"store_id": store.id, "points": points})
        totals.append(
            {
                "store_id": store.id,
                "entries": int(round(sum(r.sum for r in rows if r.metric == "entries"))),
                "exits": int(round(sum(r.sum for r in rows if r.metric == "exits"))),
            }
        )
    return {"bucket": bucket, "series": series, "totals": totals}


async def entries_total(ctx: AppContext, store: Store, start: datetime, end: datetime) -> int:
    rows = await ctx.analytics.rollups(
        store_ids=[store.id], metrics=["entries"], start=start, end=end, bucket="1d", tz=store.timezone, store_level=True
    )
    return int(round(sum(r.sum for r in rows)))


async def daily_entries(ctx: AppContext, store: Store, start: datetime, end: datetime) -> dict[date, int]:
    rows = await ctx.analytics.rollups(
        store_ids=[store.id], metrics=["entries"], start=start, end=end, bucket="1d", tz=store.timezone, store_level=True
    )
    out = {d: 0 for d in local_days(start, end, store.timezone)}
    for r in rows:
        d = to_local(r.ts, store.timezone).date()
        out[d] = out.get(d, 0) + int(round(r.sum))
    return out


# ------------------------------------------------------------------ occupancy
async def occupancy(
    ctx: AppContext, store: Store, zone: Zone | None, start: datetime, end: datetime, bucket: Bucket
) -> dict[str, Any]:
    _check_buckets(start, end, bucket)
    if zone is not None:
        rows = await ctx.analytics.rollups(
            store_ids=[store.id], metrics=["occupancy"], start=start, end=end, bucket=bucket, tz=store.timezone, zone_ids=[zone.id]
        )
        peak = await ctx.analytics.metric_peak(store_id=store.id, metric="occupancy", start=start, end=end, zone_id=zone.id)
        capacity = zone.capacity
    else:
        rows = await ctx.analytics.rollups(
            store_ids=[store.id], metrics=["store_occupancy"], start=start, end=end, bucket=bucket, tz=store.timezone, store_level=True
        )
        peak = await ctx.analytics.metric_peak(store_id=store.id, metric="store_occupancy", start=start, end=end)
        capacity = store.capacity
    points = [{"ts": r.ts, "avg": round(r.avg, 2), "max": round(r.max, 2)} for r in sorted(rows, key=lambda r: r.ts)]
    return {
        "points": points,
        "peak": {"value": peak[0], "ts": peak[1]} if peak else None,
        "capacity": capacity,
    }


async def avg_metric(
    ctx: AppContext, store: Store, metric: str, start: datetime, end: datetime, *, zone_ids: list[uuid.UUID] | None = None, store_level: bool = False
) -> float | None:
    rows = await ctx.analytics.rollups(
        store_ids=[store.id], metrics=[metric], start=start, end=end, bucket="1d", tz=store.timezone, zone_ids=zone_ids, store_level=store_level
    )
    n = sum(r.n for r in rows)
    if not n:
        return None
    return sum(r.avg_sum for r in rows) / n


async def avg_occupancy_pct(ctx: AppContext, store: Store, start: datetime, end: datetime) -> float | None:
    pct = await avg_metric(ctx, store, "occupancy_pct", start, end, store_level=True)
    if pct is not None:
        return round(pct, 1)
    if store.capacity:
        occ = await avg_metric(ctx, store, "store_occupancy", start, end, store_level=True)
        if occ is not None:
            return round(100.0 * occ / store.capacity, 1)
    return None


# ------------------------------------------------------------------ dwell
async def store_zones(session: AsyncSession, store_id: uuid.UUID, *, include_inactive: bool = False) -> list[Zone]:
    stmt = select(Zone).where(Zone.store_id == store_id)
    if not include_inactive:
        stmt = stmt.where(Zone.active.is_(True))
    return list((await session.execute(stmt.order_by(Zone.name))).scalars())


async def dwell(
    ctx: AppContext,
    session: AsyncSession,
    store: Store,
    start: datetime,
    end: datetime,
    *,
    zone_ids: list[uuid.UUID] | None = None,
    role: str | None = "customer",
) -> list[dict[str, Any]]:
    zones = [z for z in await store_zones(session, store.id, include_inactive=True) if z.type != "entrance_line"]
    if zone_ids is not None:
        wanted = set(zone_ids)
        zones = [z for z in zones if z.id in wanted]
    else:
        zones = [z for z in zones if z.active]
    stats = {s.zone_id: s for s in await ctx.analytics.visit_stats(store_id=store.id, start=start, end=end, zone_ids=[z.id for z in zones], role=role)}
    out = []
    for z in zones:
        s = stats.get(z.id)
        out.append(
            {
                "zone_id": z.id,
                "zone_name": z.name,
                "zone_type": z.type,
                "visits": s.visits if s else 0,
                "median_seconds": _r(s.median_seconds) if s else None,
                "p90_seconds": _r(s.p90_seconds) if s else None,
                "avg_seconds": _r(s.avg_seconds) if s else None,
            }
        )
    return out


async def median_dwell(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime) -> float | None:
    """Median customer dwell: seating zones when the store has them, otherwise all area zones."""
    all_zones = [z for z in await store_zones(session, store.id, include_inactive=True) if z.type != "entrance_line"]
    zones = [z.id for z in all_zones if z.type == "seating"] or [z.id for z in all_zones]
    if not zones:
        return None
    stats = await ctx.analytics.visit_stats(store_id=store.id, start=start, end=end, zone_ids=zones, role="customer", overall=True)
    return _r(stats[0].median_seconds) if stats else None


def _r(v: float | None, nd: int = 1) -> float | None:
    return round(v, nd) if v is not None else None


# ------------------------------------------------------------------ heatmap
async def heatmap(
    ctx: AppContext,
    *,
    store: Store,
    floor: Floor | None,
    camera_id: uuid.UUID | None,
    start: datetime,
    end: datetime,
    role: str | None,
    plan_url: str | None,
) -> dict[str, Any]:
    agg = await ctx.analytics.heatmap(
        start=start, end=end, floor_id=floor.id if floor else None, camera_id=None if floor else camera_id, role=role, store_id=store.id
    )
    if floor is not None:
        cell = agg.cell_size if agg else 0.5
        grid_w = agg.grid_w if agg else max(1, math.ceil(floor.width_m / cell))
        grid_h = agg.grid_h if agg else max(1, math.ceil(floor.height_m / cell))
        space = "floor"
    else:
        cell = agg.cell_size if agg else 1 / 64
        grid_w = agg.grid_w if agg else 64
        grid_h = agg.grid_h if agg else 36
        space = "image"
    cells = []
    total = 0.0
    max_value = 0.0
    for ix, iy, value, speed_sum in (agg.cells if agg else []):
        total += value
        max_value = max(max_value, value)
        cells.append({"ix": ix, "iy": iy, "value": round(value, 2), "avg_speed": round(speed_sum / value, 3) if value > 0 and speed_sum > 0 else None})
    cells.sort(key=lambda c: (c["iy"], c["ix"]))
    return {
        "space": space,
        "floor_id": floor.id if floor else None,
        "camera_id": None if floor else camera_id,
        "cell_size": cell,
        "grid_w": grid_w,
        "grid_h": grid_h,
        "cells": cells,
        "max_value": round(max_value, 2),
        "total_person_seconds": round(total, 1),
        "plan_url": plan_url if floor else None,
        "width_m": floor.width_m if floor else None,
        "height_m": floor.height_m if floor else None,
    }


# ------------------------------------------------------------------ queues
async def queues(
    ctx: AppContext, session: AsyncSession, store: Store, zone: Zone | None, start: datetime, end: datetime, bucket: Bucket
) -> list[dict[str, Any]]:
    _check_buckets(start, end, bucket)
    zones = [zone] if zone is not None else [z for z in await store_zones(session, store.id) if z.type == "queue"]
    if not zones:
        return []
    rows = await ctx.analytics.rollups(
        store_ids=[store.id],
        metrics=["queue_length", "queue_wait_seconds"],
        start=start,
        end=end,
        bucket=bucket,
        tz=store.timezone,
        zone_ids=[z.id for z in zones],
    )
    by_zone: dict[uuid.UUID, dict[datetime, dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        if r.zone_id is None:
            continue
        by_zone[r.zone_id].setdefault(r.ts, {})[r.metric] = r
    out = []
    for z in zones:
        pts = []
        for ts in sorted(by_zone.get(z.id, {})):
            vals = by_zone[z.id][ts]
            ql = vals.get("queue_length")
            qw = vals.get("queue_wait_seconds")
            pts.append(
                {
                    "ts": ts,
                    "avg_length": round(ql.avg, 2) if ql else 0.0,
                    "max_length": round(ql.max, 2) if ql else 0.0,
                    "avg_wait_seconds": round(qw.avg, 1) if qw else None,
                }
            )
        out.append({"zone_id": z.id, "zone_name": z.name, "points": pts})
    return out


async def avg_queue_wait(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime) -> float | None:
    zone_ids = [z.id for z in await store_zones(session, store.id, include_inactive=True) if z.type == "queue"]
    if not zone_ids:
        return None
    v = await avg_metric(ctx, store, "queue_wait_seconds", start, end, zone_ids=zone_ids)
    return round(v, 1) if v is not None else None


# ------------------------------------------------------------------ peak days / hours
async def peak_days(ctx: AppContext, store: Store, start: datetime, end: datetime) -> dict[str, Any]:
    tz = store.timezone
    per_day = await daily_entries(ctx, store, start, end)
    days = [{"date": d, "weekday": d.weekday(), "entries": n} for d, n in sorted(per_day.items())]
    weekday_counts: dict[int, list[int]] = defaultdict(list)
    for d, n in per_day.items():
        weekday_counts[d.weekday()].append(n)
    weekday_avg = [
        {"weekday": wd, "avg_entries": round(sum(v) / len(v), 1)} for wd, v in sorted(weekday_counts.items()) if v
    ]
    hourly = await ctx.analytics.rollups(
        store_ids=[store.id], metrics=["entries"], start=start, end=end, bucket="1h", tz=tz, store_level=True
    )
    hour_totals: dict[tuple[int, int], float] = defaultdict(float)
    for r in hourly:
        local = to_local(r.ts, tz)
        hour_totals[(local.weekday(), local.hour)] += r.sum
    peak_hours = [
        {"weekday": wd, "hour": h, "avg_entries": round(total / max(1, len(weekday_counts.get(wd, []))), 1)}
        for (wd, h), total in hour_totals.items()
        if total > 0
    ]
    peak_hours.sort(key=lambda p: (-p["avg_entries"], p["weekday"], p["hour"]))
    return {"days": days, "weekday_avg": weekday_avg, "peak_hours": peak_hours}


async def traffic_by_hour(ctx: AppContext, store: Store, start: datetime, end: datetime) -> list[dict[str, Any]]:
    tz = store.timezone
    n_days = max(1, len(local_days(start, end, tz)))
    rows = await ctx.analytics.rollups(store_ids=[store.id], metrics=["entries"], start=start, end=end, bucket="1h", tz=tz, store_level=True)
    totals: dict[int, float] = defaultdict(float)
    for r in rows:
        totals[to_local(r.ts, tz).hour] += r.sum
    return [{"hour": h, "avg_entries": round(totals.get(h, 0.0) / n_days, 1), "total_entries": int(round(totals.get(h, 0.0)))} for h in range(24)]


# ------------------------------------------------------------------ tables
def open_seconds(store: Store, start: datetime, end: datetime) -> float:
    """Seconds inside opening hours within ``[start, end)`` (whole range when no hours set)."""
    windows = [TimeWindow.model_validate(w) for w in (store.opening_hours or [])]
    if not windows:
        return (end - start).total_seconds()
    zone = get_zone(store.timezone)
    total = 0.0
    cur = start
    step = timedelta(minutes=15)
    while cur < end:
        nxt = min(end, cur + step)
        if any(w.contains(cur.astimezone(zone)) for w in windows):
            total += (nxt - cur).total_seconds()
        cur = nxt
    return total


async def tables(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime) -> list[dict[str, Any]]:
    zones = [z for z in await store_zones(session, store.id) if z.is_table]
    stats = {s.zone_id: s for s in await ctx.analytics.table_stats(store_id=store.id, start=start, end=end)}
    n_days = max(1, len(local_days(start, end, store.timezone)))
    open_s = open_seconds(store, start, end)
    out = []
    for z in zones:
        s = stats.get(z.id)
        out.append(
            {
                "zone_id": z.id,
                "zone_name": z.name,
                "sessions": s.sessions if s else 0,
                "avg_session_seconds": _r(s.avg_seconds) if s else None,
                "occupancy_pct": round(min(100.0, 100.0 * s.total_seconds / open_s), 1) if s and open_s > 0 else (0.0 if open_s > 0 else None),
                "turnover_per_day": round(s.sessions / n_days, 2) if s else 0.0,
            }
        )
    return out


# ------------------------------------------------------------------ events / KPIs
async def precision(session: AsyncSession, store_ids: list[uuid.UUID], start: datetime, end: datetime, severities: tuple[str, ...] | None = None) -> float | None:
    stmt = (
        select(Event.status, func.count())
        .where(Event.store_id.in_(store_ids), Event.triggered_at >= start, Event.triggered_at < end, Event.status.in_(("resolved", "false_positive")))
        .group_by(Event.status)
    )
    if severities:
        stmt = stmt.where(Event.severity.in_(severities))
    counts = {s: int(n) for s, n in (await session.execute(stmt)).all()}
    resolved, fp = counts.get("resolved", 0), counts.get("false_positive", 0)
    return round(resolved / (resolved + fp), 4) if resolved + fp else None


async def alert_latency_p95(session: AsyncSession, store_ids: list[uuid.UUID], start: datetime, end: datetime) -> float | None:
    """p95 over events of the first successful delivery latency (triggered_at -> notification)."""
    rows = (
        await session.execute(
            select(AlertDelivery.event_id, func.min(AlertDelivery.latency_ms))
            .join(Event, Event.id == AlertDelivery.event_id)
            .where(
                AlertDelivery.store_id.in_(store_ids),
                AlertDelivery.kind == "opened",
                AlertDelivery.status == "sent",
                AlertDelivery.latency_ms.is_not(None),
                Event.triggered_at >= start,
                Event.triggered_at < end,
            )
            .group_by(AlertDelivery.event_id)
        )
    ).all()
    values = [float(v) for _, v in rows if v is not None]
    p = percentile(values, 0.95)
    return round(p, 1) if p is not None else None


async def kpis(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime) -> dict[str, Any]:
    status_counts = {
        s: int(n)
        for s, n in (
            await session.execute(
                select(Event.status, func.count())
                .where(Event.store_id == store.id, Event.triggered_at >= start, Event.triggered_at < end)
                .group_by(Event.status)
            )
        ).all()
    }
    counts = await manual_counts(ctx, session, store, start=start, end=end)
    paired = [(c["entries"], c["auto_entries"]) for c in counts if c["auto_entries"] is not None and c["entries"] > 0]
    error_pct = None
    if paired:
        manual = sum(m for m, _ in paired)
        auto = sum(a for _, a in paired)
        error_pct = round(100.0 * (auto - manual) / manual, 2) if manual else None
    queue_change = None
    if end - start >= timedelta(days=2):
        window = min(timedelta(days=7), (end - start) / 2)
        first = await avg_queue_wait(ctx, session, store, start, start + window)
        last = await avg_queue_wait(ctx, session, store, end - window, end)
        if first and last is not None and first > 0:
            queue_change = round(100.0 * (last - first) / first, 1)
    return {
        "alert_precision": await precision(session, [store.id], start, end, ("high", "critical")),
        "alert_latency_p95_ms": await alert_latency_p95(session, [store.id], start, end),
        "entry_count_error_pct": error_pct,
        "queue_wait_change_pct": queue_change,
        "events_total": sum(status_counts.values()),
        "events_reviewed": status_counts.get("resolved", 0) + status_counts.get("false_positive", 0),
    }


async def manual_counts(
    ctx: AppContext, session: AsyncSession, store: Store, *, start: datetime | None = None, end: datetime | None = None
) -> list[dict[str, Any]]:
    stmt = select(ManualCount).where(ManualCount.store_id == store.id)
    rows = list((await session.execute(stmt.order_by(ManualCount.date.desc()))).scalars())
    if start is not None and end is not None:
        lo, hi = to_local(start, store.timezone).date(), to_local(end, store.timezone).date()
        rows = [r for r in rows if lo <= r.date <= hi]
    if not rows:
        return []
    first = min(r.date for r in rows)
    last = max(r.date for r in rows)
    zone = get_zone(store.timezone)
    range_start = datetime.combine(first, datetime.min.time(), tzinfo=zone)
    range_end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    per_day = await daily_entries(ctx, store, range_start.astimezone(get_zone("UTC")), range_end.astimezone(get_zone("UTC")))
    has_data = await _has_rollups(ctx, store, range_start, range_end)
    out = []
    for r in rows:
        auto = per_day.get(r.date) if has_data else None
        out.append(
            {
                "id": r.id,
                "store_id": r.store_id,
                "date": r.date,
                "entries": r.entries,
                "auto_entries": auto,
                "error_pct": round(100.0 * (auto - r.entries) / r.entries, 2) if auto is not None and r.entries > 0 else None,
                "note": r.note,
                "created_by": r.created_by,
            }
        )
    return out


async def _has_rollups(ctx: AppContext, store: Store, start: datetime, end: datetime) -> bool:
    rows = await ctx.analytics.rollups(
        store_ids=[store.id], metrics=["entries", "store_occupancy"], start=start, end=end, bucket="1d", tz=store.timezone, store_level=True
    )
    return bool(rows)


def today_range(store: Store, now: datetime) -> tuple[datetime, datetime]:
    return local_day_start(now, store.timezone), now
