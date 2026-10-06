"""Messages the edge box sends to the cloud.

Only events, metrics, anonymous analytics and blurred media leave the store (NFR bandwidth /
privacy). No frames are ever part of these messages.

Transport
---------
* NATS JetStream: subject ``cctv.ingest.<store_id>.<kind>``, header ``Nats-Msg-Id`` = ``msg_id``
  so JetStream de-duplicates retries inside its duplicate window.
* HTTP fallback: ``POST /api/v1/edge/ingest`` with an :class:`IngestBatch`.

Delivery is at-least-once (the edge buffers up to 24 h while offline), so the backend handles
every message idempotently: events upsert by ``event_id`` (later ``action`` wins, ``closed`` is
terminal), every other message is de-duplicated by ``msg_id``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Any, Literal, Union
from uuid import UUID, uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from . import SCHEMA_VERSION
from .enums import (
    ActivityState,
    CameraHealthFlag,
    CameraStatus,
    Direction,
    MediaStatus,
    PersonRole,
    Severity,
)
from .rules import RuleSubject
from .schedule import ensure_utc

UTCDatetime = Annotated[datetime, AfterValidator(ensure_utc)]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MessageKind(StrEnum):
    EVENT = "event"
    METRICS = "metrics"
    VISITS = "visits"
    SEGMENTS = "segments"
    CROSSINGS = "crossings"
    HEATMAP = "heatmap"
    HEALTH = "health"
    TABLES = "tables"
    POSITIONS = "positions"
    LIVE_STATE = "live_state"


# Ephemeral kinds are never written to the edge outbox and never persisted by the backend.
EPHEMERAL_KINDS: frozenset[MessageKind] = frozenset({MessageKind.POSITIONS, MessageKind.LIVE_STATE})


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    msg_id: UUID = Field(default_factory=uuid4)
    schema_version: int = SCHEMA_VERSION
    store_id: UUID
    device_id: str = Field(min_length=1, max_length=128)
    sent_at: UTCDatetime = Field(default_factory=utcnow)


def _check_bbox(v: list[float] | None) -> list[float] | None:
    if v is None:
        return None
    if len(v) != 4:
        raise ValueError("bbox must be [x1, y1, x2, y2]")
    x1, y1, x2, y2 = (min(1.0, max(0.0, float(c))) for c in v)
    if x2 < x1 or y2 < y1:
        raise ValueError("bbox must satisfy x1 <= x2 and y1 <= y2")
    return [x1, y1, x2, y2]


# --------------------------------------------------------------------------------------------
# Events (CV-FR-83)
# --------------------------------------------------------------------------------------------


class EventAction(StrEnum):
    OPENED = "opened"  # rule fired
    UPDATED = "updated"  # media became available, value/peak changed
    CLOSED = "closed"  # condition ended


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: UUID
    action: EventAction
    rule_id: UUID | None = None
    rule_version: int | None = None
    rule_name: str | None = Field(default=None, max_length=200)
    type: str = Field(min_length=1, max_length=64)  # equals the rule metric key
    severity: Severity
    subject: RuleSubject
    camera_id: UUID | None = None
    zone_id: UUID | None = None
    zone_version: int | None = None
    track_id: str | None = Field(default=None, max_length=128)  # anonymous, camera scoped
    person_id: str | None = Field(default=None, max_length=128)  # anonymous, day scoped (re-ID)
    subject_role: PersonRole | None = None
    started_at: UTCDatetime  # when the condition started to hold
    triggered_at: UTCDatetime  # when the rule fired (started_at + duration)
    ended_at: UTCDatetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    value: bool | float | str | None = None  # metric value when the rule fired
    threshold: bool | float | str | list[str] | None = None
    peak_value: float | None = None  # max (or min for "<" rules) during the episode
    bbox: list[float] | None = None  # subject box at trigger time, normalized
    clip_status: MediaStatus = MediaStatus.NONE
    snapshot_status: MediaStatus = MediaStatus.NONE
    attributes: dict[str, Any] = Field(default_factory=dict)

    _bbox = field_validator("bbox")(_check_bbox)

    @model_validator(mode="after")
    def _times(self) -> EventPayload:
        if self.triggered_at < self.started_at:
            raise ValueError("triggered_at must not be before started_at")
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        if self.action is EventAction.CLOSED and self.ended_at is None:
            raise ValueError("a closed event needs ended_at")
        return self


class EventMessage(_Envelope):
    kind: Literal["event"] = "event"
    event: EventPayload


# --------------------------------------------------------------------------------------------
# Metric rollups (MetricRollup entity: per minute per zone)
# --------------------------------------------------------------------------------------------


class MetricName(StrEnum):
    OCCUPANCY = "occupancy"  # people in zone
    EMPLOYEES = "employees"  # employees in zone / store
    CUSTOMERS = "customers"  # customers in zone / store
    OCCUPANCY_PCT = "occupancy_pct"
    DENSITY = "density"  # people per m2
    QUEUE_LENGTH = "queue_length"
    QUEUE_WAIT_SECONDS = "queue_wait_seconds"
    QUEUE_THROUGHPUT = "queue_throughput"  # customers leaving the queue per minute
    STAFF_COVERAGE_PCT = "staff_coverage_pct"  # min(staff, required) / required * 100
    STORE_OCCUPANCY = "store_occupancy"
    ENTRIES = "entries"  # customers in (de-duplicated)
    EXITS = "exits"
    EMPLOYEE_ENTRIES = "employee_entries"
    EMPLOYEE_EXITS = "employee_exits"
    TABLES_OCCUPIED = "tables_occupied"


class MetricPoint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ts: UTCDatetime  # bucket start
    metric: MetricName
    camera_id: UUID | None = None  # None for store-level metrics
    zone_id: UUID | None = None  # zone or line id; None for store-level metrics
    zone_version: int | None = None
    avg: float = 0.0
    min: float = 0.0
    max: float = 0.0
    last: float = 0.0
    sum: float = 0.0  # counters (entries/exits): total in bucket
    samples: int = Field(default=0, ge=0)


class MetricsMessage(_Envelope):
    kind: Literal["metrics"] = "metrics"
    bucket_seconds: int = Field(default=60, ge=1, le=86_400)
    points: list[MetricPoint] = Field(default_factory=list, max_length=20_000)


# --------------------------------------------------------------------------------------------
# Zone visits (dwell, CV-FR-61)
# --------------------------------------------------------------------------------------------


class ZoneVisit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone_id: UUID
    zone_version: int
    camera_id: UUID
    track_id: str
    person_id: str | None = None
    role: PersonRole
    entered_at: UTCDatetime
    exited_at: UTCDatetime
    duration_seconds: float = Field(ge=0)


class VisitsMessage(_Envelope):
    kind: Literal["visits"] = "visits"
    visits: list[ZoneVisit] = Field(default_factory=list, max_length=20_000)


# --------------------------------------------------------------------------------------------
# Activity segments (ActivitySegment entity, CV-FR-33)
# --------------------------------------------------------------------------------------------


class ActivitySegment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    track_id: str
    person_id: str | None = None
    camera_id: UUID
    role: PersonRole
    state: ActivityState
    started_at: UTCDatetime
    ended_at: UTCDatetime
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    zone_id: UUID | None = None  # zone the person was in for most of the segment
    assigned_zone_id: UUID | None = None  # employees: inferred work zone
    in_assigned_zone: bool | None = None
    shift_id: UUID | None = None


class SegmentsMessage(_Envelope):
    kind: Literal["segments"] = "segments"
    segments: list[ActivitySegment] = Field(default_factory=list, max_length=20_000)


# --------------------------------------------------------------------------------------------
# Line crossings (CV-FR-13, CV-FR-50)
# --------------------------------------------------------------------------------------------


class LineCrossing(BaseModel):
    model_config = ConfigDict(extra="ignore")

    line_id: UUID
    zone_version: int
    camera_id: UUID
    counting_group: str | None = None
    direction: Direction
    ts: UTCDatetime
    track_id: str
    person_id: str | None = None
    role: PersonRole
    # Set when this crossing was suppressed as a duplicate of another camera's crossing.
    duplicate_of: str | None = None


class CrossingsMessage(_Envelope):
    kind: Literal["crossings"] = "crossings"
    crossings: list[LineCrossing] = Field(default_factory=list, max_length=20_000)


# --------------------------------------------------------------------------------------------
# Heatmaps (CV-FR-60) – person-seconds per grid cell per bucket
# --------------------------------------------------------------------------------------------


class HeatmapCell(BaseModel):
    ix: int = Field(ge=0)
    iy: int = Field(ge=0)
    value: float = Field(ge=0)  # person-seconds spent in the cell
    speed_sum: float = Field(default=0.0, ge=0)  # sum of speeds (m/s) for average speed


class HeatmapGrid(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket_start: UTCDatetime
    bucket_seconds: int = Field(default=900, ge=1)
    space: Literal["floor", "image"]
    floor_id: UUID | None = None  # space == "floor"
    camera_id: UUID | None = None  # space == "image"
    cell_size: float = Field(gt=0)  # metres (floor) or fraction of the frame (image)
    grid_w: int = Field(ge=1, le=4096)
    grid_h: int = Field(ge=1, le=4096)
    role: PersonRole
    cells: list[HeatmapCell] = Field(default_factory=list)

    @model_validator(mode="after")
    def _space(self) -> HeatmapGrid:
        if self.space == "floor" and self.floor_id is None:
            raise ValueError("a floor heatmap needs floor_id")
        if self.space == "image" and self.camera_id is None:
            raise ValueError("an image heatmap needs camera_id")
        for c in self.cells:
            if c.ix >= self.grid_w or c.iy >= self.grid_h:
                raise ValueError("heatmap cell outside the grid")
        return self


class HeatmapMessage(_Envelope):
    kind: Literal["heatmap"] = "heatmap"
    grids: list[HeatmapGrid] = Field(default_factory=list, max_length=500)


# --------------------------------------------------------------------------------------------
# Health (CV-FR-01 status, CV-FR-05 camera health, availability NFR)
# --------------------------------------------------------------------------------------------


class CameraHealth(BaseModel):
    model_config = ConfigDict(extra="ignore")

    camera_id: UUID
    status: CameraStatus
    input_fps: float | None = None  # measured stream fps
    analysis_fps: float | None = None  # achieved analysis fps
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    last_frame_at: UTCDatetime | None = None
    flags: list[CameraHealthFlag] = Field(default_factory=list)
    brightness: float | None = None  # mean luma 0..255
    sharpness: float | None = None  # variance of Laplacian
    drift_score: float | None = None  # 0 (same scene) .. 1 (different scene)
    reconnects: int = 0
    error: str | None = Field(default=None, max_length=500)


class DeviceHealth(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str
    config_version: str | None = None
    uptime_seconds: float = 0.0
    cpu_pct: float | None = None
    mem_pct: float | None = None
    disk_free_gb: float | None = None
    gpu_util_pct: float | None = None
    gpu_mem_pct: float | None = None
    gpu_temp_c: float | None = None
    pipeline_fps: float | None = None
    inference_ms_p50: float | None = None
    inference_ms_p95: float | None = None
    outbox_depth: int = 0
    outbox_oldest_age_seconds: float = 0.0
    outbox_dropped: int = 0
    config_error: str | None = Field(default=None, max_length=1000)


class HealthMessage(_Envelope):
    kind: Literal["health"] = "health"
    device: DeviceHealth
    cameras: list[CameraHealth] = Field(default_factory=list)


# --------------------------------------------------------------------------------------------
# Tables (CV-FR-73) and live floor positions for PRD 2
# --------------------------------------------------------------------------------------------


class TableSession(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone_id: UUID
    zone_version: int
    camera_id: UUID
    occupied_at: UTCDatetime
    vacated_at: UTCDatetime
    duration_seconds: float = Field(ge=0)
    max_people: int = Field(default=1, ge=0)


class TablesMessage(_Envelope):
    kind: Literal["tables"] = "tables"
    sessions: list[TableSession] = Field(default_factory=list, max_length=20_000)


class TwinPosition(BaseModel):
    person_key: str  # anonymous; person_id when re-ID is on, otherwise camera:track
    role: PersonRole
    floor_id: UUID
    x: float
    y: float
    state: ActivityState = ActivityState.UNKNOWN


class PositionsMessage(_Envelope):
    kind: Literal["positions"] = "positions"
    ts: UTCDatetime
    positions: list[TwinPosition] = Field(default_factory=list, max_length=5000)


# --------------------------------------------------------------------------------------------
# Live store state for the dashboard (CV-FR-91). Published every 5 s on core NATS
# (``cctv.state.<store_id>``) or inside HTTP ingest batches; never buffered while offline and
# kept only in memory by the backend (the persisted history is the per-minute rollups).
# --------------------------------------------------------------------------------------------


class LiveZoneState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone_id: UUID
    occupancy: int = Field(default=0, ge=0)
    employees: int = Field(default=0, ge=0)
    customers: int = Field(default=0, ge=0)
    occupancy_pct: float | None = None
    density: float | None = None
    queue_length: int | None = None
    queue_wait_seconds: float | None = None
    staff_count: int | None = None
    required_staff: int | None = None
    staff_coverage_pct: float | None = None


class LiveStateMessage(_Envelope):
    kind: Literal["live_state"] = "live_state"
    ts: UTCDatetime
    occupancy: int = Field(default=0, ge=0)
    occupancy_pct: float | None = None
    peak_today: int = Field(default=0, ge=0)
    peak_today_at: UTCDatetime | None = None
    entries_today: int = Field(default=0, ge=0)
    exits_today: int = Field(default=0, ge=0)
    employees_present: int = Field(default=0, ge=0)
    customers_present: int = Field(default=0, ge=0)
    staff_coverage_pct: float | None = None
    tables_occupied: int | None = None
    zones: list[LiveZoneState] = Field(default_factory=list)
    cameras_online: int = Field(default=0, ge=0)
    cameras_total: int = Field(default=0, ge=0)


EdgeMessage = Annotated[
    Union[
        EventMessage,
        MetricsMessage,
        VisitsMessage,
        SegmentsMessage,
        CrossingsMessage,
        HeatmapMessage,
        HealthMessage,
        TablesMessage,
        PositionsMessage,
        LiveStateMessage,
    ],
    Field(discriminator="kind"),
]

EDGE_MESSAGE_ADAPTER: TypeAdapter[EdgeMessage] = TypeAdapter(EdgeMessage)


def parse_message(data: bytes | str | dict[str, Any]) -> EdgeMessage:
    """Parse and validate one edge message (raises ``pydantic.ValidationError``)."""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    if isinstance(data, str):
        data = json.loads(data)
    return EDGE_MESSAGE_ADAPTER.validate_python(data)


def dump_message(msg: BaseModel) -> bytes:
    return msg.model_dump_json().encode("utf-8")


class IngestBatch(BaseModel):
    """HTTP fallback transport: up to 500 messages per request."""

    messages: list[EdgeMessage] = Field(max_length=500)


class IngestRejection(BaseModel):
    index: int
    msg_id: UUID | None = None
    error: str


class IngestResult(BaseModel):
    accepted: int = 0
    duplicates: int = 0
    rejected: list[IngestRejection] = Field(default_factory=list)


# --------------------------------------------------------------------------------------------
# Live view metadata (core NATS, never persisted). Body = JPEG bytes, header = this JSON.
# --------------------------------------------------------------------------------------------


class LiveTrack(BaseModel):
    track_id: str
    bbox: list[float]  # normalized xyxy
    role: PersonRole = PersonRole.UNKNOWN
    role_confidence: float = 0.0
    state: ActivityState = ActivityState.UNKNOWN
    phone: bool = False
    zone_ids: list[UUID] = Field(default_factory=list)
    outside_assigned_zone: bool | None = None

    _bbox = field_validator("bbox")(_check_bbox)


class LiveFrameMeta(BaseModel):
    camera_id: UUID
    ts: UTCDatetime
    width: int
    height: int
    seq: int = 0
    tracks: list[LiveTrack] = Field(default_factory=list)
    zone_counts: dict[str, int] = Field(default_factory=dict)  # zone id -> people
