"""Events, workflow, alert deliveries, notifications and track labels (CV-FR-83..85, 97)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, UUIDPk
from .coltypes import JSONType, UTCDateTime, utcnow

ACTION_RANK = {"opened": 1, "updated": 2, "closed": 3}


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_store_triggered", "store_id", "triggered_at"),
        Index("ix_events_triggered_id", "triggered_at", "id"),
        Index("ix_events_status", "status"),
        Index("ix_events_type", "type"),
        Index("ix_events_rule", "rule_id"),
    )

    # The edge assigns the id (``event_id``); events upsert by it.
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    zone_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    zone_version: Mapped[int | None] = mapped_column(Integer)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    rule_version: Mapped[int | None] = mapped_column(Integer)
    rule_name: Mapped[str | None] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="new", nullable=False)
    subject: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_role: Mapped[str | None] = mapped_column(String(16))
    track_id: Mapped[str | None] = mapped_column(String(128))
    person_id: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    value: Mapped[Any] = mapped_column(JSONType, nullable=True)
    threshold: Mapped[Any] = mapped_column(JSONType, nullable=True)
    peak_value: Mapped[float | None] = mapped_column(Float)
    bbox: Mapped[list[float] | None] = mapped_column(JSONType)
    # Status reported by the edge; the API derives the effective status from the stored keys.
    edge_clip_status: Mapped[str] = mapped_column(String(10), default="none", nullable=False)
    edge_snapshot_status: Mapped[str] = mapped_column(String(10), default="none", nullable=False)
    clip_status: Mapped[str] = mapped_column(String(10), default="none", nullable=False)
    snapshot_status: Mapped[str] = mapped_column(String(10), default="none", nullable=False)
    clip_key: Mapped[str | None] = mapped_column(String(512))
    snapshot_key: Mapped[str | None] = mapped_column(String(512))
    clip_size: Mapped[int | None] = mapped_column(Integer)
    snapshot_size: Mapped[int | None] = mapped_column(Integer)
    media_expired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    last_action: Mapped[str] = mapped_column(String(10), default="opened", nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(128))
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    acknowledged_by: Mapped[str | None] = mapped_column(String(320))
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    resolved_by: Mapped[str | None] = mapped_column(String(320))
    false_positive_reason: Mapped[str | None] = mapped_column(Text)
    comment_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class EventComment(UUIDPk, Base):
    __tablename__ = "event_comments"

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class EventHistory(UUIDPk, Base):
    __tablename__ = "event_history"

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str | None] = mapped_column(String(200))
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class AlertDelivery(UUIDPk, Base):
    __tablename__ = "alert_deliveries"
    __table_args__ = (
        Index("uq_alert_deliveries_dedupe", "event_id", "kind", "channel", "target_hash", unique=True),
        Index("ix_alert_deliveries_due", "status", "next_attempt_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # opened | resolved
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    channel_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("notification_channels.id", ondelete="SET NULL"))
    target_enc: Mapped[str | None] = mapped_column(Text)
    target_masked: Mapped[str | None] = mapped_column(String(320))
    target_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(10), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    locale: Mapped[str] = mapped_column(String(5), default="id", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Notification(UUIDPk, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", "created_at"),
        Index("uq_notifications_user_event_kind", "user_id", "event_id", "kind", unique=True),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("events.id", ondelete="CASCADE"))
    store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(16), default="event", nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(10), default="medium", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class TrackLabel(UUIDPk, Base):
    __tablename__ = "track_labels"
    __table_args__ = (Index("ix_track_labels_store_track", "store_id", "camera_id", "track_id"),)

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    track_id: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    applied_on_edge: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    dataset_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
