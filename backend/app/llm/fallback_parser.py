"""Deterministic Indonesian/English sentence -> ``RuleSpec`` parser.

Used when Gemini is unavailable (no key, quota exhausted, invalid output). It recognises the
common rule shapes (phone use, outside zone, occupancy %, queue length / wait, unstaffed zones,
camera health, customers in staff areas, crowding), durations ("3 menit", "5 minutes", "1 jam",
"30 detik"), zone names (fuzzy-matched to the store's zones), schedule cues, severity cues and
notification channel cues.
"""

from __future__ import annotations

import difflib
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from cctv_contracts.rules import RuleSpec, describe_rule

# ------------------------------------------------------------------ vocabulary
_NUMBER_WORDS = {
    # Indonesian
    "setengah": 0.5, "satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5, "enam": 6, "tujuh": 7,
    "delapan": 8, "sembilan": 9, "sepuluh": 10, "sebelas": 11, "lima belas": 15, "dua puluh": 20,
    "tiga puluh": 30, "empat puluh lima": 45, "empat puluh": 40, "enam puluh": 60, "se": 1,
    # English
    "half": 0.5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty five": 45, "forty": 40, "sixty": 60,
}
_UNIT_SECONDS = {
    "detik": 1, "dtk": 1, "second": 1, "seconds": 1, "sec": 1, "secs": 1, "s": 1,
    "menit": 60, "mnt": 60, "minute": 60, "minutes": 60, "min": 60, "mins": 60, "m": 60,
    "jam": 3600, "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600, "h": 3600,
}
_DURATION_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(detik|dtk|seconds?|secs?|menit|mnt|minutes?|mins?|jam|hours?|hrs?|[smh])(?![a-z])"
)
_SYNONYMS = {
    "kasir": "cashier counter",
    "antrean": "queue",
    "antrian": "queue",
    "meja": "table",
    "gudang": "storage",
    "pintu masuk": "entrance",
    "pintu": "entrance",
    "area duduk": "seating",
    "tempat duduk": "seating",
    "ruang istirahat": "break",
    "istirahat": "break",
    "dapur": "kitchen",
}
_STOP_TOKENS = {"area", "zone", "zona", "the", "di", "ke", "and", "dan", "of", "only", "staff", "(staff", "only)"}
# Words that also occur in ordinary sentences ("main" = "play" in Indonesian): they can support a
# zone match but never establish one on their own.
_GENERIC_TOKENS = {"main", "front", "back", "corner", "room", "side", "left", "right", "new", "old", "big", "small", "depan", "belakang"}

_CUSTOMER = re.compile(r"\b(customers?|pelanggan|tamu|pengunjung|visitors?|guests?)\b")
_EMPLOYEE = re.compile(r"\b(employees?|staff|karyawan|pegawai|barista|kasir|cashier|crew|pekerja)\b")


@dataclass
class ZoneRef:
    id: uuid.UUID
    name: str
    type: str


@dataclass
class ParseResult:
    rule: RuleSpec | None
    warnings: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    t = text.lower().replace("’", "'")
    t = re.sub(r"[\u2013\u2014]", "-", t)
    return " ".join(t.split())


def _replace_number_words(text: str) -> str:
    for word in sorted(_NUMBER_WORDS, key=len, reverse=True):
        if word in ("a", "an", "se"):
            continue
        value = _NUMBER_WORDS[word]
        text = re.sub(rf"\b{re.escape(word)}\b", f"{value:g}", text)
    # "a minute" / "an hour" / "sejam" / "semenit"
    text = re.sub(r"\b(a|an)\s+(minute|hour|second)\b", r"1 \2", text)
    text = re.sub(r"\bse(jam|menit|detik)\b", r"1 \1", text)
    return text


def parse_durations(text: str) -> list[float]:
    out = []
    for num, unit in _DURATION_RE.findall(text):
        try:
            value = float(num.replace(",", "."))
        except ValueError:
            continue
        out.append(value * _UNIT_SECONDS.get(unit, 60))
    return out


def _numbers_with(text: str, pattern: str) -> list[float]:
    vals = []
    for m in re.finditer(pattern, text):
        try:
            vals.append(float(m.group(1).replace(",", ".")))
        except (ValueError, IndexError):
            continue
    return vals


def _operator(text: str) -> str:
    if re.search(r"(at least|minimal|minimum|paling sedikit|>=|sekurang-kurangnya)", text):
        return ">="
    if re.search(r"(less than|below|under|fewer than|kurang dari|di bawah|<)", text):
        return "<"
    return ">"


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text)


def match_zone(text: str, zones: list[ZoneRef]) -> ZoneRef | None:
    expanded = text
    for src, dst in _SYNONYMS.items():
        expanded = re.sub(rf"\b{re.escape(src)}\b", f"{src} {dst}", expanded)
    words = _tokens(expanded)
    best: tuple[float, ZoneRef] | None = None
    for z in zones:
        ztokens = [t for t in _tokens(z.name.lower()) if t not in _STOP_TOKENS] or _tokens(z.name.lower())
        if not ztokens:
            continue
        hits = 0.0
        distinctive = False
        for zt in ztokens:
            if zt.isdigit():
                hits += 1.0 if zt in words else 0.0
                continue
            ratio = max((difflib.SequenceMatcher(None, zt, w).ratio() for w in words), default=0.0)
            if ratio >= 0.85:
                hits += 1.0
                distinctive = distinctive or zt not in _GENERIC_TOKENS
        if not distinctive:
            continue
        score = hits / len(ztokens)
        has_digit = any(t.isdigit() for t in ztokens)
        if has_digit and score < 1.0:
            continue
        if score >= 0.5 and (best is None or score > best[0] or (score == best[0] and len(ztokens) > len(_tokens(best[1].name)))):
            best = (score, z)
    return best[1] if best else None


def _schedule(text: str) -> dict[str, Any] | None:
    window = re.search(r"\b(\d{1,2})[.:](\d{2})\s*(?:-|to|until|sampai|hingga|s/d|sd)\s*(\d{1,2})[.:](\d{2})\b", text)
    if window:
        h1, m1, h2, m2 = (int(g) for g in window.groups())
        if h1 < 24 and h2 < 24 and m1 < 60 and m2 < 60:
            days = [0, 1, 2, 3, 4, 5, 6]
            if re.search(r"(weekend|akhir pekan|sabtu.{0,8}minggu)", text):
                days = [5, 6]
            elif re.search(r"(weekdays?|hari kerja|senin.{0,10}jumat|monday.{0,12}friday)", text):
                days = [0, 1, 2, 3, 4]
            return {"mode": "custom", "windows": [{"days": days, "start": f"{h1:02d}:{m1:02d}", "end": f"{h2:02d}:{m2:02d}"}]}
    if re.search(r"(during (the |their |a )?shifts?|selama shift|saat shift|ketika shift|jam kerja|working hours|on shift)", text):
        return {"mode": "shift"}
    if re.search(r"(opening hours|business hours|when (the store is )?open|jam buka|saat buka|jam operasional|selama buka|toko buka)", text):
        return {"mode": "opening_hours"}
    if re.search(r"(always|24/7|kapan saja|setiap saat|selalu)", text):
        return {"mode": "always"}
    return None


def _severity(text: str) -> str | None:
    if re.search(r"\b(urgent|urgently|darurat|critical|kritis|segera|emergency)\b", text):
        return "critical"
    if re.search(r"\b(important|penting|high|tinggi|serius|serious)\b", text):
        return "high"
    if re.search(r"\b(low|rendah|minor|ringan)\b", text):
        return "low"
    if re.search(r"\b(medium|sedang|normal)\b", text):
        return "medium"
    return None


def _channels(text: str) -> list[str]:
    channels = ["in_app"]
    if re.search(r"\btelegram\b", text):
        channels.append("telegram")
    if re.search(r"\b(whatsapp|wa)\b", text):
        channels.append("whatsapp")
    if re.search(r"\b(e-?mail|surel)\b", text):
        channels.append("email")
    if re.search(r"\bwebhook\b", text):
        channels.append("webhook")
    return channels


@dataclass
class _Intent:
    metric: str
    subject: str
    operator: str
    threshold: Any
    default_duration: int
    default_schedule: str
    severity: str = "medium"
    scope: dict[str, Any] = field(default_factory=dict)
    duration_is_threshold: bool = False


def _intent(text: str) -> _Intent | None:
    customer = bool(_CUSTOMER.search(text))
    employee = bool(_EMPLOYEE.search(text))
    if re.search(r"(kamera|camera|cctv)", text):
        if re.search(r"(terhalang|tertutup|blocked|covered|obstructed|ditutup)", text):
            return _Intent("camera_blocked", "camera", "==", True, 60, "always", "high")
        if re.search(r"(bergeser|moved|shifted|berpindah|digeser)", text):
            return _Intent("camera_moved", "camera", "==", True, 30, "always", "medium")
        if re.search(r"(gelap|low light|dark|cahaya kurang|kurang cahaya|redup)", text):
            return _Intent("camera_low_light", "camera", "==", True, 600, "opening_hours", "low")
        if re.search(r"(offline|mati|down|disconnected|terputus|tidak aktif|lost|hilang sinyal|no signal|tidak ada gambar)", text):
            return _Intent("camera_offline", "camera", "==", True, 120, "always", "high")
    if re.search(r"\b(phone|phones|ponsel|hp|handphone|smartphone|gadget|telepon|gawai|main hp)\b", text):
        return _Intent("phone_use", "customer" if customer and not employee else "employee", "==", True, 180, "shift" if not customer else "opening_hours")
    if re.search(r"(outside (of )?(their |the |his |her |assigned |own )*(work )?zones?|out of (the |their )?zones?|leaves? (their |the )?(work )?zones?|left (their |the )?zones?|away from (their |the )?(station|zone)|di luar zona|keluar (dari )?zona|meninggalkan zona|tidak (berada )?di zona|luar area kerja|meninggalkan (area|pos))", text):
        return _Intent("outside_assigned_zone", "employee", "==", True, 300, "shift")
    if customer and re.search(r"(staff[ -]only|staff area|khusus staf|khusus karyawan|area staf|restricted|terlarang|dilarang|gudang|storage|dapur|kitchen|belakang)", text):
        return _Intent("in_zone", "customer", "==", True, 10, "always", "high", scope={"zone_types": ["staff_only", "restricted"]})
    if re.search(r"(unstaffed|no staff|no one|nobody|without staff|empty|kosong|tidak ada (staf|karyawan|orang|yang jaga|petugas)|tanpa (staf|karyawan|petugas)|tidak dijaga|ditinggal)", text):
        return _Intent("staff_count", "zone", "==", 0, 300, "shift", scope={"zone_types": ["work", "counter"]})
    if re.search(r"(waiting time|wait time|waktu tunggu|menunggu|lama antre|lama antri|wait)", text) and re.search(r"(queue|antre|antri|wait|tunggu)", text):
        return _Intent("queue_wait_seconds", "zone", ">", None, 60, "opening_hours", "high", scope={"zone_types": ["queue"]}, duration_is_threshold=True)
    if re.search(r"(queue|antrean|antrian|antre|antri|line of)", text):
        n = _numbers_with(text, r"(\d+(?:[.,]\d+)?)\s*(?:orang|people|persons?|customers?|pelanggan|pax)")
        return _Intent("queue_length", "zone", _operator(text), n[0] if n else 6, 120, "opening_hours", "high", scope={"zone_types": ["queue"]})
    if re.search(r"(crowded|padat|kepadatan|density|desak)", text):
        n = _numbers_with(text, r"(\d+(?:[.,]\d+)?)\s*(?:orang|people|persons?)\s*(?:/|per)\s*(?:m2|m²|meter)")
        return _Intent("density", "zone", ">", n[0] if n else 1.5, 300, "opening_hours")
    if re.search(r"(occupancy|okupansi|kapasitas|capacity|full|penuh|ramai|jumlah (orang|pengunjung)|visitors in)", text):
        pct = _numbers_with(text, r"(\d+(?:[.,]\d+)?)\s*(?:%|persen|percent)")
        if pct:
            return _Intent("occupancy_pct", "store", _operator(text), pct[0], 60, "opening_hours", "high")
        n = _numbers_with(text, r"(\d+(?:[.,]\d+)?)\s*(?:orang|people|persons?|pengunjung|visitors?|customers?|pelanggan)")
        if n:
            return _Intent("occupancy_count", "store", _operator(text), n[0], 60, "opening_hours", "high")
        return _Intent("occupancy_pct", "store", ">", 80, 60, "opening_hours", "high")
    return None


def parse_rule_text(text: str, zones: list[ZoneRef], staff_roles: list[str], locale: str = "id") -> ParseResult:
    loc = "en" if locale.startswith("en") else "id"
    raw = _norm(text)
    t = _replace_number_words(raw)
    warnings: list[str] = []
    intent = _intent(t)
    if intent is None:
        msg = (
            "Kalimat tidak dikenali sebagai aturan. Contoh: \"Karyawan main HP lebih dari 3 menit selama shift\"."
            if loc == "id"
            else "The sentence was not recognised as a rule. Example: \"Employee uses phone for more than 3 minutes during shift\"."
        )
        return ParseResult(None, [msg])
    durations = parse_durations(t)
    duration = intent.default_duration
    threshold = intent.threshold
    if intent.duration_is_threshold:
        if durations:
            threshold = durations[0]
            duration = int(durations[1]) if len(durations) > 1 else intent.default_duration
        else:
            threshold = 300
            warnings.append("Tidak ada waktu tunggu yang disebutkan; memakai 5 menit." if loc == "id" else "No wait time given; using 5 minutes.")
    elif durations:
        duration = int(round(durations[0]))
    else:
        warnings.append(
            f"Durasi tidak disebutkan; memakai {intent.default_duration // 60 or intent.default_duration} "
            + ("menit." if intent.default_duration >= 60 else "detik.")
            if loc == "id"
            else f"No duration given; using {intent.default_duration // 60 or intent.default_duration} "
            + ("minutes." if intent.default_duration >= 60 else "seconds.")
        )
    scope: dict[str, Any] = dict(intent.scope)
    zone = match_zone(t, zones)
    if zone is not None:
        if intent.subject in ("zone", "employee", "customer", "person") or intent.metric in ("occupancy_pct", "occupancy_count"):
            if intent.metric in ("occupancy_pct", "occupancy_count"):
                intent.subject = "zone"
            if intent.metric in ("queue_length", "queue_wait_seconds") and zone.type != "queue":
                warnings.append(
                    f"Zona \"{zone.name}\" bukan zona antrean." if loc == "id" else f"Zone \"{zone.name}\" is not a queue zone."
                )
            else:
                scope = {"zone_ids": [str(zone.id)]}
    elif intent.metric == "in_zone":
        pass
    roles = [r for r in staff_roles if re.search(rf"\b{re.escape(r)}\b", t) or (r == "cashier" and re.search(r"\bkasir\b", t))]
    if roles and intent.subject == "employee":
        scope["roles"] = roles
    schedule = _schedule(t) or {"mode": intent.default_schedule}
    if schedule["mode"] == "shift" and intent.subject not in ("employee", "zone"):
        schedule = {"mode": "opening_hours"}
    severity = _severity(t) or intent.severity
    actions = [{"channel": c} for c in _channels(t)]
    data: dict[str, Any] = {
        "name": "draft",
        "subject": intent.subject,
        "metric": intent.metric,
        "operator": intent.operator,
        "threshold": threshold,
        "duration_seconds": max(0, min(duration, 86_400)),
        "schedule": schedule,
        "scope": scope,
        "severity": severity,
        "actions": actions,
    }
    try:
        spec = RuleSpec.model_validate(data)
    except ValidationError as exc:
        err = exc.errors()[0].get("msg", "invalid rule") if exc.errors() else "invalid rule"
        return ParseResult(None, [*warnings, str(err)])
    name = describe_rule(spec, loc)
    if len(name) > 120:
        name = name[:117] + "..."
    spec = spec.model_copy(update={"name": name[:1].upper() + name[1:]})
    return ParseResult(spec, warnings)
