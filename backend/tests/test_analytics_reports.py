"""Analytics & reports on the seeded demo database (FIXED_NOW = 2026-10-05 17:00 Asia/Jakarta)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import numpy as np
from sqlalchemy import and_, func, select

from app.models import Event, Floor, ManualCount, Store, Zone
from app.services.analytics.sql_tables import heatmap_cells, metric_rollups, zone_visits

from .conftest import Harness

OWNER = "owner@demo.local"
# Local day 2026-10-04 (Sunday) in Asia/Jakarta (UTC+7).
DAY_START = datetime(2026, 10, 3, 17, 0, tzinfo=UTC)
DAY_END = datetime(2026, 10, 4, 17, 0, tzinfo=UTC)
RANGE = {"from": DAY_START.isoformat(), "to": DAY_END.isoformat()}
TWO_DAYS = {"from": (DAY_START - timedelta(days=1)).isoformat(), "to": DAY_END.isoformat()}


async def _stores(h: Harness) -> dict[str, Store]:
    async with h.ctx.db.session() as s:
        return {st.code: st for st in (await s.execute(select(Store))).scalars()}


async def _raw_sum(h: Harness, store_id: uuid.UUID, metric: str, start: datetime, end: datetime) -> float:
    t = metric_rollups
    async with h.ctx.db.engine.connect() as c:
        q = select(func.sum(t.c.sum)).where(and_(t.c.store_id == store_id, t.c.metric == metric, t.c.zone_id.is_(None), t.c.ts >= start, t.c.ts < end))
        return float((await c.execute(q)).scalar_one() or 0)


async def test_traffic_buckets_align_to_store_local_time(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    raw = await _raw_sum(seeded, kmg.id, "entries", DAY_START, DAY_END)
    assert raw > 300
    daily = (await seeded.client.get("/api/v1/analytics/traffic", params={**RANGE, "store_ids": str(kmg.id), "bucket": "1d"}, headers=h)).json()
    assert daily["bucket"] == "1d"
    points = daily["series"][0]["points"]
    assert [p["ts"] for p in points] == ["2026-10-03T17:00:00Z"]  # local midnight in UTC
    assert points[0]["entries"] == round(raw) == daily["totals"][0]["entries"]
    hourly = (await seeded.client.get("/api/v1/analytics/traffic", params={**RANGE, "store_ids": str(kmg.id), "bucket": "1h"}, headers=h)).json()
    hp = hourly["series"][0]["points"]
    assert len(hp) == 24 and hp[0]["ts"] == "2026-10-03T17:00:00Z" and hp[-1]["ts"] == "2026-10-04T16:00:00Z"
    assert sum(p["entries"] for p in hp) == points[0]["entries"]
    # Closed before 07:00 local (= 00:00 UTC): the first seven local hours have no entries.
    assert all(p["entries"] == 0 for p in hp[:7]) and hp[7]["entries"] > 0
    q = (await seeded.client.get("/api/v1/analytics/traffic", params={**RANGE, "store_ids": str(kmg.id), "bucket": "15m"}, headers=h)).json()
    qp = q["series"][0]["points"]
    assert len(qp) == 96 and sum(p["entries"] for p in qp) == points[0]["entries"]
    assert all(p["employee_entries"] >= 0 for p in qp) and sum(p["employee_entries"] for p in qp) > 0
    both = (await seeded.client.get("/api/v1/analytics/traffic", params={**RANGE, "bucket": "1d"}, headers=h)).json()
    assert len(both["series"]) == 2 and len(both["totals"]) == 2
    # Manager of Kemang only sees Kemang.
    mk = await seeded.headers("manager.kemang@demo.local")
    only = (await seeded.client.get("/api/v1/analytics/traffic", params={**RANGE, "bucket": "1d"}, headers=mk)).json()
    assert [s["store_id"] for s in only["series"]] == [str(kmg.id)]
    hr = await seeded.headers("hr@demo.local")
    assert (await seeded.client.get("/api/v1/analytics/traffic", params=RANGE, headers=hr)).status_code == 403


async def test_occupancy_and_peak(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    occ = (await seeded.client.get("/api/v1/analytics/occupancy", params={**RANGE, "store_id": str(kmg.id), "bucket": "1h"}, headers=h)).json()
    assert occ["capacity"] == 45 and occ["peak"] is not None
    t = metric_rollups
    async with seeded.ctx.db.engine.connect() as c:
        peak = float((await c.execute(select(func.max(t.c.max)).where(t.c.store_id == kmg.id, t.c.metric == "store_occupancy", t.c.zone_id.is_(None), t.c.ts >= DAY_START, t.c.ts < DAY_END))).scalar_one())
    assert occ["peak"]["value"] == peak and max(p["max"] for p in occ["points"]) == peak
    assert all(p["avg"] <= p["max"] for p in occ["points"])
    async with seeded.ctx.db.session() as s:
        seating = (await s.execute(select(Zone).where(Zone.store_id == kmg.id, Zone.name == "Seating area"))).scalar_one()
    z = (await seeded.client.get("/api/v1/analytics/occupancy", params={**RANGE, "store_id": str(kmg.id), "zone_id": str(seating.id)}, headers=h)).json()
    assert z["capacity"] == 24 and z["points"]
    assert (await seeded.client.get("/api/v1/analytics/occupancy", params={**RANGE, "store_id": str(kmg.id), "zone_id": str(uuid.uuid4())}, headers=h)).status_code == 404


async def test_dwell_median_p90_match_raw_visits(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    res = (await seeded.client.get("/api/v1/analytics/dwell", params={**RANGE, "store_id": str(kmg.id)}, headers=h)).json()
    by_name = {z["zone_name"]: z for z in res["zones"]}
    assert "Main entrance" not in by_name  # lines have no dwell
    seat = by_name["Seating area"]
    async with seeded.ctx.db.engine.connect() as c:
        rows = (await c.execute(select(zone_visits.c.duration_seconds).where(zone_visits.c.zone_id == uuid.UUID(seat["zone_id"]), zone_visits.c.entered_at >= DAY_START, zone_visits.c.entered_at < DAY_END, zone_visits.c.role == "customer"))).scalars().all()
    assert seat["visits"] == len(rows) > 10
    assert seat["median_seconds"] == round(float(np.percentile(rows, 50)), 1)
    assert seat["p90_seconds"] == round(float(np.percentile(rows, 90)), 1)
    assert by_name["Bar"]["visits"] == 0 and by_name["Bar"]["median_seconds"] is None
    only = (await seeded.client.get("/api/v1/analytics/dwell", params={**RANGE, "store_id": str(kmg.id), "zone_ids": seat["zone_id"]}, headers=h)).json()
    assert [z["zone_name"] for z in only["zones"]] == ["Seating area"]
    emp = (await seeded.client.get("/api/v1/analytics/dwell", params={**RANGE, "store_id": str(kmg.id), "role": "employee"}, headers=h)).json()
    assert all(z["visits"] == 0 for z in emp["zones"])


async def test_heatmap_aggregation(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    async with seeded.ctx.db.session() as s:
        floor = (await s.execute(select(Floor).where(Floor.store_id == kmg.id))).scalar_one()
    res = (await seeded.client.get("/api/v1/analytics/heatmap", params={**RANGE, "floor_id": str(floor.id)}, headers=h)).json()
    t = heatmap_cells
    async with seeded.ctx.db.engine.connect() as c:
        total = float((await c.execute(select(func.sum(t.c.value)).where(t.c.floor_id == floor.id, t.c.role == "customer", t.c.bucket_start >= DAY_START, t.c.bucket_start < DAY_END))).scalar_one())
    assert res["space"] == "floor" and res["grid_w"] == 28 and res["grid_h"] == 18 and res["cell_size"] == 0.5
    assert abs(res["total_person_seconds"] - total) < 1.0
    assert res["max_value"] == max(c["value"] for c in res["cells"])
    assert res["plan_url"].startswith("/api/v1/media/stream/") and res["width_m"] == 14.0
    assert all(c["avg_speed"] is None or 0 <= c["avg_speed"] < 2 for c in res["cells"])
    emp = (await seeded.client.get("/api/v1/analytics/heatmap", params={**RANGE, "floor_id": str(floor.id), "role": "employee"}, headers=h)).json()
    assert 0 < emp["total_person_seconds"] < res["total_person_seconds"]
    every = (await seeded.client.get("/api/v1/analytics/heatmap", params={**RANGE, "floor_id": str(floor.id), "role": "all"}, headers=h)).json()
    assert abs(every["total_person_seconds"] - res["total_person_seconds"] - emp["total_person_seconds"]) < 2.0
    assert (await seeded.client.get("/api/v1/analytics/heatmap", params=RANGE, headers=h)).status_code == 400
    empty = (await seeded.client.get("/api/v1/analytics/heatmap", params={"floor_id": str(floor.id), "from": "2025-01-01T00:00:00Z", "to": "2025-01-02T00:00:00Z"}, headers=h)).json()
    assert empty["cells"] == [] and empty["max_value"] == 0 and empty["grid_w"] == 28


async def test_peak_days_queues_tables(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    pk = (await seeded.client.get("/api/v1/analytics/peak-days", params={**TWO_DAYS, "store_id": str(kmg.id)}, headers=h)).json()
    assert [(d["date"], d["weekday"]) for d in pk["days"]] == [("2026-10-03", 5), ("2026-10-04", 6)]
    assert {w["weekday"] for w in pk["weekday_avg"]} == {5, 6}
    top = pk["peak_hours"][0]
    assert 7 <= top["hour"] <= 21 and top["avg_entries"] >= pk["peak_hours"][-1]["avg_entries"]
    qs = (await seeded.client.get("/api/v1/analytics/queues", params={**RANGE, "store_id": str(kmg.id), "bucket": "1h"}, headers=h)).json()
    assert [z["zone_name"] for z in qs["zones"]] == ["Order queue"]
    pts = qs["zones"][0]["points"]
    assert pts and all(p["max_length"] >= p["avg_length"] >= 0 for p in pts) and any(p["avg_wait_seconds"] for p in pts)
    tb = (await seeded.client.get("/api/v1/analytics/tables", params={**RANGE, "store_id": str(kmg.id)}, headers=h)).json()
    assert sorted(t["zone_name"] for t in tb["tables"]) == [f"Table {i}" for i in range(1, 7)]
    assert all(0 <= (t["occupancy_pct"] or 0) <= 100 and t["sessions"] > 0 and t["turnover_per_day"] > 0 for t in tb["tables"])


async def test_kpis_and_manual_counts(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    counts = (await seeded.client.get(f"/api/v1/stores/{kmg.id}/manual-counts", headers=h)).json()
    assert counts and all(c["auto_entries"] is not None for c in counts)
    for c in counts:
        assert abs(c["error_pct"]) <= 3.5
        assert c["error_pct"] == round(100.0 * (c["auto_entries"] - c["entries"]) / c["entries"], 2)
    kp = (await seeded.client.get("/api/v1/analytics/kpis", params={**TWO_DAYS, "store_id": str(kmg.id)}, headers=h)).json()
    async with seeded.ctx.db.session() as s:
        total = (await s.execute(select(func.count()).select_from(Event).where(Event.store_id == kmg.id, Event.triggered_at >= DAY_START - timedelta(days=1), Event.triggered_at < DAY_END))).scalar_one()
    assert kp["events_total"] == total and kp["events_reviewed"] <= total
    assert kp["alert_latency_p95_ms"] is not None and 1000 <= kp["alert_latency_p95_ms"] <= 9000
    assert kp["entry_count_error_pct"] is not None and abs(kp["entry_count_error_pct"]) <= 3.5
    assert kp["queue_wait_change_pct"] is not None
    # Upsert per date, error recomputed.
    day = counts[0]["date"]
    r = await seeded.client.post(f"/api/v1/stores/{kmg.id}/manual-counts", json={"date": day, "entries": 100, "note": "recount"}, headers=h)
    assert r.status_code == 200 and r.json()["entries"] == 100 and r.json()["error_pct"] > 100
    async with seeded.ctx.db.session() as s:
        assert (await s.execute(select(func.count()).select_from(ManualCount).where(ManualCount.store_id == kmg.id))).scalar_one() == len(counts)
    analyst = await seeded.headers("analyst@demo.local")
    assert (await seeded.client.post(f"/api/v1/stores/{kmg.id}/manual-counts", json={"date": day, "entries": 1}, headers=analyst)).status_code == 403


async def test_workforce_aggregate(seeded: Harness) -> None:
    hr = await seeded.headers("hr@demo.local")
    kmg = (await _stores(seeded))["JKT-KMG"]
    rep = (await seeded.client.get("/api/v1/reports/workforce", params={**RANGE, "store_id": str(kmg.id), "group_by": "shift"}, headers=hr)).json()
    assert rep["aggregate_only"] is True and rep["group_by"] == "shift" and rep["from"] == "2026-10-03T17:00:00Z"
    labels = {r["label"] for r in rep["rows"]}
    assert labels == {"Bar - morning", "Bar - evening", "Cashier - morning", "Cashier - evening"}
    for r in rep["rows"]:
        assert r["employee_seconds"] > 0 and r["coverage_pct"] is not None and 0 <= r["coverage_pct"] <= 100
        assert abs(sum(r["state_seconds"].values()) - r["employee_seconds"]) < 1
        assert r["idle_pct"] is not None and r["working_pct"] is not None and r["working_pct"] > r["idle_pct"]
    assert abs(rep["totals"]["employee_seconds"] - sum(r["employee_seconds"] for r in rep["rows"])) < 1
    assert rep["totals"]["phone_minutes"] == round(sum(r["state_seconds"].get("using_phone", 0) for r in rep["rows"]) / 60, 1)
    assert any("anonymous" in n for n in rep["notes"])
    text = json.dumps(rep)
    assert "bar:" not in text  # never per-person track ids
    by_zone = (await seeded.client.get("/api/v1/reports/workforce", params={**RANGE, "store_id": str(kmg.id), "group_by": "zone"}, headers=hr)).json()
    assert {"Bar", "Cashier counter"} <= {r["label"] for r in by_zone["rows"]}
    by_day = (await seeded.client.get("/api/v1/reports/workforce", params={**TWO_DAYS, "store_id": str(kmg.id), "group_by": "day"}, headers={**hr, "Accept-Language": "id"})).json()
    assert [r["key"] for r in by_day["rows"]] == ["2026-10-03", "2026-10-04"]
    assert any("anonim" in n for n in by_day["notes"])
    # Few tracks in a group -> privacy note.
    one_hour = {"from": "2026-10-04T08:00:00Z", "to": "2026-10-04T08:10:00Z"}
    small = (await seeded.client.get("/api/v1/reports/workforce", params={**one_hour, "store_id": str(kmg.id), "group_by": "zone"}, headers=hr)).json()
    assert any("fewer than 2" in n for n in small["notes"])
    empty = (await seeded.client.get("/api/v1/reports/workforce", params={"from": "2025-01-01T00:00:00Z", "to": "2025-01-02T00:00:00Z", "store_id": str(kmg.id), "group_by": "zone"}, headers=hr)).json()
    assert empty["totals"]["idle_pct"] is None and empty["totals"]["employee_seconds"] == 0


async def test_timelines_gating_and_anonymous_keys(seeded: Harness) -> None:
    kmg = (await _stores(seeded))["JKT-KMG"]
    hr = await seeded.headers("hr@demo.local")
    params = {"store_id": str(kmg.id), "date": "2026-10-04"}
    r = await seeded.client.get("/api/v1/reports/workforce/timelines", params=params, headers=hr)
    assert r.status_code == 403 and r.json()["error"]["code"] == "individual_reports_disabled"
    owner = await seeded.headers(OWNER)
    assert (await seeded.client.patch("/api/v1/org", json={"settings": {"hr_individual_reports": True}}, headers=owner)).status_code == 200
    r = await seeded.client.get("/api/v1/reports/workforce/timelines", params=params, headers=hr)
    assert r.status_code == 200
    tracks = r.json()["tracks"]
    assert len(tracks) >= 6 and [t["track_key"] for t in tracks[:3]] == ["E-01", "E-02", "E-03"]
    assert "bar:" not in json.dumps(r.json())
    first = tracks[0]
    assert first["assigned_zone_name"] in ("Bar", "Cashier counter") and first["segments"]
    assert all(s["started_at"] <= s["ended_at"] for s in first["segments"])
    manager = await seeded.headers("manager.kemang@demo.local")
    r = await seeded.client.get("/api/v1/reports/workforce/timelines", params=params, headers=manager)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    async with seeded.ctx.db.session() as s:
        from app.models import Shift

        shift = (await s.execute(select(Shift).where(Shift.store_id == kmg.id, Shift.name == "Bar - morning"))).scalar_one()
    one = (await seeded.client.get("/api/v1/reports/workforce/timelines", params={**params, "shift_id": str(shift.id)}, headers=hr)).json()
    assert 0 < len(one["tracks"]) < len(tracks)


async def test_customer_report_and_comparison(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    stores = await _stores(seeded)
    kmg = stores["JKT-KMG"]
    rep = (await seeded.client.get("/api/v1/reports/customer", params={**RANGE, "store_id": str(kmg.id)}, headers=h)).json()
    raw = await _raw_sum(seeded, kmg.id, "entries", DAY_START, DAY_END)
    assert rep["totals"]["entries"] == round(raw) and rep["totals"]["avg_daily_entries"] == round(raw, 1)
    assert rep["totals"]["median_dwell_seconds"] and rep["totals"]["median_dwell_seconds"] > 300  # seated customers
    assert len(rep["traffic_by_hour"]) == 24 and sum(x["total_entries"] for x in rep["traffic_by_hour"]) == round(raw)
    assert rep["floors"][0]["name"] == "Lantai dasar" and rep["peak_days"][0]["date"] == "2026-10-04"
    area = await seeded.headers("area.manager@demo.local")
    cmp = (await seeded.client.get("/api/v1/reports/comparison", params=RANGE, headers=area)).json()["stores"]
    assert [r["rank"] for r in cmp] == [1, 2] and cmp[0]["entries"] >= cmp[1]["entries"]
    assert all(r["region_name"] == "Jakarta Selatan" and r["avg_occupancy_pct"] is not None and r["staff_coverage_pct"] is not None for r in cmp)
    assert all(r["phone_minutes_per_shift"] is not None for r in cmp)
    by_wait = (await seeded.client.get("/api/v1/reports/comparison", params={**RANGE, "sort": "avg_queue_wait_seconds"}, headers=area)).json()["stores"]
    assert by_wait[0]["avg_queue_wait_seconds"] <= by_wait[1]["avg_queue_wait_seconds"]
    one = (await seeded.client.get("/api/v1/reports/comparison", params={**RANGE, "store_ids": str(kmg.id)}, headers=area)).json()["stores"]
    assert len(one) == 1


async def test_dashboard_fallback_from_rollups(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    d = (await seeded.client.get(f"/api/v1/stores/{kmg.id}/dashboard", headers=h)).json()
    assert d["store_id"] == str(kmg.id) and d["edge_online"] is False
    assert len(d["traffic_last_hours"]) == 12 and d["cameras"]["total"] == 3
    assert d["occupancy"]["capacity"] == 45
    assert {z["zone_name"] for z in d["zones"]} >= {"Bar", "Order queue", "Seating area"}
    assert d["open_alerts"]["total"] >= 0 and isinstance(d["open_alerts"]["by_severity"], dict)


async def test_summaries_seeded_and_listed(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = (await _stores(seeded))["JKT-KMG"]
    rows = (await seeded.client.get("/api/v1/reports/summaries", params={"store_id": str(kmg.id)}, headers=h)).json()
    assert rows and rows[0]["source"] == "template" and rows[0]["locale"] == "id" and rows[0]["metrics"]["traffic"]["entries"] > 0
    hr = await seeded.headers("hr@demo.local")
    assert (await seeded.client.get("/api/v1/reports/summaries", params={"store_id": str(kmg.id)}, headers=hr)).status_code == 200
    analyst = await seeded.headers("analyst@demo.local")
    assert (await seeded.client.get("/api/v1/reports/summaries", params={"store_id": str(kmg.id), "period": "weekly"}, headers=analyst)).json() == []
