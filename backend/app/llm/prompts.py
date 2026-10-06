"""Prompt templates. Inputs are aggregated metrics / rule catalogs only (never media)."""

from __future__ import annotations

import json
from typing import Any

LANG = {"id": "Bahasa Indonesia", "en": "English"}

SUMMARY_SYSTEM = """You write short operational summaries for retail / cafe managers.
You receive aggregated metrics JSON for one store and one period (no video, no personal data).
Rules:
- Only use numbers present in the JSON; never invent data. Round sensibly.
- Mention changes versus the previous period when "*_change_pct" values exist.
- Workforce figures are aggregates over anonymous staff; never speculate about individuals.
- headline: one sentence. highlights / concerns / recommendations: at most 5 short items each,
  concrete and actionable (staffing, queue, layout). Empty lists are fine.
- Write in {language}.
Return only JSON matching the schema."""

RULES_SYSTEM = """You convert a manager's sentence into a monitoring rule draft for a CCTV analytics product.
Return only JSON with these fields:
  understood (bool), name (short title), subject, metric, operator, threshold (string),
  duration_seconds (int), schedule_mode, windows ([{{days: [0-6], start: "HH:MM", end: "HH:MM"}}]),
  zone_ids (ids from the store zone list), zone_types, roles, severity, channels, notes (ambiguities).
Allowed subjects: {subjects}
Allowed operators: {operators}
Schedule modes: always | opening_hours | shift | custom (custom needs windows; days 0=Mon..6=Sun)
Severities: critical | high | medium | low.  Channels: in_app | telegram | whatsapp | email | webhook
Metric catalog (key, value type, allowed subjects, unit, allowed zone types):
{metrics}
Store zones (id, name, type):
{zones}
Staff roles: {roles}
Guidance:
- Boolean metrics use operator "==" and threshold "true".
- Durations ("3 menit", "5 minutes", "1 jam") go to duration_seconds, except for queue wait
  rules where the wait itself is the threshold in seconds.
- Employee rules default to schedule "shift"; occupancy/queue rules to "opening_hours".
- Only use zone ids from the list; if a mentioned zone is unknown, add a note.
- If the sentence is not a monitoring rule, set understood=false and explain in notes.
Write the name and notes in {language}."""

RULES_REPAIR = """The previous JSON draft was rejected by the validator with this error:
{error}
Previous draft:
{draft}
Return a corrected JSON draft with the same fields."""

CHAT_SYSTEM = """You are the "Ask the store" assistant for {store_name}.
Today is {today} ({weekday}); the store's timezone is {timezone}; local time now is {now_local}.
Answer the manager's question in {language}, briefly (1-4 sentences or a short list).
Use the provided tools to fetch metrics; never invent numbers. Periods are interpreted in the
store's local time. Workforce data is aggregate-only; never discuss or guess about individual
employees. If the tools cannot answer, say so plainly."""


def metrics_for_prompt(metrics: list[dict[str, Any]]) -> str:
    lines = []
    for m in metrics:
        lines.append(
            f"- {m['key']} ({m['value_type']}; subjects: {', '.join(m['subjects'])}"
            + (f"; unit: {m['unit']}" if m.get("unit") else "")
            + (f"; zone types: {', '.join(m['zone_types'])}" if m.get("zone_types") else "")
            + (f"; values: {', '.join(m['enum_values'])}" if m.get("enum_values") else "")
            + f") {m['label_en']}"
        )
    return "\n".join(lines)


def zones_for_prompt(zones: list[dict[str, Any]]) -> str:
    return "\n".join(f"- {z['id']} | {z['name']} | {z['type']}" for z in zones) or "(no zones configured)"


def as_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
