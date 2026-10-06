from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import Field, field_validator

from cctv_contracts.messages import DeviceHealth
from cctv_contracts.rules import normalize_role
from cctv_contracts.schedule import validate_timezone

from .common import ApiModel, ISODate, LocalTime, TimeWindowModel


class OrgSettingsPatch(ApiModel):
    hr_individual_reports: bool | None = None
    default_timezone: str | None = None
    staff_roles: list[str] | None = None
    gemini_enabled: bool | None = None
    gemini_paid_tier: bool | None = None
    summary_local_time: LocalTime | None = None
    weekly_summary_day: int | None = Field(default=None, ge=0, le=6)
    # Additions (see API_CHANGES.md): edge pipeline overrides and feature flags.
    edge_settings: dict[str, Any] | None = None
    feature_flags: dict[str, bool] | None = None


class OrgPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    default_locale: Literal["id", "en"] | None = None
    settings: OrgSettingsPatch | None = None


class RegionIn(ApiModel):
    name: str = Field(min_length=1, max_length=200)


class RegionOut(ApiModel):
    id: uuid.UUID
    name: str
    store_count: int


def _roles(v: list[str] | None) -> list[str] | None:
    if v is None:
        return None
    return list(dict.fromkeys(normalize_role(r) for r in v))


class StoreCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_\-.]*$")
    region_id: uuid.UUID | None = None
    address: str | None = Field(default=None, max_length=1000)
    timezone: str | None = None
    opening_hours: list[TimeWindowModel] | None = Field(default=None, max_length=28)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    occupancy_mode: Literal["line_balance", "visible", "hybrid"] | None = None
    day_reset_time: LocalTime | None = None
    staff_roles: list[str] | None = None
    edge_settings: dict[str, Any] | None = None  # addition (API_CHANGES.md)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        return validate_timezone(v) if v else v

    @field_validator("staff_roles")
    @classmethod
    def _staff_roles(cls, v: list[str] | None) -> list[str] | None:
        return _roles(v)


class StoreUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_\-.]*$")
    region_id: uuid.UUID | None = None
    address: str | None = Field(default=None, max_length=1000)
    timezone: str | None = None
    opening_hours: list[TimeWindowModel] | None = Field(default=None, max_length=28)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    occupancy_mode: Literal["line_balance", "visible", "hybrid"] | None = None
    day_reset_time: LocalTime | None = None
    staff_roles: list[str] | None = None
    edge_settings: dict[str, Any] | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        return validate_timezone(v) if v else v

    @field_validator("staff_roles")
    @classmethod
    def _staff_roles(cls, v: list[str] | None) -> list[str] | None:
        return _roles(v)


class StoreOut(ApiModel):
    id: uuid.UUID
    org_id: uuid.UUID
    region_id: uuid.UUID | None = None
    name: str
    code: str
    address: str | None = None
    timezone: str
    opening_hours: list[TimeWindowModel]
    capacity: int | None = None
    occupancy_mode: Literal["line_balance", "visible", "hybrid"]
    day_reset_time: LocalTime
    staff_roles: list[str]
    edge_status: Literal["online", "offline", "never"]
    camera_count: int
    created_at: ISODate


class FloorCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    level: int = Field(default=0, ge=-20, le=200)
    width_m: float = Field(gt=0, le=10_000)
    height_m: float = Field(gt=0, le=10_000)


class FloorUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    level: int | None = Field(default=None, ge=-20, le=200)
    width_m: float | None = Field(default=None, gt=0, le=10_000)
    height_m: float | None = Field(default=None, gt=0, le=10_000)


class FloorOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    name: str
    level: int
    width_m: float
    height_m: float
    plan_url: str | None = None
    plan_width_px: int | None = None
    plan_height_px: int | None = None


class EdgeDeviceCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)


class EdgeDeviceOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    name: str
    device_id: str
    status: Literal["online", "offline", "never"]
    last_seen_at: ISODate | None = None
    version: str | None = None
    config_version: str | None = None
    health: DeviceHealth | None = None
    created_at: ISODate


class EdgeDeviceWithToken(EdgeDeviceOut):
    token: str
