from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import Field

from .common import ApiModel, ISODate

EventStatusT = Literal["new", "acknowledged", "resolved", "false_positive"]
MediaStatusT = Literal["none", "pending", "ready", "failed"]
SeverityT = Literal["critical", "high", "medium", "low"]
ChannelT = Literal["in_app", "telegram", "whatsapp", "email", "webhook"]


class EventOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    store_name: str
    camera_id: uuid.UUID | None = None
    camera_name: str | None = None
    zone_id: uuid.UUID | None = None
    zone_name: str | None = None
    zone_version: int | None = None
    rule_id: uuid.UUID | None = None
    rule_name: str | None = None
    type: str
    title: str
    severity: SeverityT
    status: EventStatusT
    subject: str
    subject_role: Literal["employee", "customer", "unknown"] | None = None
    track_id: str | None = None
    person_id: str | None = None
    started_at: ISODate
    triggered_at: ISODate
    ended_at: ISODate | None = None
    duration_seconds: float | None = None
    confidence: float
    value: bool | float | str | None = None
    threshold: bool | float | str | list[str] | None = None
    peak_value: float | None = None
    bbox: tuple[float, float, float, float] | None = None
    clip_status: MediaStatusT
    snapshot_status: MediaStatusT
    attributes: dict[str, Any]
    received_at: ISODate
    acknowledged_at: ISODate | None = None
    acknowledged_by: str | None = None
    resolved_at: ISODate | None = None
    resolved_by: str | None = None
    false_positive_reason: str | None = None
    comment_count: int


class EventCommentOut(ApiModel):
    id: uuid.UUID
    event_id: uuid.UUID
    user_id: uuid.UUID
    user_name: str
    body: str
    created_at: ISODate


class EventHistoryItem(ApiModel):
    at: ISODate
    user_name: str | None = None
    from_status: EventStatusT | None = None
    to_status: EventStatusT
    note: str | None = None


class AlertDeliveryOut(ApiModel):
    id: uuid.UUID
    event_id: uuid.UUID
    kind: Literal["opened", "resolved"]
    channel: ChannelT
    target_masked: str | None = None
    status: Literal["pending", "sent", "failed", "retrying", "skipped"]
    attempts: int
    last_error: str | None = None
    sent_at: ISODate | None = None
    latency_ms: int | None = None
    created_at: ISODate


class EventDetail(EventOut):
    comments: list[EventCommentOut]
    alerts: list[AlertDeliveryOut]
    history: list[EventHistoryItem]


class EventStats(ApiModel):
    total: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    by_severity: dict[str, int]
    reviewed: int
    false_positives: int
    precision: float | None = None
    mean_ack_seconds: float | None = None
    alert_latency_p95_ms: float | None = None


class TransitionIn(ApiModel):
    to: EventStatusT
    comment: str | None = Field(default=None, max_length=2000)
    false_positive_reason: str | None = Field(default=None, max_length=1000)


class CommentIn(ApiModel):
    body: str = Field(min_length=1, max_length=2000)


class NotificationOut(ApiModel):
    id: uuid.UUID
    event_id: uuid.UUID | None = None
    store_id: uuid.UUID | None = None
    title: str
    body: str
    severity: str
    created_at: ISODate
    read_at: ISODate | None = None


class TrackLabelIn(ApiModel):
    store_id: uuid.UUID
    camera_id: uuid.UUID
    track_id: str = Field(min_length=1, max_length=128)
    role: Literal["employee", "customer"]
    event_id: uuid.UUID | None = None


class TrackLabelOut(ApiModel):
    applied_on_edge: bool
    dataset_item_id: uuid.UUID


class MediaStatusOut(ApiModel):
    clip_status: MediaStatusT
    snapshot_status: MediaStatusT


class SignedExport(ApiModel):
    url: str
    expires_at: ISODate
    count: int
