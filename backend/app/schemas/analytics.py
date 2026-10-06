from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import Field

from .common import ApiModel, ISODate
from .zones import ZoneTypeT

BucketT = Literal["15m", "1h", "1d"]


# ---------------------------------------------------------------- dashboard (CV-FR-91)
class DashOccupancy(ApiModel):
    current: int
    capacity: int | None = None
    pct: float | None = None
    peak_today: int
    peak_today_at: ISODate | None = None


class DashQueue(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    length: int
    wait_seconds: float | None = None


class DashAlerts(ApiModel):
    total: int
    by_severity: dict[str, int]


class DashZone(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    type: ZoneTypeT
    occupancy: int
    employees: int
    customers: int
    capacity: int | None = None
    pct: float | None = None


class DashCameras(ApiModel):
    total: int
    online: int
    degraded: int
    offline: int


class DashTraffic(ApiModel):
    ts: ISODate
    entries: int
    exits: int


class StoreDashboard(ApiModel):
    store_id: uuid.UUID
    as_of: ISODate
    edge_online: bool
    occupancy: DashOccupancy
    entries_today: int
    exits_today: int
    employees_present: int
    customers_present: int
    queues: list[DashQueue]
    open_alerts: DashAlerts
    staff_coverage_pct: float | None = None
    zones: list[DashZone]
    cameras: DashCameras
    traffic_last_hours: list[DashTraffic]


# ---------------------------------------------------------------- analytics (CV-FR-50..64, 73)
class TrafficPoint(ApiModel):
    ts: ISODate
    entries: int
    exits: int
    employee_entries: int
    employee_exits: int


class TrafficSeries(ApiModel):
    store_id: uuid.UUID
    points: list[TrafficPoint]


class TrafficTotal(ApiModel):
    store_id: uuid.UUID
    entries: int
    exits: int


class TrafficOut(ApiModel):
    bucket: BucketT
    series: list[TrafficSeries]
    totals: list[TrafficTotal]


class OccupancyPoint(ApiModel):
    ts: ISODate
    avg: float
    max: float


class OccupancyPeak(ApiModel):
    value: float
    ts: ISODate


class OccupancyOut(ApiModel):
    points: list[OccupancyPoint]
    peak: OccupancyPeak | None = None
    capacity: int | None = None


class DwellZone(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    zone_type: ZoneTypeT
    visits: int
    median_seconds: float | None = None
    p90_seconds: float | None = None
    avg_seconds: float | None = None


class DwellOut(ApiModel):
    zones: list[DwellZone]


class HeatCell(ApiModel):
    ix: int
    iy: int
    value: float
    avg_speed: float | None = None


class HeatmapOut(ApiModel):
    space: Literal["floor", "image"]
    floor_id: uuid.UUID | None = None
    camera_id: uuid.UUID | None = None
    cell_size: float
    grid_w: int
    grid_h: int
    cells: list[HeatCell]
    max_value: float
    total_person_seconds: float
    plan_url: str | None = None
    width_m: float | None = None
    height_m: float | None = None


class QueuePoint(ApiModel):
    ts: ISODate
    avg_length: float
    max_length: float
    avg_wait_seconds: float | None = None


class QueueZone(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    points: list[QueuePoint]


class QueuesOut(ApiModel):
    zones: list[QueueZone]


class PeakDay(ApiModel):
    date: date
    weekday: int
    entries: int


class WeekdayAvg(ApiModel):
    weekday: int
    avg_entries: float


class PeakHour(ApiModel):
    weekday: int
    hour: int
    avg_entries: float


class PeakDaysOut(ApiModel):
    days: list[PeakDay]
    weekday_avg: list[WeekdayAvg]
    peak_hours: list[PeakHour]


class TableRow(ApiModel):
    zone_id: uuid.UUID
    zone_name: str
    sessions: int
    avg_session_seconds: float | None = None
    occupancy_pct: float | None = None
    turnover_per_day: float | None = None


class TablesOut(ApiModel):
    tables: list[TableRow]


class PilotKpis(ApiModel):
    alert_precision: float | None = None
    alert_latency_p95_ms: float | None = None
    entry_count_error_pct: float | None = None
    queue_wait_change_pct: float | None = None
    events_total: int
    events_reviewed: int


class ManualCountIn(ApiModel):
    date: date
    entries: int = Field(ge=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=1000)


class ManualCountOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    date: date
    entries: int
    auto_entries: int | None = None
    error_pct: float | None = None
    note: str | None = None
    created_by: str | None = None
