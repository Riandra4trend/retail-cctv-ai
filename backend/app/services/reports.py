"""Workforce, customer and multi-store reports (CV-FR-92..94).

Workforce figures are aggregate-only. Individual timelines need the
``reports.workforce_individual`` permission *and* the organization's HR policy setting, and use
anonymous per-day keys ("E-01", "E-02", ...) instead of track ids.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.schedule import ShiftSchedule, get_zone, to_local

from app.models import Event, Floor, Region, Shift, Store, Zone

from . import analytics_service as an
from .analytics.base import ensure_aware
from .dashboard import open_alerts
from .org_settings import parse_local_time

if TYPE_CHECKING:
    from app.context import AppContext

EMPLOYEE_EVENT_TYPES = ("phone_use", "outside_assigned_zone", "activity_state")

_TXT = {
    "unassigned": {"en": "Unassigned", "id": "Tidak ditugaskan"},
    "few_tracks": {
        "en": "{label}: fewer than 2 employee tracks were observed, so these figures may describe a single person; interpret with care.",
        "id": "{label}: kurang dari 2 jejak karyawan teramati, sehingga angka ini dapat menggambarkan satu orang; tafsirkan dengan hati-hati.",
    },
    "no_data": {"en": "No employee activity was recorded in this period.", "id": "Tidak ada aktivitas karyawan yang tercatat pada periode ini."},
    "aggregate": {
        "en": "Figures are aggregated over anonymous employee tracks; no individual is identified.",
        "id": "Angka diagregasi dari jejak karyawan anonim; tidak ada individu yang diidentifikasi.",
    },
}


def _t(key: str, locale: str, **kw: Any) -> str:
    loc = "en" if locale.startswith("en") else "id"
    return _TXT[key][loc].format(**kw)


def shift_schedule(s: Shift) -> ShiftSchedule:
    return ShiftSchedule(
        days=s.days or [0, 1, 2, 3, 4, 5, 6],
        start=parse_local_time(s.start),
        end=parse_local_time(s.end),
        breaks=[{"start": parse_local_time(b["start"]), "end": parse_local_time(b["end"])} for b in (s.breaks or [])],
    )


def _row(key: str, label: str, states: dict[str, float], coverage: float | None, events: int) -> dict[str, Any]:
    total = sum(states.values())
    return {
        "key": key,
        "label": label,
        "coverage_pct": round(coverage, 1) if coverage is not None else None,
        "employee_seconds": round(total, 1),
        "state_seconds": {k: round(v, 1) for k, v in sorted(states.items())},
        "idle_pct": round(100.0 * states.get("idle", 0.0) / total, 1) if total else None,
        "working_pct": round(100.0 * states.get("working", 0.0) / total, 1) if total else None,
        "phone_minutes": round(states.get("using_phone", 0.0) / 60.0, 1),
        "outside_zone_minutes": round(states.get("outside_zone", 0.0) / 60.0, 1),
        "events": events,
    }


async def _coverage_rows(
    ctx: AppContext, store: Store, zones: list[Zone], start: datetime, end: datetime
) -> list[Any]:
    work_zone_ids = [z.id for z in zones if z.type in ("work", "counter")]
    if not work_zone_ids:
        return []
    return await ctx.analytics.rollups(
        store_ids=[store.id], metrics=["staff_coverage_pct"], start=start, end=end, bucket="15m", tz=store.timezone, zone_ids=work_zone_ids
    )


def _avg(rows: list[Any]) -> float | None:
    n = sum(r.n for r in rows)
    return (sum(r.avg_sum for r in rows) / n) if n else None


async def workforce(
    ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime, group_by: str, locale: str
) -> dict[str, Any]:
    tz = store.timezone
    aggs, tracks = await ctx.analytics.segment_totals(store_id=store.id, start=start, end=end, group_by=group_by, tz=tz)  # type: ignore[arg-type]
    zones = await an.store_zones(session, store.id, include_inactive=True)
    zone_names = {str(z.id): z.name for z in zones}
    shifts = list((await session.execute(select(Shift).where(Shift.store_id == store.id))).scalars())
    shift_by_id = {str(s.id): s for s in shifts}
    cov_rows = await _coverage_rows(ctx, store, zones, start, end)

    states_by_key: dict[str | None, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for a in aggs:
        states_by_key[a.key][a.state] += a.seconds

    # Employee events in range, attributed to groups.
    events = (
        await session.execute(
            select(Event.triggered_at, Event.zone_id, Event.attributes)
            .where(
                Event.store_id == store.id,
                Event.triggered_at >= start,
                Event.triggered_at < end,
                Event.subject == "employee",
            )
        )
    ).all()

    def event_keys(triggered_at: datetime, zone_id: uuid.UUID | None, attrs: dict[str, Any]) -> list[str | None]:
        if group_by == "day":
            return [to_local(triggered_at, tz).date().isoformat()]
        if group_by == "zone":
            zid = (attrs or {}).get("assigned_zone_id") or (str(zone_id) if zone_id else None)
            return [str(zid) if zid else None]
        sid = (attrs or {}).get("shift_id")
        if sid:
            return [str(sid)]
        local = to_local(triggered_at, tz)
        keys: list[str | None] = []
        for s in shifts:
            if shift_schedule(s).is_on_shift(local) and (zone_id is None or str(zone_id) in [str(z) for z in s.zone_ids]):
                keys.append(str(s.id))
        return keys or [None]

    event_counts: Counter[str | None] = Counter()
    for triggered_at, zone_id, attrs in events:
        for k in event_keys(ensure_aware(triggered_at), zone_id, attrs or {}):
            event_counts[k] += 1

    def coverage_for(key: str | None) -> float | None:
        if key is None:
            return None
        if group_by == "zone":
            return _avg([r for r in cov_rows if str(r.zone_id) == key])
        if group_by == "day":
            return _avg([r for r in cov_rows if to_local(r.ts, tz).date().isoformat() == key])
        s = shift_by_id.get(key)
        if s is None:
            return None
        sched = shift_schedule(s)
        zone_set = {str(z) for z in s.zone_ids}
        return _avg([r for r in cov_rows if str(r.zone_id) in zone_set and sched.is_working_time(to_local(r.ts, tz))])

    def label_for(key: str | None) -> str:
        if key is None:
            return _t("unassigned", locale)
        if group_by == "zone":
            return zone_names.get(key, key)
        if group_by == "shift":
            s = shift_by_id.get(key)
            return s.name if s else key
        return key

    keys: list[str | None] = list(states_by_key)
    if group_by == "shift":
        for s in shifts:
            if s.deleted_at is None and s.active and str(s.id) not in keys:
                keys.append(str(s.id))
    elif group_by == "zone":
        for z in zones:
            if z.active and z.type in ("work", "counter") and str(z.id) not in keys:
                keys.append(str(z.id))
    elif group_by == "day":
        for d in an.local_days(start, end, tz):
            if d.isoformat() not in keys:
                keys.append(d.isoformat())
    rows = [
        _row(k if k is not None else "unassigned", label_for(k), dict(states_by_key.get(k, {})), coverage_for(k), event_counts.get(k, 0))
        for k in keys
    ]
    rows.sort(key=lambda r: (r["key"] == "unassigned", r["label"] if group_by != "day" else r["key"]))

    total_states: dict[str, float] = defaultdict(float)
    for st in states_by_key.values():
        for k, v in st.items():
            total_states[k] += v
    totals = _row("", "", dict(total_states), _avg(cov_rows), sum(event_counts.values()))
    totals.pop("key")
    totals.pop("label")

    notes = [_t("aggregate", locale)]
    if not aggs:
        notes.append(_t("no_data", locale))
    for k in keys:
        n_tracks = tracks.get(k, 0)
        if states_by_key.get(k) and n_tracks < 2:
            notes.append(_t("few_tracks", locale, label=label_for(k)))
    return {
        "store_id": store.id,
        "from": start,
        "to": end,
        "group_by": group_by,
        "aggregate_only": True,
        "rows": rows,
        "totals": totals,
        "notes": notes,
    }


async def timelines(
    ctx: AppContext, session: AsyncSession, store: Store, day: date, shift_id: uuid.UUID | None
) -> dict[str, Any]:
    zone = get_zone(store.timezone)
    start = datetime.combine(day, datetime.min.time(), tzinfo=zone).astimezone(get_zone("UTC"))
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone).astimezone(get_zone("UTC"))
    segs = await ctx.analytics.segments(store_id=store.id, start=start, end=end, role="employee", shift_id=shift_id)
    zones = {z.id: z.name for z in await an.store_zones(session, store.id, include_inactive=True)}
    groups: dict[str, list[Any]] = defaultdict(list)
    for s in segs:
        groups[s.person_id or f"{s.camera_id}:{s.track_id}"].append(s)
    ordered = sorted(groups.values(), key=lambda g: min(x.started_at for x in g))
    tracks = []
    for i, g in enumerate(ordered, start=1):
        g.sort(key=lambda x: x.started_at)
        assigned = Counter(x.assigned_zone_id for x in g if x.assigned_zone_id)
        assigned_name = zones.get(assigned.most_common(1)[0][0]) if assigned else None
        tracks.append(
            {
                "track_key": f"E-{i:02d}",
                "camera_ids": sorted({x.camera_id for x in g}, key=str),
                "assigned_zone_name": assigned_name,
                "first_seen": max(g[0].started_at, start),
                "last_seen": min(max(x.ended_at for x in g), end),
                "segments": [
                    {
                        "state": x.state,
                        "started_at": max(x.started_at, start),
                        "ended_at": min(x.ended_at, end),
                        "in_assigned_zone": x.in_assigned_zone,
                    }
                    for x in g
                ],
            }
        )
    return {"tracks": tracks}


async def customer_report(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime) -> dict[str, Any]:
    tz = store.timezone
    traffic = await an.traffic(ctx, [store], start, end, "1d")
    totals = traffic["totals"][0]
    n_days = max(1, len(an.local_days(start, end, tz)))
    per_day = await an.daily_entries(ctx, store, start, end)
    floors = (
        await session.execute(select(Floor).where(Floor.store_id == store.id, Floor.deleted_at.is_(None)).order_by(Floor.level, Floor.name))
    ).scalars().all()
    return {
        "store_id": store.id,
        "from": start,
        "to": end,
        "totals": {
            "entries": totals["entries"],
            "exits": totals["exits"],
            "avg_daily_entries": round(totals["entries"] / n_days, 1),
            "median_dwell_seconds": await an.median_dwell(ctx, session, store, start, end),
        },
        "traffic_by_hour": await an.traffic_by_hour(ctx, store, start, end),
        "dwell": await an.dwell(ctx, session, store, start, end, role="customer"),
        "peak_days": [
            {"date": d, "weekday": d.weekday(), "entries": n} for d, n in sorted(per_day.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "floors": [{"floor_id": f.id, "name": f.name} for f in floors],
    }


def shift_occurrences(shifts: list[Shift], start: datetime, end: datetime, tz: str) -> int:
    days = an.local_days(start, end, tz)
    n = 0
    for s in shifts:
        if s.deleted_at is not None or not s.active:
            continue
        n += sum(1 for d in days if d.weekday() in (s.days or []))
    return n


# Ranking direction per sortable field: True = higher is better.
SORT_FIELDS: dict[str, bool] = {
    "entries": True,
    "entries_change_pct": True,
    "avg_occupancy_pct": True,
    "median_dwell_seconds": True,
    "avg_queue_wait_seconds": False,
    "staff_coverage_pct": True,
    "phone_minutes_per_shift": False,
    "open_alerts": False,
    "alert_precision": True,
}


async def comparison_row(ctx: AppContext, session: AsyncSession, store: Store, start: datetime, end: datetime, region_name: str | None, open_count: int) -> dict[str, Any]:
    span = end - start
    entries = await an.entries_total(ctx, store, start, end)
    prev = await an.entries_total(ctx, store, start - span, start)
    shifts = list((await session.execute(select(Shift).where(Shift.store_id == store.id))).scalars())
    aggs, _ = await ctx.analytics.segment_totals(store_id=store.id, start=start, end=end, group_by="none", tz=store.timezone)
    phone_seconds = sum(a.seconds for a in aggs if a.state == "using_phone")
    occurrences = shift_occurrences(shifts, start, end, store.timezone)
    zones = await an.store_zones(session, store.id, include_inactive=True)
    cov = _avg(await _coverage_rows(ctx, store, zones, start, end))
    return {
        "store_id": store.id,
        "store_name": store.name,
        "region_name": region_name,
        "entries": entries,
        "entries_change_pct": round(100.0 * (entries - prev) / prev, 1) if prev else None,
        "avg_occupancy_pct": await an.avg_occupancy_pct(ctx, store, start, end),
        "median_dwell_seconds": await an.median_dwell(ctx, session, store, start, end),
        "avg_queue_wait_seconds": await an.avg_queue_wait(ctx, session, store, start, end),
        "staff_coverage_pct": round(cov, 1) if cov is not None else None,
        "phone_minutes_per_shift": round(phone_seconds / 60.0 / occurrences, 1) if occurrences and aggs else None,
        "open_alerts": open_count,
        "alert_precision": await an.precision(session, [store.id], start, end),
        "rank": 0,
    }


async def comparison(
    ctx: AppContext, session: AsyncSession, stores: list[Store], start: datetime, end: datetime, sort: str
) -> dict[str, Any]:
    region_ids = {s.region_id for s in stores if s.region_id}
    regions = {}
    if region_ids:
        regions = {rid: name for rid, name in (await session.execute(select(Region.id, Region.name).where(Region.id.in_(region_ids)))).all()}
    alerts = await open_alerts(session, [s.id for s in stores])
    rows = [await comparison_row(ctx, session, s, start, end, regions.get(s.region_id), alerts[s.id]["total"]) for s in stores]
    field = sort.lstrip("-") if sort.lstrip("-") in SORT_FIELDS else "entries"
    higher_better = SORT_FIELDS[field]
    if sort.startswith("-"):
        higher_better = not higher_better

    def key(r: dict[str, Any]) -> tuple[int, float, str]:
        v = r[field]
        if v is None:
            return (1, 0.0, r["store_name"])
        return (0, -float(v) if higher_better else float(v), r["store_name"])

    rows.sort(key=key)
    for i, r in enumerate(rows, start=1):
        r["rank"] = i
    return {"stores": rows}


async def events_summary(session: AsyncSession, store_id: uuid.UUID, start: datetime, end: datetime) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(Event.type, Event.severity, Event.status, func.count())
            .where(Event.store_id == store_id, Event.triggered_at >= start, Event.triggered_at < end)
            .group_by(Event.type, Event.severity, Event.status)
        )
    ).all()
    by_type: Counter[str] = Counter()
    by_severity: Counter[str] = Counter()
    by_status: Counter[str] = Counter()
    for t, sev, st, n in rows:
        by_type[t] += int(n)
        by_severity[sev] += int(n)
        by_status[st] += int(n)
    resolved, fp = by_status.get("resolved", 0), by_status.get("false_positive", 0)
    return {
        "total": sum(by_type.values()),
        "by_type": dict(by_type),
        "by_severity": dict(by_severity),
        "by_status": dict(by_status),
        "open": by_status.get("new", 0) + by_status.get("acknowledged", 0),
        "false_positives": fp,
        "precision": round(resolved / (resolved + fp), 3) if resolved + fp else None,
    }
