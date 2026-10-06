from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import Field

from cctv_contracts.rules import RuleSpec

from .common import ApiModel, ISODate


class RuleCreate(RuleSpec):
    store_id: uuid.UUID | None = None


class RulePatch(ApiModel):
    """``Partial<RuleSpec>``; the merged rule is re-validated as a whole."""

    name: str | None = None
    description: str | None = None
    enabled: bool | None = None
    subject: str | None = None
    metric: str | None = None
    operator: str | None = None
    threshold: bool | float | str | list[str] | None = None
    duration_seconds: int | None = None
    grace_seconds: int | None = None
    cooldown_seconds: int | None = None
    schedule: dict[str, Any] | None = None
    scope: dict[str, Any] | None = None
    severity: str | None = None
    actions: list[dict[str, Any]] | None = None
    template: str | None = None


class RuleStats(ApiModel):
    events_7d: int
    precision_30d: float | None = None


class RuleOut(RuleSpec):
    id: uuid.UUID
    org_id: uuid.UUID
    store_id: uuid.UUID | None = None
    version: int
    created_at: ISODate
    updated_at: ISODate
    created_by: str | None = None
    description_text: str
    stats: RuleStats


class OperatorOption(ApiModel):
    value: str
    label_en: str
    label_id: str


class RuleCatalog(ApiModel):
    subjects: list[str]
    operators: list[OperatorOption]
    metrics: list[dict[str, Any]]
    templates: list[dict[str, Any]]
    channels: list[str]
    schedule_modes: list[Literal["always", "opening_hours", "shift", "custom"]]
    zone_types: list[str]
    feature_flags: dict[str, bool]


class RuleValidateIn(ApiModel):
    rule: dict[str, Any]


class RuleValidateOut(ApiModel):
    valid: bool
    errors: list[str]
    description: str | None = None


class RuleFromTextIn(ApiModel):
    text: str = Field(min_length=3, max_length=1000)
    store_id: uuid.UUID
    locale: Literal["id", "en"] | None = None


class RuleFromTextOut(ApiModel):
    rule: RuleSpec | None = None
    description: str | None = None
    source: Literal["gemini", "fallback"]
    warnings: list[str]
