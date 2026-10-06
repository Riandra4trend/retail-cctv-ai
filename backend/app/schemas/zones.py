from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import Field, field_validator

from cctv_contracts.rules import normalize_role

from .common import ApiModel, ISODate, LocalTime

Point = tuple[float, float]
ZoneTypeT = Literal["work", "counter", "queue", "seating", "entrance_line", "staff_only", "restricted", "break_room", "device"]
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color(v: str | None) -> str | None:
    if v is None:
        return None
    if not _COLOR.match(v):
        raise ValueError("color must look like #RRGGBB")
    return v.lower()


def _role(v: str | None) -> str | None:
    return normalize_role(v) if v else None


class _ZoneFields(ApiModel):
    @field_validator("color", check_fields=False)
    @classmethod
    def _c(cls, v: str | None) -> str | None:
        return _color(v)

    @field_validator("role", check_fields=False)
    @classmethod
    def _r(cls, v: str | None) -> str | None:
        return _role(v)


class ZoneTemplateItem(_ZoneFields):
    name: str = Field(min_length=1, max_length=200)
    type: ZoneTypeT
    points: list[Point] = Field(min_length=2, max_length=64)
    in_side: Literal["left", "right"] = "right"
    counting_group: str | None = Field(default=None, max_length=64)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    role: str | None = None
    is_table: bool = False
    seats: int | None = Field(default=None, ge=1, le=100)
    phone_exempt: bool = False
    color: str | None = None


class ZoneCreate(ZoneTemplateItem):
    camera_id: uuid.UUID


class ZoneUpdate(_ZoneFields):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    type: ZoneTypeT | None = None
    points: list[Point] | None = Field(default=None, min_length=2, max_length=64)
    in_side: Literal["left", "right"] | None = None
    counting_group: str | None = Field(default=None, max_length=64)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    role: str | None = None
    is_table: bool | None = None
    seats: int | None = Field(default=None, ge=1, le=100)
    phone_exempt: bool | None = None
    color: str | None = None


class ZoneOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    camera_id: uuid.UUID
    name: str
    type: ZoneTypeT
    version: int
    points: list[Point]
    in_side: Literal["left", "right"]
    counting_group: str | None = None
    capacity: int | None = None
    role: str | None = None
    is_table: bool
    seats: int | None = None
    phone_exempt: bool
    color: str
    floor_points: list[Point] | None = None
    area_m2: float | None = None
    active: bool
    created_at: ISODate
    updated_at: ISODate


class ZoneVersionOut(ApiModel):
    version: int
    points: list[Point]
    valid_from: ISODate
    valid_to: ISODate | None = None
    created_by: str | None = None


class ZoneTemplateCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    camera_id: uuid.UUID


class ZoneTemplateOut(ApiModel):
    id: uuid.UUID
    name: str
    source_camera_id: uuid.UUID | None = None
    zones: list[ZoneTemplateItem]
    created_at: ISODate


class ZoneTemplateApply(ApiModel):
    camera_id: uuid.UUID
    replace_existing: bool = False


class BreakModel(ApiModel):
    start: LocalTime
    end: LocalTime


class ShiftCreate(ApiModel):
    store_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    role: str
    zone_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6], min_length=1, max_length=7)
    start: LocalTime
    end: LocalTime
    breaks: list[BreakModel] = Field(default_factory=list, max_length=10)
    required_staff: int = Field(default=1, ge=0, le=100)
    active: bool = True

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        return normalize_role(v)

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("days must be between 0 (Monday) and 6 (Sunday)")
        return sorted(set(v))


class ShiftUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    role: str | None = None
    zone_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    days: list[int] | None = Field(default=None, min_length=1, max_length=7)
    start: LocalTime | None = None
    end: LocalTime | None = None
    breaks: list[BreakModel] | None = Field(default=None, max_length=10)
    required_staff: int | None = Field(default=None, ge=0, le=100)
    active: bool | None = None

    @field_validator("role")
    @classmethod
    def _role(cls, v: str | None) -> str | None:
        return normalize_role(v) if v is not None else v

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return v
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("days must be between 0 (Monday) and 6 (Sunday)")
        return sorted(set(v))


class ShiftOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    name: str
    role: str
    zone_ids: list[uuid.UUID]
    days: list[int]
    start: LocalTime
    end: LocalTime
    breaks: list[BreakModel]
    required_staff: int
    active: bool
