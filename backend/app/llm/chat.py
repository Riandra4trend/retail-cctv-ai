"""'Ask the store' chat (CV-FR-96): Gemini with function calling over the metrics API.

Tools are bound to the requested store after the RBAC check, so the model can never query
another store. ``get_workforce_summary`` is only offered to users with ``reports.workforce``
and returns aggregates. At most 5 tool iterations; tool results are truncated. Without Gemini,
simple intents (busiest hour this week, traffic today) are answered deterministically.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.schedule import get_zone, to_local

from app.models import Camera, Organization, Store
from app.services import analytics_service as an
from app.services import reports
from app.services.org_settings import org_settings

from . import prompts
from .gateway import LLMUnavailable

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)

MAX_ITERATIONS = 5
MAX_TOOL_RESULT_CHARS = 3000
PERIODS = ["today", "yesterday", "this_week", "last_week", "last_7_days", "last_30_days", "this_month"]
_WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "id": ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"],
}


def resolve_period(period: str, tz: str, now: datetime) -> tuple[datetime, datetime]:
    zone = get_zone(tz)
    utc = get_zone("UTC")
    local = now.astimezone(zone)
    today = local.date()

    def at(d: Any) -> datetime:
        return datetime.combine(d, time(0, 0), tzinfo=zone).astimezone(utc)

    if period == "yesterday":
        return at(today - timedelta(days=1)), at(today)
    if period == "this_week":
        return at(today - timedelta(days=today.weekday())), now
    if period == "last_week":
        monday = today - timedelta(days=today.weekday() + 7)
        return at(monday), at(monday + timedelta(days=7))
    if period == "last_7_days":
        return now - timedelta(days=7), now
    if period == "last_30_days":
        return now - timedelta(days=30), now
    if period == "this_month":
        return at(today.replace(day=1)), now
    return at(today), now


def _period_param() -> dict[str, Any]:
    return {"type": "string", "enum": PERIODS, "description": "Time period in the store's local time"}


def tool_specs(include_workforce: bool) -> list[dict[str, Any]]:
    def fn(name: str, description: str, props: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {"type": "object", "properties": props or {}, "required": required or []},
            },
        }

    specs = [
        fn("get_store_info", "Store name, opening hours, capacity, zones and camera count."),
        fn("get_traffic", "Visitor entries/exits for a period, with hourly or daily breakdown.", {"period": _period_param(), "bucket": {"type": "string", "enum": ["1h", "1d"]}}, ["period"]),
        fn("get_peak_hours", "Busiest hours and days (average entries) for a period.", {"period": _period_param()}, ["period"]),
        fn("get_occupancy", "Peak and average occupancy for a period, optionally for one zone by name.", {"period": _period_param(), "zone_name": {"type": "string"}}, ["period"]),
        fn("get_dwell", "Customer dwell time per zone (median, p90) for a period.", {"period": _period_param()}, ["period"]),
        fn("get_queue_stats", "Queue length and estimated wait per queue zone for a period.", {"period": _period_param()}, ["period"]),
        fn("get_events_summary", "Counts of alerts/events by type, severity and status for a period.", {"period": _period_param()}, ["period"]),
    ]
    if include_workforce:
        specs.append(
            fn(
                "get_workforce_summary",
                "Aggregate staff coverage, idle %, phone and outside-zone minutes by shift, zone or day (never per person).",
                {"period": _period_param(), "group_by": {"type": "string", "enum": ["shift", "zone", "day"]}},
                ["period"],
            )
        )
    return specs


class StoreTools:
    """Tool implementations bound to one store (after the caller's RBAC check)."""

    def __init__(self, ctx: AppContext, session: AsyncSession, store: Store, *, allow_workforce: bool, locale: str, now: datetime) -> None:
        self.ctx = ctx
        self.session = session
        self.store = store
        self.allow_workforce = allow_workforce
        self.locale = locale
        self.now = now
        self.registry: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
            "get_store_info": self.get_store_info,
            "get_traffic": self.get_traffic,
            "get_peak_hours": self.get_peak_hours,
            "get_occupancy": self.get_occupancy,
            "get_dwell": self.get_dwell,
            "get_queue_stats": self.get_queue_stats,
            "get_events_summary": self.get_events_summary,
        }
        if allow_workforce:
            self.registry["get_workforce_summary"] = self.get_workforce_summary

    def _range(self, period: str | None) -> tuple[datetime, datetime]:
        return resolve_period(period if period in PERIODS else "today", self.store.timezone, self.now)

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        impl = self.registry.get(name)
        if impl is None:
            return {"error": f"tool {name} is not available"}
        clean = {k: v for k, v in args.items() if k in ("period", "bucket", "zone_name", "group_by")}
        try:
            return await impl(**clean)
        except TypeError as exc:
            return {"error": f"bad arguments: {exc}"}

    async def get_store_info(self) -> dict[str, Any]:
        zones = await an.store_zones(self.session, self.store.id)
        cams = (await self.session.execute(select(Camera.id).where(Camera.store_id == self.store.id, Camera.deleted_at.is_(None)))).all()
        return {
            "name": self.store.name,
            "timezone": self.store.timezone,
            "opening_hours": self.store.opening_hours,
            "capacity": self.store.capacity,
            "zones": [{"name": z.name, "type": z.type, "capacity": z.capacity} for z in zones],
            "cameras": len(cams),
        }

    async def get_traffic(self, period: str = "today", bucket: str = "1h") -> dict[str, Any]:
        start, end = self._range(period)
        data = await an.traffic(self.ctx, [self.store], start, end, "1d" if bucket == "1d" else "1h")
        pts = [p for p in data["series"][0]["points"] if p["entries"] or p["exits"]]
        tz = self.store.timezone
        fmt = "%Y-%m-%d" if bucket == "1d" else "%Y-%m-%d %H:00"
        return {
            "period": period,
            "entries": data["totals"][0]["entries"],
            "exits": data["totals"][0]["exits"],
            "breakdown": [{"local_time": to_local(p["ts"], tz).strftime(fmt), "entries": p["entries"]} for p in pts],
        }

    async def get_peak_hours(self, period: str = "this_week") -> dict[str, Any]:
        start, end = self._range(period)
        hours = await an.traffic_by_hour(self.ctx, self.store, start, end)
        top_hours = sorted((h for h in hours if h["total_entries"]), key=lambda h: -h["total_entries"])[:5]
        days = await an.daily_entries(self.ctx, self.store, start, end)
        top_days = sorted(days.items(), key=lambda kv: -kv[1])[:3]
        return {
            "period": period,
            "top_hours": [{"hour": f"{h['hour']:02d}:00-{(h['hour'] + 1) % 24:02d}:00", "total_entries": h["total_entries"], "avg_entries_per_day": h["avg_entries"]} for h in top_hours],
            "top_days": [{"date": d.isoformat(), "weekday": _WEEKDAYS["en"][d.weekday()], "entries": n} for d, n in top_days if n],
        }

    async def get_occupancy(self, period: str = "today", zone_name: str | None = None) -> dict[str, Any]:
        start, end = self._range(period)
        zone = None
        if zone_name:
            zones = await an.store_zones(self.session, self.store.id)
            zone = next((z for z in zones if z.name.lower() == zone_name.lower()), None) or next(
                (z for z in zones if zone_name.lower() in z.name.lower()), None
            )
        data = await an.occupancy(self.ctx, self.store, zone, start, end, "1h")
        avg = sum(p["avg"] for p in data["points"]) / len(data["points"]) if data["points"] else None
        peak = data["peak"]
        return {
            "period": period,
            "zone": zone.name if zone else None,
            "capacity": data["capacity"],
            "peak": peak["value"] if peak else None,
            "peak_local_time": to_local(peak["ts"], self.store.timezone).strftime("%Y-%m-%d %H:%M") if peak else None,
            "average": round(avg, 1) if avg is not None else None,
        }

    async def get_dwell(self, period: str = "today") -> dict[str, Any]:
        start, end = self._range(period)
        rows = await an.dwell(self.ctx, self.session, self.store, start, end, role="customer")
        return {"period": period, "zones": [{"zone": r["zone_name"], "visits": r["visits"], "median_seconds": r["median_seconds"], "p90_seconds": r["p90_seconds"]} for r in rows if r["visits"]]}

    async def get_queue_stats(self, period: str = "today") -> dict[str, Any]:
        start, end = self._range(period)
        rows = await an.queues(self.ctx, self.session, self.store, None, start, end, "1d")
        out = []
        for q in rows:
            pts = q["points"]
            waits = [p["avg_wait_seconds"] for p in pts if p["avg_wait_seconds"] is not None]
            out.append(
                {
                    "zone": q["zone_name"],
                    "max_length": max((p["max_length"] for p in pts), default=None),
                    "avg_length": round(sum(p["avg_length"] for p in pts) / len(pts), 2) if pts else None,
                    "avg_wait_seconds": round(sum(waits) / len(waits), 1) if waits else None,
                }
            )
        return {"period": period, "queues": out}

    async def get_events_summary(self, period: str = "today") -> dict[str, Any]:
        start, end = self._range(period)
        return {"period": period, **(await reports.events_summary(self.session, self.store.id, start, end))}

    async def get_workforce_summary(self, period: str = "today", group_by: str = "shift") -> dict[str, Any]:
        if not self.allow_workforce:
            return {"error": "not permitted"}
        start, end = self._range(period)
        report = await reports.workforce(self.ctx, self.session, self.store, start, end, group_by if group_by in ("shift", "zone", "day") else "shift", self.locale)
        keep = ("coverage_pct", "idle_pct", "working_pct", "phone_minutes", "outside_zone_minutes", "events")
        return {
            "period": period,
            "aggregate_only": True,
            "totals": {k: report["totals"][k] for k in keep},
            "rows": [{"label": r["label"], **{k: r[k] for k in keep}} for r in report["rows"]],
        }


def summarize_result(result: dict[str, Any]) -> str:
    if "error" in result:
        return str(result["error"])[:200]
    parts = []
    for key, value in result.items():
        if isinstance(value, (int, float, str)) and key != "period":
            parts.append(f"{key}={value}")
        elif isinstance(value, list):
            parts.append(f"{key}: {len(value)} items")
    return ", ".join(parts)[:300] or "ok"


def _truncate(result: dict[str, Any]) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[: MAX_TOOL_RESULT_CHARS - 20] + '..."(truncated)"'


_BUSIEST = re.compile(r"(paling ramai|tersibuk|paling sibuk|jam (sibuk|ramai|puncak)|busiest|peak hour|rush hour|most crowded)")
_TODAY_TRAFFIC = re.compile(r"((berapa|jumlah).*(pengunjung|orang|pelanggan|tamu|traffic|trafik).*(hari ini|today))|((how many|number of).*(visitors|customers|people|entries).*today)|(traffic today)|(pengunjung hari ini)")


async def fallback_answer(tools: StoreTools, question: str, locale: str) -> dict[str, Any]:
    q = question.lower()
    id_ = not locale.startswith("en")
    if _BUSIEST.search(q):
        period = "this_week"
        if re.search(r"(hari ini|today)", q):
            period = "today"
        elif re.search(r"(minggu lalu|last week)", q):
            period = "last_week"
        result = await tools.get_peak_hours(period)
        call = {"name": "get_peak_hours", "arguments": {"period": period}, "result_summary": summarize_result(result)}
        if result["top_hours"]:
            top = result["top_hours"][0]
            label = {"this_week": "minggu ini", "today": "hari ini", "last_week": "minggu lalu"}[period] if id_ else period.replace("_", " ")
            answer = (
                f"Jam paling ramai {label} adalah {top['hour']} dengan total {top['total_entries']} pengunjung masuk."
                if id_
                else f"The busiest hour {label} was {top['hour']} with {top['total_entries']} entries in total."
            )
        else:
            answer = "Belum ada data pengunjung untuk periode ini." if id_ else "There is no visitor data for this period yet."
        return {"answer": answer, "tool_calls": [call], "source": "fallback", "model": None}
    if _TODAY_TRAFFIC.search(q):
        result = await tools.get_traffic("today", "1h")
        call = {"name": "get_traffic", "arguments": {"period": "today"}, "result_summary": summarize_result(result)}
        answer = (
            f"Hari ini sejauh ini ada {result['entries']} pengunjung masuk dan {result['exits']} keluar."
            if id_
            else f"So far today there were {result['entries']} entries and {result['exits']} exits."
        )
        return {"answer": answer, "tool_calls": [call], "source": "fallback", "model": None}
    answer = (
        "Asisten AI sedang tidak tersedia. Silakan lihat dasbor dan laporan untuk angka terbaru, atau coba lagi nanti."
        if id_
        else "The AI assistant is currently unavailable. Please check the dashboard and reports for the latest numbers, or try again later."
    )
    return {"answer": answer, "tool_calls": [], "source": "fallback", "model": None}


async def chat(
    ctx: AppContext,
    session: AsyncSession,
    store: Store,
    messages: list[dict[str, str]],
    *,
    locale: str,
    allow_workforce: bool,
    now: datetime,
) -> dict[str, Any]:
    loc = "en" if locale.startswith("en") else "id"
    tools = StoreTools(ctx, session, store, allow_workforce=allow_workforce, locale=loc, now=now)
    org = await session.get(Organization, store.org_id)
    cfg = org_settings(org.settings if org else {})
    last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    if not ctx.llm.enabled(cfg.gemini_enabled):
        return await fallback_answer(tools, last_user, loc)
    local = to_local(now, store.timezone)
    system = prompts.CHAT_SYSTEM.format(
        store_name=store.name,
        today=local.date().isoformat(),
        weekday=_WEEKDAYS[loc][local.weekday()],
        timezone=store.timezone,
        now_local=local.strftime("%H:%M"),
        language=prompts.LANG[loc],
    )
    convo: list[dict[str, Any]] = [{"role": "system", "content": system}, *[{"role": m["role"], "content": m["content"]} for m in messages]]
    specs = tool_specs(allow_workforce)
    calls_out: list[dict[str, Any]] = []
    model: str | None = None
    try:
        for _ in range(MAX_ITERATIONS):
            result = await ctx.llm.complete("chat", convo, tools=specs, temperature=0.2, gemini_enabled=cfg.gemini_enabled)
            model = result.model or ctx.llm.model_for("chat")
            if not result.tool_calls:
                answer = (result.content or "").strip()
                if not answer:
                    break
                return {"answer": answer, "tool_calls": calls_out, "source": "gemini", "model": model}
            convo.append(
                {
                    "role": "assistant",
                    "content": result.content or "",
                    "tool_calls": [
                        {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                        for tc in result.tool_calls
                    ],
                }
            )
            for tc in result.tool_calls:
                tool_result = await tools.call(tc.name, tc.arguments)
                calls_out.append({"name": tc.name, "arguments": tc.arguments, "result_summary": summarize_result(tool_result)})
                convo.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": _truncate(tool_result)})
        # Too many iterations / empty answer: ask once more without tools for a final answer.
        final = await ctx.llm.complete("chat", convo, temperature=0.2, gemini_enabled=cfg.gemini_enabled, use_cache=False)
        if final.content:
            return {"answer": final.content.strip(), "tool_calls": calls_out, "source": "gemini", "model": final.model or model}
    except LLMUnavailable as exc:
        log.info("chat falls back: %s", exc)
    fb = await fallback_answer(tools, last_user, loc)
    fb["tool_calls"] = calls_out + fb["tool_calls"]
    return fb
