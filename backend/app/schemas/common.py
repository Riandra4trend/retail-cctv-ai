"""Shared API types: ISO dates with ``Z``, ``HH:MM`` local times, pages, signed URLs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, field_validator

from app.services.org_settings import parse_local_time

T = TypeVar("T")


def iso_z(dt: datetime) -> str:
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    if dt.microsecond:
        base += f".{dt.microsecond // 1000:03d}"
    return base + "Z"


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


ISODate = Annotated[datetime, AfterValidator(_to_utc), PlainSerializer(iso_z, return_type=str, when_used="json")]


def _local_time(value: Any) -> str:
    return parse_local_time(value).strftime("%H:%M")


LocalTime = Annotated[str, BeforeValidator(_local_time), Field(pattern=r"^\d{2}:\d{2}$", examples=["07:00"])]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class Page(ApiModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = None


class SignedUrl(ApiModel):
    url: str
    expires_at: ISODate


class OkOut(ApiModel):
    ok: bool


class CountOut(ApiModel):
    count: int


class TimeWindowModel(ApiModel):
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    start: LocalTime
    end: LocalTime

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if not v:
            raise ValueError("at least one day must be selected")
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("days must be between 0 (Monday) and 6 (Sunday)")
        return sorted(set(v))


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorBody(BaseModel):
    error: ErrorDetail
