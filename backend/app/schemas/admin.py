from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from pydantic import Field, field_validator

from .auth import RoleAssignmentOut, UserOut
from .common import ApiModel, ISODate
from .org import EdgeDeviceOut

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RoleT = Literal["owner", "area_manager", "store_manager", "hr_viewer", "analyst", "admin"]
ScopeT = Literal["org", "region", "store"]


class UserWithAssignments(UserOut):
    assignments: list[RoleAssignmentOut]


class AssignmentIn(ApiModel):
    role: RoleT
    scope_type: ScopeT
    scope_id: uuid.UUID


class UserCreate(ApiModel):
    email: str = Field(min_length=3, max_length=320)
    name: str = Field(min_length=1, max_length=200)
    locale: Literal["id", "en"] = "id"
    assignments: list[AssignmentIn] = Field(default_factory=list, max_length=100)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        # Intranet / on-prem domains (e.g. ``.local``) are valid here, so no deliverability rules.
        email = v.strip().lower()
        if not _EMAIL.match(email):
            raise ValueError("invalid e-mail address")
        return email


class UserPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    locale: Literal["id", "en"] | None = None
    is_active: bool | None = None


class AssignmentsIn(ApiModel):
    assignments: list[AssignmentIn] = Field(max_length=100)


class AuditLogOut(ApiModel):
    id: uuid.UUID
    at: ISODate
    user_id: uuid.UUID | None = None
    user_email: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    store_id: uuid.UUID | None = None
    ip: str | None = None
    user_agent: str | None = None
    details: dict[str, Any]


class RetentionSettingsModel(ApiModel):
    raw_video_days: int = Field(ge=1, le=30)
    event_clips_days: int = Field(ge=7, le=365)
    structured_events_days: int = Field(ge=30, le=1095)
    analytics_days: int = Field(ge=30, le=1095)
    audit_log_days: int = Field(ge=90, le=3650)
    dataset_days: int = Field(ge=30, le=1095)


ChannelKindT = Literal["telegram", "whatsapp", "email", "webhook"]


class NotificationChannelOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID | None = None
    channel: ChannelKindT
    name: str
    target_masked: str
    enabled: bool
    created_at: ISODate


class NotificationChannelCreate(ApiModel):
    store_id: uuid.UUID | None = None
    channel: ChannelKindT
    name: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=500)
    enabled: bool = True
    secret: str | None = Field(default=None, min_length=8, max_length=500)  # webhook HMAC secret (addition)


class NotificationChannelUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    target: str | None = Field(default=None, min_length=1, max_length=500)
    enabled: bool | None = None
    secret: str | None = Field(default=None, min_length=8, max_length=500)


class ChannelTestOut(ApiModel):
    ok: bool
    error: str | None = None


class CameraHealthRow(ApiModel):
    camera_id: uuid.UUID
    camera_name: str
    store_id: uuid.UUID
    store_name: str
    status: str
    input_fps: float | None = None
    analysis_fps: float | None = None
    width: int | None = None
    height: int | None = None
    last_frame_at: ISODate | None = None
    flags: list[str]
    brightness: float | None = None
    sharpness: float | None = None
    drift_score: float | None = None
    reconnects: int
    error: str | None = None


class HealthCameras(ApiModel):
    total: int
    online: int
    degraded: int
    offline: int


class HealthStoreRow(ApiModel):
    store_id: uuid.UUID
    store_name: str
    edge: EdgeDeviceOut | None = None
    cameras: HealthCameras
    outbox_depth: int | None = None
    outbox_oldest_age_seconds: float | None = None
    last_seen_at: ISODate | None = None


class HealthOverview(ApiModel):
    stores: list[HealthStoreRow]
    alert_latency_p95_ms: float | None = None
    ingest_lag_seconds: float | None = None


class DatasetItemOut(ApiModel):
    id: uuid.UUID
    source: Literal["false_positive", "role_correction", "manual"]
    event_id: uuid.UUID | None = None
    store_id: uuid.UUID
    camera_id: uuid.UUID | None = None
    label: str
    notes: str | None = None
    status: Literal["pending", "exported", "discarded"]
    has_clip: bool
    has_snapshot: bool
    created_at: ISODate
    created_by: str | None = None
    exported_at: ISODate | None = None


class DatasetItemPatch(ApiModel):
    status: Literal["pending", "exported", "discarded"] | None = None
    label: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)


class DatasetExportIn(ApiModel):
    item_ids: list[uuid.UUID] | None = Field(default=None, max_length=5000)
    format: Literal["cvat_video", "coco"]
