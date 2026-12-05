"""Daily / weekly narrative summaries (CV-FR-95).

The metrics JSON (aggregates only, with deltas versus the previous period) is computed from the
analytics store; Gemini writes the narrative when available, otherwise a deterministic template
produces the same structure from the same metrics.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.rules import format_duration
from cctv_contracts.schedule import get_zone, to_local

from app.models import Organization, Store, Summary, utcnow
from app.services import analytics_service as an
from app.services import reports
from app.services.org_settings import org_settings, parse_local_time

from . import prompts
from .gateway import LLMOutputInvalid, LLMUnavailable

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)


class SummaryContent(BaseModel):
    headline: str = Field(min_length=1, max_length=400)
    highlights: list[str] = Field(default_factory=list, max_length=5)
    concerns: list[str] = Field(default_factory=list, max_length=5)
    recommendations: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("highlights", "concerns", "recommendations", mode="before")
    @classmethod
    def _trim(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [str(x).strip()[:400] for x in v if str(x).strip()][:5]
        return v


def period_bounds(store: Store, period: str, day: date) -> tuple[date, date, datetime, datetime]:
    """Local dates (inclusive) and UTC bounds. Weekly periods are Monday..Sunday containing ``day``."""
    if period == "weekly":
        start_d = day - timedelta(days=day.weekday())
        end_d = start_d + timedelta(days=6)
    else:
        start_d = end_d = day
    zone = get_zone(store.timezone)
    utc = get_zone("UTC")
    start = datetime.combine(start_d, time(0, 0), tzinfo=zone).astimezone(utc)
    end = datetime.combine(end_d + timedelta(days=1), time(0, 0), tzinfo=zone).astimezone(utc)
    return start_d, end_d, start, end


def last_complete_week_day(today: date) -> date:
    """The Sunday ending the most recent complete Monday..Sunday week."""
    return today - timedelta(days=today.weekday() + 1)


def default_day(store: Store, period: str, now: datetime | None = None) -> date:
    today = to_local(now or utcnow(), store.timezone).date()
    return last_complete_week_day(today) if period == "weekly" else today - timedelta(days=1)


def _change(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or prev == 0:
        return None
    return round(100.0 * (cur - prev) / prev, 1)


async def compute_metrics(ctx: AppContext, session: AsyncSession, store: Store, period: str, day: date) -> dict[str, Any]:
    start_d, end_d, start, end = period_bounds(store, period, day)
    span = end - start
    prev_start, prev_end = start - span, start
    # Analytics-store queries open their own connections, so they run concurrently; the queries
    # below that use the request session stay sequential.
    entries, prev_entries, hours, per_day, occ_peak, avg_occ_pct = await asyncio.gather(
        an.entries_total(ctx, store, start, end),
        an.entries_total(ctx, store, prev_start, prev_end),
        an.traffic_by_hour(ctx, store, start, end),
        an.daily_entries(ctx, store, start, end),
        ctx.analytics.metric_peak(store_id=store.id, metric="store_occupancy", start=start, end=end),
        an.avg_occupancy_pct(ctx, store, start, end),
    )
    peak_hour = max(hours, key=lambda h: h["total_entries"]) if any(h["total_entries"] for h in hours) else None
    busiest = max(per_day.items(), key=lambda kv: kv[1]) if per_day and any(per_day.values()) else None
    queue_wait = await an.avg_queue_wait(ctx, session, store, start, end)
    prev_queue_wait = await an.avg_queue_wait(ctx, session, store, prev_start, prev_end)
    queues = await an.queues(ctx, session, store, None, start, end, "1d")
    max_queue = max((p["max_length"] for q in queues for p in q["points"]), default=None)
    dwell = await an.dwell(ctx, session, store, start, end, role="customer")
    wf = await reports.workforce(ctx, session, store, start, end, "zone", "en")
    tot = wf["totals"]
    prev_wf = await reports.workforce(ctx, session, store, prev_start, prev_end, "zone", "en")
    events = await reports.events_summary(session, store.id, start, end)
    return {
        "store": {"name": store.name, "timezone": store.timezone, "capacity": store.capacity},
        "period": {"type": period, "start": start_d.isoformat(), "end": end_d.isoformat()},
        "traffic": {
            "entries": entries,
            "previous_entries": prev_entries,
            "entries_change_pct": _change(entries, prev_entries),
            "peak_hour": peak_hour["hour"] if peak_hour else None,
            "peak_hour_entries": peak_hour["total_entries"] if peak_hour else None,
            "busiest_day": busiest[0].isoformat() if busiest and period == "weekly" else None,
            "busiest_day_entries": busiest[1] if busiest and period == "weekly" else None,
        },
        "occupancy": {
            "peak": round(occ_peak[0]) if occ_peak else None,
            "peak_at_local": to_local(occ_peak[1], store.timezone).strftime("%Y-%m-%d %H:%M") if occ_peak else None,
            "peak_pct": round(100.0 * occ_peak[0] / store.capacity, 1) if occ_peak and store.capacity else None,
            "avg_pct": avg_occ_pct,
        },
        "dwell": {
            "median_seconds": await an.median_dwell(ctx, session, store, start, end),
            "by_zone": [{"zone": d["zone_name"], "median_seconds": d["median_seconds"], "visits": d["visits"]} for d in dwell if d["visits"]],
        },
        "queue": {
            "avg_wait_seconds": queue_wait,
            "previous_avg_wait_seconds": prev_queue_wait,
            "avg_wait_change_pct": _change(queue_wait, prev_queue_wait),
            "max_length": round(max_queue, 1) if max_queue is not None else None,
        },
        "workforce": {
            "staff_coverage_pct": tot["coverage_pct"],
            "phone_minutes": tot["phone_minutes"],
            "previous_phone_minutes": prev_wf["totals"]["phone_minutes"],
            "outside_zone_minutes": tot["outside_zone_minutes"],
            "idle_pct": tot["idle_pct"],
        },
        "events": events,
    }


def _fmt_secs(v: float | None, loc: str) -> str:
    return format_duration(v, loc) if v is not None else "-"


_MONTHS = {
    "id": ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}
_DAYS = {
    "id": ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}


def _n(v: float | int, id_: bool) -> str:
    """Thousands separators and one decimal, with Indonesian punctuation (1.234,5) for ``id``."""
    text = f"{int(v):,}" if float(v).is_integer() else f"{v:,.1f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".") if id_ else text


def _signed_pct(v: float, id_: bool) -> str:
    return f"{'+' if v >= 0 else '-'}{_n(abs(v), id_)}%"


def _day_label(iso_day: str, id_: bool) -> str:
    d = date.fromisoformat(iso_day)
    loc = "id" if id_ else "en"
    return f"{_DAYS[loc][d.weekday()]}, {d.day} {_MONTHS[loc][d.month - 1]}"


def template_summary(metrics: dict[str, Any], locale: str) -> SummaryContent:
    """Deterministic narrative from the metrics JSON (same structure as the Gemini output)."""
    id_ = not locale.startswith("en")
    t, occ, q, wf, ev = metrics["traffic"], metrics["occupancy"], metrics["queue"], metrics["workforce"], metrics["events"]
    period = metrics["period"]["type"]
    change = t.get("entries_change_pct")
    if id_:
        unit = "hari" if period == "daily" else "minggu"
        # Period-neutral wording: the summary is read after the day/week it describes.
        headline = f"{metrics['store']['name']}: {_n(t['entries'], True)} pengunjung masuk sepanjang {unit}"
        headline += f" ({_signed_pct(change, True)} dibanding {unit} sebelumnya)." if change is not None else "."
    else:
        unit = "day" if period == "daily" else "week"
        headline = f"{metrics['store']['name']}: {_n(t['entries'], False)} visitor entries over the {unit}"
        headline += f" ({_signed_pct(change, False)} vs. the previous {unit})." if change is not None else "."
    highlights: list[str] = []
    concerns: list[str] = []
    recs: list[str] = []
    if t.get("peak_hour") is not None:
        h = t["peak_hour"]
        n = _n(t["peak_hour_entries"], id_)
        highlights.append(
            f"Jam tersibuk {h:02d}:00–{(h + 1) % 24:02d}:00 dengan {n} pengunjung."
            if id_
            else f"Busiest hour {h:02d}:00–{(h + 1) % 24:02d}:00 with {n} entries."
        )
    if t.get("busiest_day"):
        day, n = _day_label(t["busiest_day"], id_), _n(t["busiest_day_entries"], id_)
        highlights.append(f"Hari tersibuk {day} ({n} pengunjung)." if id_ else f"Busiest day {day} ({n} entries).")
    if occ.get("peak") is not None:
        peak_pct = occ.get("peak_pct")
        pct = (f" ({_n(peak_pct, id_)}% kapasitas)" if id_ else f" ({_n(peak_pct, id_)}% of capacity)") if peak_pct is not None else ""
        highlights.append(f"Okupansi puncak {_n(occ['peak'], id_)} orang{pct}." if id_ else f"Peak occupancy {_n(occ['peak'], id_)} people{pct}.")
        if peak_pct is not None and peak_pct >= 90:
            concerns.append("Toko hampir penuh pada jam puncak." if id_ else "The store was close to full at peak time.")
            recs.append("Siapkan staf tambahan pada jam puncak." if id_ else "Schedule extra staff around the peak hour.")
    if metrics["dwell"].get("median_seconds") is not None:
        highlights.append(
            f"Median waktu kunjungan {_fmt_secs(metrics['dwell']['median_seconds'], 'id')}."
            if id_
            else f"Median dwell time {_fmt_secs(metrics['dwell']['median_seconds'], 'en')}."
        )
    if q.get("avg_wait_seconds") is not None:
        wait = _fmt_secs(q["avg_wait_seconds"], "id" if id_ else "en")
        ch = q.get("avg_wait_change_pct")
        if ch is not None and ch > 10:
            concerns.append(f"Waktu tunggu antrean naik {_n(ch, id_)}% (rata-rata {wait})." if id_ else f"Queue wait rose {_n(ch, id_)}% (average {wait}).")
            recs.append("Buka kasir tambahan saat antrean panjang." if id_ else "Open an extra till when the queue builds up.")
        elif ch is not None and ch < -10:
            highlights.append(f"Waktu tunggu antrean turun {_n(abs(ch), id_)}% (rata-rata {wait})." if id_ else f"Queue wait fell {_n(abs(ch), id_)}% (average {wait}).")
        elif q["avg_wait_seconds"] > 300:
            concerns.append(f"Rata-rata waktu tunggu antrean {wait}." if id_ else f"Average queue wait was {wait}.")
            recs.append("Tinjau jumlah kasir pada jam sibuk." if id_ else "Review till staffing during busy hours.")
    cov = wf.get("staff_coverage_pct")
    if cov is not None:
        if cov < 85:
            concerns.append(f"Cakupan staf di zona kerja hanya {_n(cov, id_)}%." if id_ else f"Staff coverage of work zones was only {_n(cov, id_)}%.")
            recs.append("Pastikan zona kerja terisi sesuai jadwal shift." if id_ else "Make sure work zones are staffed as scheduled.")
        else:
            highlights.append(f"Cakupan staf {_n(cov, id_)}%." if id_ else f"Staff coverage {_n(cov, id_)}%.")
    if wf.get("phone_minutes"):
        if wf["phone_minutes"] >= 30:
            mins = _n(round(wf["phone_minutes"]), id_)
            concerns.append(
                f"Total {mins} menit penggunaan ponsel oleh staf (agregat)."
                if id_
                else f"{mins} minutes of staff phone use in total (aggregate)."
            )
            recs.append("Ingatkan kebijakan penggunaan ponsel saat briefing." if id_ else "Remind the team of the phone policy at the briefing.")
    if ev.get("total"):
        highlights.append(
            f"{_n(ev['total'], id_)} kejadian tercatat, {_n(ev.get('open', 0), id_)} masih terbuka."
            if id_
            else f"{_n(ev['total'], id_)} events recorded, {_n(ev.get('open', 0), id_)} still open."
        )
        if ev.get("open", 0) >= 5:
            recs.append("Tinjau dan tutup kejadian yang masih terbuka." if id_ else "Review and close the open events.")
    if not highlights:
        highlights.append("Belum ada data yang cukup untuk periode ini." if id_ else "Not enough data for this period yet.")
    return SummaryContent(headline=headline, highlights=highlights[:5], concerns=concerns[:5], recommendations=recs[:5])


async def generate_summary(
    ctx: AppContext, session: AsyncSession, store: Store, period: str, day: date, locale: str
) -> Summary:
    org = await session.get(Organization, store.org_id)
    cfg = org_settings(org.settings if org else {})
    metrics = await compute_metrics(ctx, session, store, period, day)
    content: SummaryContent | None = None
    source, model = "template", None
    if ctx.llm.enabled(cfg.gemini_enabled):
        messages = [
            {"role": "system", "content": prompts.SUMMARY_SYSTEM.format(language=prompts.LANG["en" if locale.startswith("en") else "id"])},
            {"role": "user", "content": prompts.as_json(metrics)},
        ]
        try:
            result = await ctx.llm.complete("summary", messages, schema=SummaryContent, temperature=0.3, gemini_enabled=cfg.gemini_enabled)
            content = result.parsed  # type: ignore[assignment]
            source, model = "gemini", result.model or ctx.llm.model_for("summary")
        except (LLMUnavailable, LLMOutputInvalid) as exc:
            log.info("summary for store %s falls back to the template: %s", store.id, exc)
    if content is None:
        content = template_summary(metrics, locale)
    start_d, end_d, _, _ = period_bounds(store, period, day)
    row = (
        await session.execute(
            select(Summary).where(
                Summary.store_id == store.id, Summary.period == period, Summary.period_start == start_d, Summary.locale == locale
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = Summary(id=uuid.uuid4(), store_id=store.id, period=period, period_start=start_d, period_end=end_d, locale=locale)
        session.add(row)
    row.period_end = end_d
    row.headline = content.headline
    row.highlights = content.highlights
    row.concerns = content.concerns
    row.recommendations = content.recommendations
    row.source = source
    row.model = model
    row.metrics = metrics
    row.created_at = utcnow()
    await session.commit()
    return row


def summary_view(s: Summary) -> dict[str, Any]:
    return {
        "id": s.id,
        "store_id": s.store_id,
        "period": s.period,
        "period_start": s.period_start,
        "period_end": s.period_end,
        "locale": s.locale,
        "headline": s.headline,
        "highlights": s.highlights or [],
        "concerns": s.concerns or [],
        "recommendations": s.recommendations or [],
        "source": s.source,
        "model": s.model,
        "created_at": s.created_at,
        "metrics": s.metrics or {},
    }


async def run_due_summaries(ctx: AppContext, now: datetime | None = None) -> int:
    """Worker job (every 15 min): generate yesterday's daily summary and, on the configured
    weekday, last week's weekly summary, once the store-local summary time has passed."""
    now = now or utcnow()
    generated = 0
    async with ctx.db.session() as session:
        stores = (await session.execute(select(Store).where(Store.deleted_at.is_(None)))).scalars().all()
        orgs = {o.id: o for o in (await session.execute(select(Organization))).scalars()}
        for store in stores:
            org = orgs.get(store.org_id)
            cfg = org_settings(org.settings if org else {})
            locale = (org.default_locale if org else "id") or "id"
            local = to_local(now, store.timezone)
            if local.time() < parse_local_time(cfg.summary_local_time):
                continue
            yesterday = local.date() - timedelta(days=1)
            jobs = [("daily", yesterday)]
            if local.weekday() == cfg.weekly_summary_day:
                jobs.append(("weekly", last_complete_week_day(local.date())))
            for period, day in jobs:
                start_d = period_bounds(store, period, day)[0]
                exists = (
                    await session.execute(
                        select(Summary.id).where(
                            Summary.store_id == store.id, Summary.period == period, Summary.period_start == start_d, Summary.locale == locale
                        )
                    )
                ).first()
                if exists:
                    continue
                try:
                    await generate_summary(ctx, session, store, period, day, locale)
                    generated += 1
                except Exception:
                    log.exception("summary generation failed for store %s (%s %s)", store.id, period, day)
                    await session.rollback()
    return generated
