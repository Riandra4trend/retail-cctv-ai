"""Deterministic "Ask the store" answers for when Gemini is off, unconfigured or unavailable.

Common questions (Indonesian and English) are recognised with keyword rules, answered with the
same store-bound tools the model would call, and phrased from the results. A question can cover
several topics ("pengunjung dan antrean kemarin"); a comparison ("dibanding minggu lalu",
"vs yesterday") adds the previous equivalent period for visitor counts. A follow-up that only
changes the period ("kalau kemarin?") reuses the topic of the previous question.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from cctv_contracts.rules import format_duration

if TYPE_CHECKING:
    from .chat import StoreTools

MAX_TOPICS = 3

_PERIOD_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("yesterday", re.compile(r"\b(kemarin|kemaren|yesterday)\b")),
    ("last_week", re.compile(r"\b(minggu|pekan) lalu\b|\blast week\b")),
    ("this_week", re.compile(r"\b(minggu|pekan) ini\b|\bthis week\b")),
    ("last_30_days", re.compile(r"\b30 hari\b|\bsebulan terakhir\b|\blast 30 days\b|\bpast (30 days|month)\b")),
    ("this_month", re.compile(r"\bbulan ini\b|\bthis month\b")),
    ("last_7_days", re.compile(r"\b7 hari\b|\bseminggu terakhir\b|\blast 7 days\b|\bpast (7 days|week)\b")),
    ("today", re.compile(r"\b(hari ini|today|sekarang|saat ini|right now|so far)\b")),
]
_COMPARE = re.compile(r"\b(dibandingkan|dibanding|bandingkan|banding|versus|vs|compared to|compared with|compare)\b")
_WEEK_WORD = re.compile(r"\b(minggu|pekan|week)\b")

_TOPICS: list[tuple[str, re.Pattern[str]]] = [
    (
        "help",
        re.compile(
            r"^\s*(halo|hallo|hai|hi|hello|hey|pagi|siang|sore|malam|selamat (pagi|siang|sore|malam)|tes|test)\b[\s!.?]*$"
            r"|\b(bantuan|help|apa (saja )?yang bisa|bisa (bantu )?apa|what can you|cara pakai|how do i use)\b"
        ),
    ),
    (
        "peak",
        re.compile(
            r"(paling ramai|teramai|tersibuk|paling sibuk|jam (sibuk|ramai|puncak)|hari (sibuk|ramai|puncak)"
            r"|busiest|peak (hour|time|day)|rush hour|most crowded|paling banyak (pengunjung|pelanggan|tamu))"
        ),
    ),
    ("queue", re.compile(r"(antre|antri|antrean|antrian|queue|waktu tunggu|menunggu|\bwait)")),
    (
        "dwell",
        re.compile(
            r"(waktu tinggal|dwell|lama (pelanggan|pengunjung|tamu|berkunjung|di toko|tinggal|duduk)|waktu kunjungan"
            r"|lama kunjungan|durasi (kunjungan|tinggal)|time spent|stay(ed)? (the )?longest)"
        ),
    ),
    (
        "occupancy",
        re.compile(
            r"(okupansi|occupancy|kapasitas|penuh\b|\bfull\b|berapa orang di|di dalam toko|inside the store"
            r"|ramai (sekarang|saat ini)|sedang ramai|how crowded)"
        ),
    ),
    ("events", re.compile(r"(kejadian|peringatan|alert|insiden|incident|\bevents?\b|pelanggaran|alarm)")),
    (
        "workforce",
        re.compile(
            r"(staf|staff|karyawan|pegawai|barista|kasir|crew|employee|kinerja|performa|produktiv|main hp|pakai hp"
            r"|ponsel|handphone|\bhp\b|\bphone\b|idle|menganggur|cakupan|coverage)"
        ),
    ),
    (
        "traffic",
        re.compile(
            r"(pengunjung|pelanggan|tamu|customer|visitor|traffic|trafik|footfall|yang datang|orang (masuk|datang)"
            r"|berapa orang|entries|jumlah kunjungan|how many people)"
        ),
    ),
    (
        "store",
        re.compile(
            r"(jam buka|jam operasional|buka jam|tutup jam|jam tutup|opening hours|open(ing)? time|closing time"
            r"|berapa kamera|jumlah kamera|zona apa|daftar zona|which zones|how many cameras|info toko|store info)"
        ),
    ),
]
# Generic "how long" only means dwell time when no other topic matched (e.g. not "berapa lama antre").
_HOW_LONG = re.compile(r"\b(berapa lama|how long)\b")

_DEFAULT_PERIOD = {"peak": "this_week"}

_LABELS = {
    "id": {
        "today": "hari ini",
        "yesterday": "kemarin",
        "this_week": "minggu ini",
        "last_week": "minggu lalu",
        "last_7_days": "7 hari terakhir",
        "last_30_days": "30 hari terakhir",
        "this_month": "bulan ini",
    },
    "en": {
        "today": "today",
        "yesterday": "yesterday",
        "this_week": "this week",
        "last_week": "last week",
        "last_7_days": "in the last 7 days",
        "last_30_days": "in the last 30 days",
        "this_month": "this month",
    },
}
_MULTI_DAY = {"this_week", "last_week", "last_7_days", "last_30_days", "this_month"}
_WEEKDAYS = {
    "id": ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}
_EVENT_TYPES = {
    "id": {
        "phone_use": "penggunaan ponsel",
        "outside_assigned_zone": "di luar zona tugas",
        "queue_length": "antrean panjang",
        "occupancy_pct": "okupansi tinggi",
        "staff_count": "kekurangan staf",
        "in_zone": "orang di zona",
        "camera_offline": "kamera offline",
        "camera_moved": "kamera bergeser",
    },
    "en": {
        "phone_use": "phone use",
        "outside_assigned_zone": "outside assigned zone",
        "queue_length": "long queue",
        "occupancy_pct": "high occupancy",
        "staff_count": "understaffing",
        "in_zone": "person in zone",
        "camera_offline": "camera offline",
        "camera_moved": "camera moved",
    },
}

Answer = tuple[str, dict[str, Any] | None]


def detect_period(text: str, default: str = "today") -> str:
    for name, rx in _PERIOD_RULES:
        if rx.search(text):
            return name
    return default


def detect_topics(text: str) -> list[str]:
    found = [name for name, rx in _TOPICS if rx.search(text)]
    if "help" in found and len(found) > 1:
        found.remove("help")  # "halo, berapa pengunjung hari ini?" is a real question
    if "peak" in found and "traffic" in found:
        found.remove("traffic")  # "hari apa paling banyak pengunjung" asks for the peak
    if not found and _HOW_LONG.search(text):
        found.append("dwell")
    return found[:MAX_TOPICS]


def _num(value: float | int | None, id_: bool, digits: int = 1) -> str:
    if value is None:
        return "-"
    if isinstance(value, int) or float(value).is_integer():
        text = f"{int(round(value)):,}"
        return text.replace(",", ".") if id_ else text
    text = f"{value:,.{digits}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".") if id_ else text


def _dur(seconds: float | None, loc: str) -> str:
    return format_duration(seconds, loc) if seconds is not None else "-"


def _pct_change(now: float, before: float) -> float | None:
    return round((now - before) / before * 100.0, 1) if before else None


def _call(name: str, arguments: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    from .chat import summarize_result  # local import: chat imports this module

    return {"name": name, "arguments": arguments, "result_summary": summarize_result(result)}


class _Answerer:
    def __init__(self, tools: StoreTools, loc: str) -> None:
        self.tools = tools
        self.loc = loc
        self.id_ = loc == "id"

    def label(self, period: str) -> str:
        return _LABELS[self.loc][period]

    def t(self, id_text: str, en_text: str) -> str:
        return id_text if self.id_ else en_text

    # ------------------------------------------------------------------ topics

    async def peak(self, period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_peak_hours(period)
        call = _call("get_peak_hours", {"period": period}, result)
        hours = result["top_hours"]
        if not hours:
            return self.t("Belum ada data pengunjung untuk periode ini.", "There is no visitor data for this period yet."), call
        top, rest = hours[0], hours[1:3]
        label = self.label(period)
        text = self.t(
            f"Jam paling ramai {label} adalah {top['hour']} dengan total {_num(top['total_entries'], True)} pengunjung masuk",
            f"The busiest hour {label} was {top['hour']} with {_num(top['total_entries'], False)} entries in total",
        )
        if rest:
            others = ", ".join(f"{h['hour']} ({_num(h['total_entries'], self.id_)})" for h in rest)
            text += self.t(f", disusul {others}", f", followed by {others}")
        text += "."
        if period in _MULTI_DAY and result["top_days"]:
            day = result["top_days"][0]
            d = date.fromisoformat(day["date"])
            text += self.t(
                f" Hari tersibuk: {_WEEKDAYS['id'][d.weekday()]} {d.day}/{d.month} ({_num(day['entries'], True)} pengunjung).",
                f" Busiest day: {_WEEKDAYS['en'][d.weekday()]} {d.month}/{d.day} ({_num(day['entries'], False)} entries).",
            )
        return text, call

    async def traffic(self, period: str, compare: str | None) -> Answer:
        multi = period in _MULTI_DAY
        result = await self.tools.get_traffic(period, "1d" if multi else "1h")
        call = _call("get_traffic", {"period": period}, result)
        entries, exits = result["entries"], result["exits"]
        label = self.label(period)
        if period == "today":
            text = self.t(
                f"Hari ini sejauh ini ada {_num(entries, True)} pengunjung masuk dan {_num(exits, True)} keluar.",
                f"So far today there were {_num(entries, False)} entries and {_num(exits, False)} exits.",
            )
        else:
            text = self.t(
                f"{label.capitalize()} ada {_num(entries, True)} pengunjung masuk dan {_num(exits, True)} keluar.",
                f"{label.capitalize()} there were {_num(entries, False)} entries and {_num(exits, False)} exits.",
            )
        if multi and result["breakdown"]:
            avg = entries / len(result["breakdown"])
            text = text[:-1] + self.t(f" (rata-rata {_num(round(avg), True)} per hari).", f" (about {_num(round(avg), False)} per day).")
        if compare is not None:
            text += " " + await self._compare_traffic(period, compare, entries)
        return text, call

    async def _compare_traffic(self, period: str, compare: str, entries: int) -> str:
        start, end = self.tools._range(period)
        if period in ("today", "yesterday"):
            weekly = bool(_WEEK_WORD.search(compare))
            shift = timedelta(days=7 if weekly else 1)
            if period == "today":
                what = self.t(
                    "hari yang sama minggu lalu pada jam yang sama" if weekly else "kemarin pada jam yang sama",
                    "the same day last week at this time" if weekly else "yesterday at this time",
                )
            else:
                what = self.t(
                    "hari yang sama minggu sebelumnya" if weekly else "hari sebelumnya",
                    "the same day the week before" if weekly else "the day before",
                )
        elif period in ("this_week", "last_week", "last_7_days"):
            shift = timedelta(days=7)
            what = self.t(
                "minggu lalu pada titik yang sama" if period == "this_week" else "7 hari sebelumnya",
                "last week at the same point" if period == "this_week" else "the 7 days before",
            )
        else:
            shift = timedelta(days=30)
            what = self.t("30 hari sebelumnya", "the previous 30 days")
        before = await self.tools.traffic_between(start - shift, end - shift)
        change = _pct_change(entries, before)
        if change is None:
            return self.t(f"Belum ada data untuk {what} sebagai pembanding.", f"There is no data for {what} to compare with.")
        if change == 0:
            return self.t(f"Sama dengan {what} ({_num(before, True)}).", f"The same as {what} ({_num(before, False)}).")
        up = change > 0
        return self.t(
            f"Dibanding {what} ({_num(before, True)}), {'naik' if up else 'turun'} {_num(abs(change), True)}%.",
            f"Compared with {what} ({_num(before, False)}), that is {'up' if up else 'down'} {_num(abs(change), False)}%.",
        )

    async def queue(self, period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_queue_stats(period)
        call = _call("get_queue_stats", {"period": period}, result)
        label = self.label(period)
        rows = [q for q in result["queues"] if q["avg_wait_seconds"] is not None or q["max_length"]]
        if not rows:
            return self.t(f"Belum ada data antrean {label}.", f"There is no queue data {label} yet."), call
        if len(rows) == 1:
            q = rows[0]
            return (
                self.t(
                    f"Rata-rata waktu antre {label} di {q['zone']} adalah {_dur(q['avg_wait_seconds'], 'id')}, "
                    f"dengan antrean terpanjang {_num(q['max_length'], True)} orang.",
                    f"The average queue wait {label} at {q['zone']} was {_dur(q['avg_wait_seconds'], 'en')}, "
                    f"with at most {_num(q['max_length'], False)} people in line.",
                ),
                call,
            )
        lines = [
            self.t(
                f"• {q['zone']}: rata-rata menunggu {_dur(q['avg_wait_seconds'], 'id')}, terpanjang {_num(q['max_length'], True)} orang",
                f"• {q['zone']}: average wait {_dur(q['avg_wait_seconds'], 'en')}, longest {_num(q['max_length'], False)} people",
            )
            for q in rows
        ]
        return self.t(f"Antrean {label}:", f"Queues {label}:") + "\n" + "\n".join(lines), call

    async def dwell(self, period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_dwell(period)
        call = _call("get_dwell", {"period": period}, result)
        zones = sorted((z for z in result["zones"] if z["median_seconds"] is not None), key=lambda z: -z["median_seconds"])
        label = self.label(period)
        if not zones:
            return self.t(f"Belum ada data waktu tinggal {label}.", f"There is no dwell-time data {label} yet."), call
        top = zones[0]
        text = self.t(
            f"Waktu tinggal terlama {label} ada di {top['zone']}: median {_dur(top['median_seconds'], 'id')} dari {_num(top['visits'], True)} kunjungan.",
            f"The longest dwell {label} was in {top['zone']}: median {_dur(top['median_seconds'], 'en')} over {_num(top['visits'], False)} visits.",
        )
        if len(zones) > 1:
            others = ", ".join(f"{z['zone']} ({_dur(z['median_seconds'], self.loc)})" for z in zones[1:3])
            text += self.t(f" Berikutnya: {others}.", f" Next: {others}.")
        return text, call

    async def occupancy(self, period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_occupancy(period)
        call = _call("get_occupancy", {"period": period}, result)
        label = self.label(period)
        if result["peak"] is None:
            return self.t(f"Belum ada data okupansi {label}.", f"There is no occupancy data {label} yet."), call
        when = (result["peak_local_time"] or "")[-5:]
        if period in _MULTI_DAY and result["peak_local_time"]:
            d = date.fromisoformat(result["peak_local_time"][:10])
            when = self.t(f"{_WEEKDAYS['id'][d.weekday()]} {d.day}/{d.month} pukul {when}", f"{_WEEKDAYS['en'][d.weekday()]} {d.month}/{d.day} at {when}")
        elif when:
            when = self.t(f"pukul {when}", f"at {when}")
        cap = result["capacity"]
        share = self.t(f" ({_num(round(result['peak'] / cap * 100), True)}% kapasitas {cap})", f" ({_num(round(result['peak'] / cap * 100), False)}% of the {cap} capacity)") if cap else ""
        return (
            self.t(
                f"Okupansi puncak {label} adalah {_num(result['peak'], True)} orang {when}{share}; rata-rata {_num(result['average'], True)} orang.",
                f"Peak occupancy {label} was {_num(result['peak'], False)} people {when}{share}; on average {_num(result['average'], False)}.",
            ),
            call,
        )

    async def events(self, period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_events_summary(period)
        call = _call("get_events_summary", {"period": period}, result)
        label = self.label(period)
        total = result["total"]
        if not total:
            return self.t(f"Tidak ada kejadian {label}.", f"There were no events {label}."), call
        names = _EVENT_TYPES[self.loc]
        top = sorted(result["by_type"].items(), key=lambda kv: -kv[1])[:3]
        kinds = ", ".join(f"{names.get(k, k.replace('_', ' '))} ({_num(n, self.id_)})" for k, n in top)
        return (
            self.t(
                f"{label.capitalize()} ada {_num(total, True)} kejadian, {_num(result['open'], True)} masih terbuka. Terbanyak: {kinds}.",
                f"{label.capitalize()} there were {_num(total, False)} events, {_num(result['open'], False)} still open. Most common: {kinds}.",
            ),
            call,
        )

    async def workforce(self, period: str, _compare: str | None) -> Answer:
        if not self.tools.allow_workforce:
            return (
                self.t(
                    "Pertanyaan tentang staf memerlukan izin laporan tenaga kerja.",
                    "Questions about staff need the workforce report permission.",
                ),
                None,
            )
        result = await self.tools.get_workforce_summary(period, "shift")
        call = _call("get_workforce_summary", {"period": period}, result)
        tot = result["totals"]
        label = self.label(period)
        if tot.get("coverage_pct") is None and not tot.get("phone_minutes"):
            return self.t(f"Belum ada data staf {label}.", f"There is no staff data {label} yet."), call
        return (
            self.t(
                f"Ringkasan staf {label} (agregat, bukan per orang): cakupan zona kerja {_num(tot.get('coverage_pct'), True)}%, "
                f"waktu idle {_num(tot.get('idle_pct'), True)}%, penggunaan ponsel {_num(tot.get('phone_minutes'), True)} menit, "
                f"di luar zona tugas {_num(tot.get('outside_zone_minutes'), True)} menit.",
                f"Staff summary {label} (aggregate, never per person): work-zone coverage {_num(tot.get('coverage_pct'), False)}%, "
                f"idle {_num(tot.get('idle_pct'), False)}%, phone use {_num(tot.get('phone_minutes'), False)} min, "
                f"outside assigned zone {_num(tot.get('outside_zone_minutes'), False)} min.",
            ),
            call,
        )

    async def store(self, _period: str, _compare: str | None) -> Answer:
        result = await self.tools.get_store_info()
        call = _call("get_store_info", {}, result)
        hours = []
        for window in result.get("opening_hours") or []:
            if isinstance(window, dict) and window.get("start") and window.get("end"):
                days = window.get("days") or []
                every = len(days) == 7
                day_names = self.t("setiap hari", "every day") if every else ", ".join(_WEEKDAYS[self.loc][d][:3] for d in days)
                hours.append(f"{window['start']}–{window['end']} ({day_names})")
        zones = [z["name"] for z in result["zones"]]
        zone_text = ", ".join(zones[:6]) + ("…" if len(zones) > 6 else "")
        text = self.t(
            f"{result['name']}: jam buka {'; '.join(hours) or '-'}, kapasitas {_num(result['capacity'], True)} orang, "
            f"{_num(result['cameras'], True)} kamera dan {len(zones)} zona ({zone_text}).",
            f"{result['name']}: open {'; '.join(hours) or '-'}, capacity {_num(result['capacity'], False)} people, "
            f"{_num(result['cameras'], False)} cameras and {len(zones)} zones ({zone_text}).",
        )
        return text, call

    def help(self) -> str:
        name = self.tools.store.name
        return self.t(
            f"Halo! Saya bisa menjawab pertanyaan tentang {name} dari metrik agregat (tanpa video): jumlah pengunjung dan "
            "perbandingannya, jam atau hari tersibuk, okupansi, antrean, waktu tinggal per zona, kejadian, dan ringkasan staf.\n"
            + _EXAMPLES["id"],
            f"Hi! I can answer questions about {name} from aggregated metrics (never video): visitor counts and comparisons, "
            "busiest hours or days, occupancy, queues, dwell time per zone, events and a staff summary.\n" + _EXAMPLES["en"],
        )


_EXAMPLES = {
    "id": "Contoh:\n• Berapa pengunjung hari ini dibanding kemarin?\n• Jam berapa paling ramai minggu ini?\n"
    "• Berapa rata-rata waktu antre kemarin?\n• Zona mana yang waktu tinggalnya paling lama?\n• Ada kejadian apa saja hari ini?",
    "en": "For example:\n• How many visitors today compared with yesterday?\n• What was the busiest hour this week?\n"
    "• What was the average queue wait yesterday?\n• Which zone had the longest dwell time?\n• What events happened today?",
}


async def fallback_answer(tools: StoreTools, question: str, locale: str, history: Sequence[str] = ()) -> dict[str, Any]:
    """Answer ``question`` without an LLM. ``history`` holds the earlier user questions, oldest first."""
    loc = "en" if locale.startswith("en") else "id"
    answerer = _Answerer(tools, loc)
    q = " ".join(question.lower().split())
    parts = _COMPARE.split(q, maxsplit=1)
    main = parts[0]
    compare = parts[-1] if len(parts) > 1 else None
    topics = detect_topics(q)
    if not topics:
        # Follow-up such as "kalau kemarin?" / "and last week?": reuse the previous question's topic.
        for previous in reversed(history):
            prev = detect_topics(" ".join(previous.lower().split()))
            if prev and prev != ["help"] and detect_period(q, "") != "":
                topics = prev
                break
    if topics == ["help"]:
        return {"answer": answerer.help(), "tool_calls": [], "source": "fallback", "model": None}
    if not topics:
        answer = answerer.t(
            "Asisten AI sedang tidak tersedia, jadi saya hanya bisa menjawab pertanyaan umum tentang toko. " + _EXAMPLES["id"],
            "The AI assistant is currently unavailable, so I can only answer common questions about the store. " + _EXAMPLES["en"],
        )
        return {"answer": answer, "tool_calls": [], "source": "fallback", "model": None}
    handlers: dict[str, Callable[[str, str | None], Awaitable[Answer]]] = {
        "peak": answerer.peak,
        "traffic": answerer.traffic,
        "queue": answerer.queue,
        "dwell": answerer.dwell,
        "occupancy": answerer.occupancy,
        "events": answerer.events,
        "workforce": answerer.workforce,
        "store": answerer.store,
    }
    texts: list[str] = []
    calls: list[dict[str, Any]] = []
    for topic in topics:
        if topic == "help":
            continue
        period = detect_period(main, _DEFAULT_PERIOD.get(topic, "today"))
        text, call = await handlers[topic](period, compare if topic == "traffic" else None)
        texts.append(text)
        if call is not None:
            calls.append(call)
    return {"answer": "\n\n".join(texts), "tool_calls": calls, "source": "fallback", "model": None}
