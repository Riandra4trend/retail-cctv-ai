"""Organization settings (OrgSettings + edge setting overrides + feature flags)."""

from __future__ import annotations

import logging
from datetime import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cctv_contracts.config import EdgeSettings
from cctv_contracts.rules import normalize_role
from cctv_contracts.schedule import DEFAULT_TIMEZONE, validate_timezone

from app.config import get_settings

log = logging.getLogger(__name__)

FEATURE_FLAGS_DEFAULT: dict[str, bool] = {
    "outside_food": False,  # P2 (CV-FR-72)
    "p1_activity_states": False,  # CV-FR-30 working/idle/eating, CV-FR-71
    "reid": False,  # CV-FR-22
    "bottleneck": False,  # CV-FR-63
    "nl_rules": True,  # CV-FR-86
    "summaries": True,  # CV-FR-95
    "chat": True,  # CV-FR-96
    "comparison": True,  # CV-FR-94
}


class OrgSettingsModel(BaseModel):
    """The ``OrgSettings`` shape of docs/api.md."""

    model_config = ConfigDict(extra="ignore")

    hr_individual_reports: bool = False
    default_timezone: str = DEFAULT_TIMEZONE
    staff_roles: list[str] = Field(default_factory=lambda: ["barista", "cashier"])
    gemini_enabled: bool = True
    gemini_paid_tier: bool = False
    summary_local_time: str = "06:00"
    weekly_summary_day: int = Field(default=0, ge=0, le=6)

    @field_validator("default_timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return validate_timezone(v)

    @field_validator("staff_roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(normalize_role(r) for r in v))

    @field_validator("summary_local_time")
    @classmethod
    def _time(cls, v: str) -> str:
        return parse_local_time(v).strftime("%H:%M")


def parse_local_time(value: str | time) -> time:
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"invalid time {value!r}; use HH:MM")
    try:
        h, m = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"invalid time {value!r}; use HH:MM") from exc
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"invalid time {value!r}; use HH:MM")
    return time(h, m)


def default_org_settings() -> dict[str, Any]:
    data = OrgSettingsModel().model_dump()
    data["edge_settings"] = {}
    data["feature_flags"] = {}
    return data


def org_settings(raw: dict[str, Any] | None) -> OrgSettingsModel:
    try:
        return OrgSettingsModel.model_validate(raw or {})
    except Exception:  # stored settings are validated on write; be defensive on read
        log.warning("invalid stored org settings; using defaults", exc_info=True)
        return OrgSettingsModel()


def feature_flags(raw_org_settings: dict[str, Any] | None) -> dict[str, bool]:
    flags = dict(FEATURE_FLAGS_DEFAULT)
    flags["outside_food"] = bool(get_settings().feature_outside_food)
    stored = (raw_org_settings or {}).get("feature_flags") or {}
    for key, value in stored.items():
        if key in flags:
            flags[key] = bool(value)
    return flags


class UnknownEdgeSettings(ValueError):
    def __init__(self, keys: list[str]) -> None:
        super().__init__(f"unknown edge settings: {', '.join(keys)}")
        self.keys = keys


def validate_edge_overrides(overrides: dict[str, Any]) -> dict[str, Any]:
    """Keep only known EdgeSettings keys and validate the values.

    Raises :class:`UnknownEdgeSettings` for unknown keys and ``pydantic.ValidationError`` for bad values.
    """
    known = set(EdgeSettings.model_fields)
    unknown = sorted(set(overrides) - known)
    if unknown:
        raise UnknownEdgeSettings(unknown)
    EdgeSettings.model_validate(overrides)  # raises on bad values
    return dict(overrides)


def merged_edge_settings(org_raw: dict[str, Any] | None, store_overrides: dict[str, Any] | None) -> EdgeSettings:
    """EdgeSettings = defaults <- org overrides <- store overrides, plus feature flags."""
    merged: dict[str, Any] = {}
    flags = feature_flags(org_raw)
    merged["outside_food_enabled"] = flags["outside_food"]
    merged["p1_activity_states"] = flags["p1_activity_states"]
    merged["reid_enabled"] = flags["reid"]
    merged["bottleneck_detection"] = flags["bottleneck"]
    for layer in ((org_raw or {}).get("edge_settings") or {}, store_overrides or {}):
        for key, value in layer.items():
            if key in EdgeSettings.model_fields:
                merged[key] = value
    try:
        return EdgeSettings.model_validate(merged)
    except Exception:
        log.warning("invalid edge setting overrides; falling back to defaults", exc_info=True)
        return EdgeSettings()
