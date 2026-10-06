"""Store dashboard (CV-FR-91).

Live numbers come from the latest ``LiveStateMessage`` when it is younger than 30 s; otherwise
from the latest per-minute rollups. Open alerts and camera counts come from the database, and
the traffic chart covers the last 12 hourly buckets (store-local hours).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Camera, EdgeDevice, Event, Shift, Store, Zone, utcnow

from .analytics.base import bucket_start, iter_buckets, local_day_start
from .views import combined_edge_status

if TYPE_CHECKING:
    from app.context import AppContext

OPEN_STATUSES = ("new", "acknowledged")


async def open_alerts(session: AsyncSession, store_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    out: dict[uuid.UUID, dict[str, Any]] = {sid: {"total": 0, "by_severity": {}} for sid in store_ids}
    if not store_ids:
        return out
    rows = (
        await session.execute(
            select(Event.store_id, Event.severity, func.count())
            .where(Event.store_id.in_(store_ids), Event.status.in_(OPEN_STATUSES))
            .group_by(Event.store_id, Event.severity)
        )
    ).all()
    for sid, sev, n in rows:
        out[sid]["total"] += int(n)
        out[sid]["by_severity"][sev] = int(n)
    return out


def camera_counts(cameras: list[Camera]) -> dict[str, int]:
    enabled = [c for c in cameras if c.enabled]
    online = sum(1 for c in enabled if c.status == "online")
    degraded = sum(1 for c in enabled if c.status == "degraded")
    return {"total": len(enabled), "online": online, "degraded": degraded, "offline": len(enabled) - online - degraded}


def _pct(value: float, capacity: int | None) -> float | None:
    if not capacity:
        return None
    return round(100.0 * value / capacity, 1)


async def build_dashboard(ctx: AppContext, session: AsyncSession, store_id: uuid.UUID) -> dict[str, Any] | None:
    store = await session.get(Store, store_id)
    if store is None or store.deleted_at is not None:
        return None
    now = utcnow()
    tz = store.timezone
    devices = (await session.execute(select(EdgeDevice).where(EdgeDevice.store_id == store.id, EdgeDevice.revoked_at.is_(None)))).scalars().all()
    edge_online = combined_edge_status(devices) == "online"
    cameras = list((await session.execute(select(Camera).where(Camera.store_id == store.id, Camera.deleted_at.is_(None)))).scalars())
    zones = list(
        (await session.execute(select(Zone).where(Zone.store_id == store.id, Zone.active.is_(True)).order_by(Zone.name))).scalars()
    )
    zone_by_id = {z.id: z for z in zones}
    alerts = (await open_alerts(session, [store.id]))[store.id]

    live = ctx.live_state.get(store.id, ctx.settings.live_state_max_age_seconds)
    day_start = local_day_start(now, tz)
    analytics = ctx.analytics

    occupancy = 0
    occupancy_pct: float | None = None
    peak_today = 0
    peak_today_at = None
    entries_today = exits_today = 0
    employees_present = customers_present = 0
    staff_coverage: float | None = None
    zone_rows: list[dict[str, Any]] = []
    queues: list[dict[str, Any]] = []

    if live is not None:
        as_of = live.ts
        occupancy = live.occupancy
        occupancy_pct = live.occupancy_pct if live.occupancy_pct is not None else _pct(live.occupancy, store.capacity)
        peak_today, peak_today_at = live.peak_today, live.peak_today_at
        entries_today, exits_today = live.entries_today, live.exits_today
        employees_present, customers_present = live.employees_present, live.customers_present
        staff_coverage = live.staff_coverage_pct
        for zs in live.zones:
            z = zone_by_id.get(zs.zone_id)
            if z is None or z.type == "entrance_line":
                continue
            zone_rows.append(
                {
                    "zone_id": z.id,
                    "zone_name": z.name,
                    "type": z.type,
                    "occupancy": zs.occupancy,
                    "employees": zs.employees,
                    "customers": zs.customers,
                    "capacity": z.capacity,
                    "pct": zs.occupancy_pct if zs.occupancy_pct is not None else _pct(zs.occupancy, z.capacity),
                }
            )
            if z.type == "queue":
                queues.append(
                    {"zone_id": z.id, "zone_name": z.name, "length": zs.queue_length or 0, "wait_seconds": zs.queue_wait_seconds}
                )
    else:
        as_of = now
        latest = await analytics.latest_values(store_id=store.id, since=now - timedelta(minutes=10))
        store_vals = {lv.metric: lv for lv in latest if lv.zone_id is None}
        if latest:
            as_of = max(lv.ts for lv in latest)
        if "store_occupancy" in store_vals:
            occupancy = int(round(store_vals["store_occupancy"].value))
        if "occupancy_pct" in store_vals:
            occupancy_pct = round(store_vals["occupancy_pct"].value, 1)
        else:
            occupancy_pct = _pct(occupancy, store.capacity)
        if "employees" in store_vals:
            employees_present = int(round(store_vals["employees"].value))
        if "customers" in store_vals:
            customers_present = int(round(store_vals["customers"].value))
        if "staff_coverage_pct" in store_vals:
            staff_coverage = round(store_vals["staff_coverage_pct"].value, 1)
        totals = await analytics.rollups(
            store_ids=[store.id], metrics=["entries", "exits"], start=day_start, end=now, bucket="1d", tz=tz, store_level=True
        )
        entries_today = int(round(sum(r.sum for r in totals if r.metric == "entries")))
        exits_today = int(round(sum(r.sum for r in totals if r.metric == "exits")))
        peak = await analytics.metric_peak(store_id=store.id, metric="store_occupancy", start=day_start, end=now)
        if peak is not None:
            peak_today, peak_today_at = int(round(peak[0])), peak[1]
        per_zone: dict[uuid.UUID, dict[str, float]] = {}
        for lv in latest:
            if lv.zone_id is not None:
                per_zone.setdefault(lv.zone_id, {})[lv.metric] = lv.value
        for z in zones:
            if z.type == "entrance_line":
                continue
            vals = per_zone.get(z.id, {})
            occ = int(round(vals.get("occupancy", 0)))
            zone_rows.append(
                {
                    "zone_id": z.id,
                    "zone_name": z.name,
                    "type": z.type,
                    "occupancy": occ,
                    "employees": int(round(vals.get("employees", 0))),
                    "customers": int(round(vals.get("customers", 0))),
                    "capacity": z.capacity,
                    "pct": _pct(occ, z.capacity),
                }
            )
            if z.type == "queue":
                queues.append(
                    {
                        "zone_id": z.id,
                        "zone_name": z.name,
                        "length": int(round(vals.get("queue_length", 0))),
                        "wait_seconds": vals.get("queue_wait_seconds"),
                    }
                )
        if staff_coverage is None:
            zone_cov = [per_zone[z.id]["staff_coverage_pct"] for z in zones if z.id in per_zone and "staff_coverage_pct" in per_zone[z.id]]
            if zone_cov:
                staff_coverage = round(sum(zone_cov) / len(zone_cov), 1)

    if staff_coverage is None and live is not None:
        covs = [zs.staff_coverage_pct for zs in live.zones if zs.staff_coverage_pct is not None]
        if covs:
            staff_coverage = round(sum(covs) / len(covs), 1)
    if staff_coverage is None:
        staff_coverage = await _coverage_from_shifts(session, store, live)

    # Traffic: last 12 local hourly buckets (including the current one).
    end_bucket = bucket_start(now, "1h", tz)
    start = end_bucket - timedelta(hours=11)
    rows = await analytics.rollups(
        store_ids=[store.id], metrics=["entries", "exits"], start=start, end=now, bucket="1h", tz=tz, store_level=True
    )
    by_ts: dict[Any, dict[str, float]] = {}
    for r in rows:
        by_ts.setdefault(r.ts, {})[r.metric] = r.sum
    traffic = [
        {"ts": ts, "entries": int(round(by_ts.get(ts, {}).get("entries", 0))), "exits": int(round(by_ts.get(ts, {}).get("exits", 0)))}
        for ts in iter_buckets(start, now, "1h", tz)
    ][-12:]

    return {
        "store_id": store.id,
        "as_of": as_of,
        "edge_online": edge_online,
        "occupancy": {
            "current": int(occupancy),
            "capacity": store.capacity,
            "pct": occupancy_pct,
            "peak_today": int(peak_today),
            "peak_today_at": peak_today_at,
        },
        "entries_today": int(entries_today),
        "exits_today": int(exits_today),
        "employees_present": int(employees_present),
        "customers_present": int(customers_present),
        "queues": queues,
        "open_alerts": alerts,
        "staff_coverage_pct": staff_coverage,
        "zones": zone_rows,
        "cameras": camera_counts(cameras),
        "traffic_last_hours": traffic,
    }


async def _coverage_from_shifts(session: AsyncSession, store: Store, live: Any) -> float | None:
    """Coverage from live zone staff counts vs. required staff of currently active shifts."""
    if live is None:
        return None
    from cctv_contracts.schedule import to_local

    from .org_settings import parse_local_time

    local = to_local(utcnow(), store.timezone)
    shifts = (await session.execute(select(Shift).where(Shift.store_id == store.id, Shift.active.is_(True), Shift.deleted_at.is_(None)))).scalars().all()
    staff = {zs.zone_id: (zs.staff_count if zs.staff_count is not None else zs.employees) for zs in live.zones}
    required = 0
    present = 0
    for s in shifts:
        from cctv_contracts.schedule import ShiftSchedule

        sched = ShiftSchedule(days=s.days, start=parse_local_time(s.start), end=parse_local_time(s.end), breaks=s.breaks or [])
        if not sched.is_working_time(local) or s.required_staff <= 0:
            continue
        have = sum(staff.get(uuid.UUID(str(z)), 0) for z in s.zone_ids)
        required += s.required_staff
        present += min(have, s.required_staff)
    if required == 0:
        return None
    return round(100.0 * present / required, 1)
