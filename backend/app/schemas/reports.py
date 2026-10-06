from __future__ import annotations

import datetime as dt
import uuid
from datetime import date
from typing import Any, Literal

from pydantic import Field

from .common import ApiModel, ISODate
from .zones import ZoneTypeT


class WorkforceTotals(ApiModel):
    coverage_pct: float | None = None
    employee_seconds: float
    state_seconds: dict[str, float]
    idle_pct: float | None = None
    working_pct: float | None = None
    phone_minutes: float
    outside_zone_minutes: float
    events: int


class WorkforceRow(WorkforceTotals):
    key: str
    label: str


class WorkforceReport(ApiModel):
    store_id: uuid.UUID
    from_: ISODate = Field(alias="from", serialization_alias="from")
    to: ISODate
    group_by: Literal["shift", "zone", "day"]
    aggregate_only: bool
    rows: list[WorkforceRow]
    totals: WorkforceTotals
    notes: list[str]


class TimelineSegment(ApiModel):
    state: str
    started_at: ISODate
    ended_at: ISODate
    in_assigned_zone: bool | None = None


class TimelineTrack(ApiModel):
    track_key: str
    camera_ids: list[uuid.UUID]
    assigned_zone_name: str | None = None
    first_seen: ISODate
    last_seen: ISODate
    segments: list[TimelineSegment]


class TimelinesOut(ApiModel):
    tracks: list[TimelineTrack]


class CustomerTotals(ApiModel):
    entries: int
    exits: int
    avg_daily_entries: float
    median_dwell_seconds: float | None = None


class HourTraffic(ApiModel):
    hour: int
    avg_entries: float
    total_entries: int


class CustomerDwell(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    zone_type: ZoneTypeT
    visits: int
    median_seconds: float | None = None
    p90_seconds: float | None = None
    avg_seconds: float | None = None


class CustomerPeakDay(ApiModel):
    date: date
    weekday: int
    entries: int


class FloorRef(ApiModel):
    floor_id: uuid.UUID
    name: str


class CustomerReport(ApiModel):
    store_id: uuid.UUID
    from_: ISODate = Field(alias="from", serialization_alias="from")
    to: ISODate
    totals: CustomerTotals
    traffic_by_hour: list[HourTraffic]
    dwell: list[CustomerDwell]
    peak_days: list[CustomerPeakDay]
    floors: list[FloorRef]


class ComparisonRow(ApiModel):
    store_id: uuid.UUID
    store_name: str
    region_name: str | None = None
    entries: int
    entries_change_pct: float | None = None
    avg_occupancy_pct: float | None = None
    median_dwell_seconds: float | None = None
    avg_queue_wait_seconds: float | None = None
    staff_coverage_pct: float | None = None
    phone_minutes_per_shift: float | None = None
    open_alerts: int
    alert_precision: float | None = None
    rank: int


class ComparisonOut(ApiModel):
    stores: list[ComparisonRow]


class SummaryOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    period: Literal["daily", "weekly"]
    period_start: date
    period_end: date
    locale: Literal["id", "en"]
    headline: str
    highlights: list[str]
    concerns: list[str]
    recommendations: list[str]
    source: Literal["gemini", "template"]
    model: str | None = None
    created_at: ISODate
    metrics: dict[str, Any]


class SummaryGenerateIn(ApiModel):
    store_id: uuid.UUID
    period: Literal["daily", "weekly"]
    date: dt.date | None = None
    locale: Literal["id", "en"] | None = None


class ChatMessage(ApiModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(ApiModel):
    store_id: uuid.UUID
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    locale: Literal["id", "en"] | None = None


class ChatToolCall(ApiModel):
    name: str
    arguments: dict[str, Any]
    result_summary: str


class ChatResponse(ApiModel):
    answer: str
    tool_calls: list[ChatToolCall]
    source: Literal["gemini", "fallback"]
    model: str | None = None
