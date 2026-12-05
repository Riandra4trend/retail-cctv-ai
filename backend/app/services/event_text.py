"""Localized event titles and notification texts (Indonesian / English)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from cctv_contracts.rules import METRICS, RuleMetric, ValueType, format_duration
from cctv_contracts.schedule import to_local

SEVERITY_LABELS = {
    "en": {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"},
    "id": {"critical": "Kritis", "high": "Tinggi", "medium": "Sedang", "low": "Rendah"},
}

PLACE_SEPARATOR = " · "

_UNITS = {"en": {"people": "people", "people/m2": "people/m²"}, "id": {"people": "orang", "people/m2": "orang/m²"}}


def norm_locale(locale: str | None) -> str:
    return "en" if (locale or "").lower().startswith("en") else "id"


def metric_label(ev_type: str, locale: str) -> str:
    loc = norm_locale(locale)
    try:
        spec = METRICS[RuleMetric(ev_type)]
    except ValueError:
        return ev_type.replace("_", " ").strip().capitalize() or ev_type
    return spec.label_id if loc == "id" else spec.label_en


def _format_value(ev_type: str, value: Any, locale: str) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        spec = METRICS[RuleMetric(ev_type)]
    except ValueError:
        return str(value) if not isinstance(value, float) else f"{value:g}"
    if spec.value_type is ValueType.ENUM:
        return str(value).replace("_", " ")
    if spec.value_type is not ValueType.NUMBER:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if spec.unit == "%":
        return f"{num:.0f}%"
    if spec.unit == "s":
        return format_duration(num, locale)
    if spec.unit == "people/m2":
        return f"{num:.1f} {_UNITS[norm_locale(locale)]['people/m2']}"
    if spec.unit == "people":
        return f"{num:g} {_UNITS[norm_locale(locale)]['people']}"
    return f"{num:g}"


def event_duration(started_at: datetime, triggered_at: datetime, ended_at: datetime | None, duration_seconds: float | None) -> float:
    if duration_seconds is not None:
        return float(duration_seconds)
    end = ended_at or triggered_at
    return max(0.0, (end - started_at).total_seconds())


def event_title(
    *,
    ev_type: str,
    value: Any,
    peak_value: float | None,
    started_at: datetime,
    triggered_at: datetime,
    ended_at: datetime | None,
    duration_seconds: float | None,
    place: str | None,
    locale: str,
) -> str:
    """``"Using phone 3 min · Bar"`` / ``"Menggunakan ponsel 3 mnt · Bar"``."""
    loc = norm_locale(locale)
    label = metric_label(ev_type, loc)
    detail: str | None = None
    try:
        vtype = METRICS[RuleMetric(ev_type)].value_type
    except ValueError:
        vtype = None
    if vtype in (ValueType.NUMBER, ValueType.ENUM):
        shown = peak_value if (vtype is ValueType.NUMBER and peak_value is not None) else value
        detail = _format_value(ev_type, shown, loc)
    if detail is None or vtype is ValueType.ENUM:
        seconds = event_duration(started_at, triggered_at, ended_at, duration_seconds)
        if seconds >= 1:
            dur = format_duration(seconds, loc)
            detail = f"{detail} {dur}" if detail else dur
    title = f"{label} {detail}" if detail else label
    if place:
        title = f"{title}{PLACE_SEPARATOR}{place}"
    return title[:300]


def local_clock(dt: datetime, tz: str) -> str:
    return to_local(dt, tz).strftime("%H:%M")


def notification_body(*, store_name: str, when: datetime, tz: str, rule_text: str | None, severity: str, locale: str, resolved: bool = False) -> str:
    loc = norm_locale(locale)
    sev = SEVERITY_LABELS[loc].get(severity, severity)
    parts = [store_name, local_clock(when, tz), sev]
    body = " · ".join(parts)
    if resolved:
        body = ("Selesai: " if loc == "id" else "Resolved: ") + body
    if rule_text:
        body += f"\n{rule_text}"
    return body
