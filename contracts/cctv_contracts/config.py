"""Configuration document the cloud pushes to an edge box (``GET /api/v1/edge/config``).

The edge caches the last valid document on disk so it can start and keep enforcing rules while
the internet is down. ``version`` is a content hash computed by the backend; the edge only
reloads when it changes.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import OccupancyMode, ZoneType
from .geometry import validate_homography_matrix, validate_line, validate_polygon
from .rules import RuleDefinition, normalize_role
from .schedule import DEFAULT_TIMEZONE, ShiftSchedule, TimeWindow, validate_timezone

PointList = list[tuple[float, float]]

ALLOWED_STREAM_SCHEMES = ("rtsp://", "rtsps://", "rtmp://", "http://", "https://", "file://", "sim://")


class FloorConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    name: str
    level: int = 0
    width_m: float = Field(gt=0, le=10_000)
    height_m: float = Field(gt=0, le=10_000)


class StoreConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    org_id: UUID
    name: str
    timezone: str = DEFAULT_TIMEZONE
    # Empty list = treated as always open.
    opening_hours: list[TimeWindow] = Field(default_factory=list, max_length=28)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    occupancy_mode: OccupancyMode = OccupancyMode.HYBRID
    # Local time at which daily counters and the line-balance occupancy reset to zero.
    day_reset_time: time = time(4, 0)
    floors: list[FloorConfig] = Field(default_factory=list)
    staff_roles: list[str] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return validate_timezone(v)

    @field_validator("staff_roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(normalize_role(r) for r in v))


class CameraConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    name: str
    # rtsp(s)://user:pass@host/path, file:///data/sample.mp4, http(s):// MJPEG, sim://<camera-key>
    stream_url: str = Field(min_length=6, max_length=2048)
    enabled: bool = True
    analysis_fps: float = Field(default=5.0, ge=0.5, le=15)
    floor_id: UUID | None = None
    # Normalized image -> floor metres (CV-FR-04). None when not calibrated.
    homography: list[list[float]] | None = None
    # Regions that are never analyzed or stored (CV-FR-03), normalized polygons.
    privacy_masks: list[PointList] = Field(default_factory=list, max_length=32)
    ptz: bool = False  # PTZ cameras use BoT-SORT-style camera-motion compensation
    # Cameras whose views overlap this one (hints for crossing de-duplication and re-ID).
    overlaps_with: list[UUID] = Field(default_factory=list)

    @field_validator("stream_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if not v.lower().startswith(ALLOWED_STREAM_SCHEMES):
            raise ValueError(
                "stream URL must start with one of " + ", ".join(ALLOWED_STREAM_SCHEMES)
            )
        return v

    @field_validator("homography")
    @classmethod
    def _homography(cls, v: list[list[float]] | None) -> list[list[float]] | None:
        if v is None:
            return None
        validate_homography_matrix(v)
        return [[float(x) for x in row] for row in v]

    @field_validator("privacy_masks")
    @classmethod
    def _masks(cls, v: list[PointList]) -> list[PointList]:
        return [validate_polygon(poly, min_area=1e-5) for poly in v]


class ZoneConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    version: int = Field(ge=1)
    camera_id: UUID
    name: str
    type: ZoneType
    # Polygon (>= 3 points) for area zones, exactly 2 points (A -> B) for entrance lines.
    points: PointList
    # Lines only: the side of A -> B (as seen on screen) that is inside the store.
    in_side: Literal["left", "right"] = "right"
    # Lines only: crossings of lines in the same group (overlapping cameras) are de-duplicated.
    counting_group: str | None = Field(default=None, max_length=64)
    capacity: int | None = Field(default=None, ge=1, le=100_000)
    floor_points: PointList | None = None  # projection on the floor plan (metres)
    area_m2: float | None = Field(default=None, gt=0)
    role: str | None = None  # work / counter zones: the staff role, e.g. "barista"
    is_table: bool = False  # seating zones: this polygon is one table (CV-FR-73)
    seats: int | None = Field(default=None, ge=1, le=100)
    phone_exempt: bool = False  # phone use here is never reported (break room, CV-FR-42)

    @field_validator("role")
    @classmethod
    def _role(cls, v: str | None) -> str | None:
        return normalize_role(v) if v else None

    @model_validator(mode="after")
    def _geometry(self) -> ZoneConfig:
        if self.type.is_line:
            self.points = validate_line(self.points)
        else:
            self.points = validate_polygon(self.points)
        if self.is_table and self.type is not ZoneType.SEATING:
            raise ValueError("only seating zones can be marked as a table")
        if self.type is ZoneType.BREAK_ROOM:
            self.phone_exempt = True
        return self


class ShiftConfig(ShiftSchedule):
    """A shift: "Bar - barista - 07:00-15:00" (CV-FR-12)."""

    model_config = ConfigDict(extra="ignore")

    id: UUID
    name: str
    role: str
    zone_ids: list[UUID] = Field(min_length=1)
    required_staff: int = Field(default=1, ge=0, le=100)

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        return normalize_role(v)


class EdgeSettings(BaseModel):
    """Tunable behaviour of the edge pipeline. Defaults follow the PRD."""

    model_config = ConfigDict(extra="ignore")

    # Perception
    detection_confidence: float = Field(default=0.35, ge=0.05, le=0.95)
    phone_confidence: float = Field(default=0.30, ge=0.05, le=0.95)
    min_person_height: float = Field(default=0.04, ge=0.0, le=1.0)  # normalized box height
    # Smoothing (CV-FR-30: a state must persist at least 3 s before it changes)
    activity_min_persist_seconds: float = Field(default=3.0, ge=0.0, le=60.0)
    phone_gap_tolerance_seconds: float = Field(default=5.0, ge=0.0, le=60.0)
    walking_speed_mps: float = Field(default=0.5, gt=0.0, le=5.0)
    # Employee vs customer (CV-FR-21)
    role_lock_confidence: float = Field(default=0.8, ge=0.5, le=0.99)
    zone_prior_weight: float = Field(default=1.5, ge=0.0, le=10.0)
    employee_assignment_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    employee_reassignment_seconds: float = Field(default=600.0, ge=30.0, le=14_400.0)
    # Counting (CV-FR-50)
    crossing_dedup_window_seconds: float = Field(default=2.0, ge=0.0, le=30.0)
    crossing_dedup_distance_m: float = Field(default=1.0, ge=0.0, le=10.0)
    # Analytics
    metrics_bucket_seconds: int = Field(default=60, ge=10, le=3600)
    heatmap_bucket_seconds: int = Field(default=900, ge=60, le=3600)
    heatmap_cell_m: float = Field(default=0.5, ge=0.1, le=5.0)
    heatmap_image_grid: tuple[int, int] = (64, 36)
    visit_merge_gap_seconds: float = Field(default=3.0, ge=0.0, le=60.0)
    min_visit_seconds: float = Field(default=2.0, ge=0.0, le=60.0)
    table_occupied_after_seconds: float = Field(default=30.0, ge=0.0, le=600.0)
    table_vacant_after_seconds: float = Field(default=60.0, ge=0.0, le=1800.0)
    bottleneck_density: float = Field(default=1.5, gt=0.0, le=20.0)
    bottleneck_speed_mps: float = Field(default=0.2, ge=0.0, le=5.0)
    bottleneck_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    # Media & privacy (CV-FR-83: blurred 20 s clip + snapshot)
    clip_pre_seconds: float = Field(default=10.0, ge=0.0, le=60.0)
    clip_post_seconds: float = Field(default=10.0, ge=0.0, le=60.0)
    live_max_fps: float = Field(default=5.0, ge=0.5, le=15.0)
    live_width: int = Field(default=960, ge=160, le=1920)
    live_face_blur: bool = True
    # Feature flags
    p1_activity_states: bool = False  # working / idle / eating, customer eating/drinking/carrying
    table_tracking: bool = True
    reid_enabled: bool = False  # cross-camera re-identification, same day only (CV-FR-22)
    reid_window_seconds: float = Field(default=120.0, ge=5.0, le=3600.0)
    reid_similarity: float = Field(default=0.75, ge=0.3, le=0.99)
    bottleneck_detection: bool = False
    outside_food_enabled: bool = False  # P2
    send_positions: bool = False  # live floor positions for PRD 2
    positions_hz: float = Field(default=1.0, ge=0.1, le=5.0)
    # Local buffering when the uplink is down (NFR: 24 h)
    buffer_max_hours: float = Field(default=24.0, ge=1.0, le=168.0)
    buffer_max_mb: int = Field(default=2048, ge=64, le=102_400)


class EdgeConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str = ""
    generated_at: datetime
    store: StoreConfig
    cameras: list[CameraConfig] = Field(default_factory=list)
    zones: list[ZoneConfig] = Field(default_factory=list)
    shifts: list[ShiftConfig] = Field(default_factory=list)
    rules: list[RuleDefinition] = Field(default_factory=list)
    settings: EdgeSettings = Field(default_factory=EdgeSettings)
    packaging_catalog_url: str | None = None

    @model_validator(mode="after")
    def _references(self) -> EdgeConfig:
        camera_ids = {c.id for c in self.cameras}
        if len(camera_ids) != len(self.cameras):
            raise ValueError("duplicate camera ids")
        floor_ids = {f.id for f in self.store.floors}
        for cam in self.cameras:
            if cam.floor_id is not None and cam.floor_id not in floor_ids:
                raise ValueError(f"camera {cam.id} references unknown floor {cam.floor_id}")
        zone_ids = {z.id for z in self.zones}
        if len(zone_ids) != len(self.zones):
            raise ValueError("duplicate zone ids")
        for zone in self.zones:
            if zone.camera_id not in camera_ids:
                raise ValueError(f"zone {zone.id} references unknown camera {zone.camera_id}")
        for shift in self.shifts:
            missing = [z for z in shift.zone_ids if z not in zone_ids]
            if missing:
                raise ValueError(f"shift {shift.id} references unknown zones {missing}")
        rule_ids = {r.id for r in self.rules}
        if len(rule_ids) != len(self.rules):
            raise ValueError("duplicate rule ids")
        return self

    def canonical_json(self) -> str:
        data = self.model_dump(mode="json", exclude={"version", "generated_at"})
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def compute_version(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:32]

    def with_version(self) -> EdgeConfig:
        return self.model_copy(update={"version": self.compute_version()})
