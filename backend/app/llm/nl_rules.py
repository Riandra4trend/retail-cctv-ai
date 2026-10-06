"""Natural-language rule creation (CV-FR-86): Gemini draft -> RuleSpec, with one repair round and
the deterministic parser as fallback. The draft is never saved; the user confirms it."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from cctv_contracts.rules import METRICS, Operator, RuleSpec, RuleSubject, describe_rule

from app.errors import pydantic_error_messages

from . import prompts
from .fallback_parser import ZoneRef, parse_rule_text
from .gateway import LLMGateway, LLMOutputInvalid, LLMUnavailable

log = logging.getLogger(__name__)


class WindowDraft(BaseModel):
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    start: str
    end: str


class LLMRuleDraft(BaseModel):
    """Simplified schema for the model (threshold as a string, flat scope/actions)."""

    understood: bool = True
    name: str = ""
    subject: str = ""
    metric: str = ""
    operator: str = "=="
    threshold: str = "true"
    duration_seconds: int = 0
    schedule_mode: str = "always"
    windows: list[WindowDraft] = Field(default_factory=list)
    zone_ids: list[str] = Field(default_factory=list)
    zone_types: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    severity: str = "medium"
    channels: list[str] = Field(default_factory=lambda: ["in_app"])
    notes: list[str] = Field(default_factory=list)


def _threshold(raw: str, operator: str) -> Any:
    text = (raw or "").strip()
    low = text.lower()
    if low in ("true", "false", "yes", "no", "ya", "tidak"):
        return low in ("true", "yes", "ya")
    if operator == "in":
        return [p.strip() for p in text.split(",") if p.strip()]
    try:
        return float(text.rstrip("%").replace(",", "."))
    except ValueError:
        return text


def draft_to_spec_data(draft: LLMRuleDraft, valid_zone_ids: set[str]) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    zone_ids = []
    for z in draft.zone_ids:
        if z in valid_zone_ids:
            zone_ids.append(z)
        else:
            warnings.append(f"unknown zone id {z} ignored")
    schedule: dict[str, Any] = {"mode": draft.schedule_mode or "always"}
    if draft.windows:
        schedule["windows"] = [w.model_dump() for w in draft.windows]
    channels = list(dict.fromkeys(["in_app", *[c for c in draft.channels if c]]))
    data = {
        "name": (draft.name or "Rule").strip()[:120],
        "subject": draft.subject,
        "metric": draft.metric,
        "operator": draft.operator,
        "threshold": _threshold(draft.threshold, draft.operator),
        "duration_seconds": max(0, min(int(draft.duration_seconds or 0), 86_400)),
        "schedule": schedule,
        "scope": {"zone_ids": zone_ids, "zone_types": draft.zone_types, "roles": draft.roles},
        "severity": draft.severity or "medium",
        "actions": [{"channel": c} for c in channels],
    }
    return data, warnings


async def rule_from_text(
    gateway: LLMGateway,
    *,
    text: str,
    zones: list[ZoneRef],
    staff_roles: list[str],
    locale: str,
    gemini_enabled: bool,
) -> dict[str, Any]:
    loc = "en" if locale.startswith("en") else "id"
    valid_zone_ids = {str(z.id) for z in zones}
    if gateway.enabled(gemini_enabled):
        system = prompts.RULES_SYSTEM.format(
            subjects=", ".join(s.value for s in RuleSubject),
            operators=", ".join(o.value for o in Operator),
            metrics=prompts.metrics_for_prompt([m.to_dict() for m in METRICS.values()]),
            zones=prompts.zones_for_prompt([{"id": str(z.id), "name": z.name, "type": z.type} for z in zones]),
            roles=", ".join(staff_roles) or "(none)",
            language=prompts.LANG[loc],
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": text}]
        draft: LLMRuleDraft | None = None
        raw: str | None = None
        for attempt in range(2):
            try:
                result = await gateway.complete("rules", messages, schema=LLMRuleDraft, temperature=0.0, gemini_enabled=gemini_enabled)
                draft = result.parsed  # type: ignore[assignment]
                raw = result.content
            except LLMUnavailable as exc:
                log.info("NL rules: Gemini unavailable (%s); using the fallback parser", exc)
                break
            except LLMOutputInvalid as exc:
                raw = exc.raw
                draft = None
                error = str(exc)
            else:
                assert draft is not None
                if not draft.understood:
                    return {"rule": None, "description": None, "source": "gemini", "warnings": draft.notes or ["not understood"]}
                data, warnings = draft_to_spec_data(draft, valid_zone_ids)
                try:
                    spec = RuleSpec.model_validate(data)
                    return {
                        "rule": spec,
                        "description": describe_rule(spec, loc),
                        "source": "gemini",
                        "warnings": [*draft.notes, *warnings],
                    }
                except ValidationError as exc:
                    error = "; ".join(pydantic_error_messages(exc))
            if attempt == 0:
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw or ""},
                    {"role": "user", "content": prompts.RULES_REPAIR.format(error=error, draft=raw or "")},
                ]
        else:
            log.info("NL rules: Gemini draft still invalid after repair; using the fallback parser")
    parsed = parse_rule_text(text, zones, staff_roles, loc)
    return {
        "rule": parsed.rule,
        "description": describe_rule(parsed.rule, loc) if parsed.rule else None,
        "source": "fallback",
        "warnings": parsed.warnings,
    }


def zone_refs(zones: list[Any]) -> list[ZoneRef]:
    return [ZoneRef(id=z.id if isinstance(z.id, uuid.UUID) else uuid.UUID(str(z.id)), name=z.name, type=z.type) for z in zones]
