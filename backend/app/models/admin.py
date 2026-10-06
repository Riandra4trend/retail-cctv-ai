"""Audit log, retention, notification channels, dataset, manual counts and export files."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Timestamps, UUIDPk
from .coltypes import JSONType, UTCDateTime, utcnow


class AuditLog(UUIDPk, Base):
    """Append-only (CV-FR-101). Rows are only removed by the retention job."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_org_at", "org_id", "at"),
        Index("ix_audit_logs_action", "action"),
        Index("ix_audit_logs_store", "store_id"),
    )

    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    user_email: Mapped[str | None] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128))
    store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)


class RetentionSettings(Base):
    __tablename__ = "retention_settings"

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    raw_video_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    event_clips_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    structured_events_days: Mapped[int] = mapped_column(Integer, default=395, nullable=False)
    analytics_days: Mapped[int] = mapped_column(Integer, default=395, nullable=False)
    audit_log_days: Mapped[int] = mapped_column(Integer, default=730, nullable=False)
    dataset_days: Mapped[int] = mapped_column(Integer, default=365, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(320))
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_run_result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class NotificationChannel(UUIDPk, Timestamps, Base):
    __tablename__ = "notification_channels"
    __table_args__ = (Index("ix_notification_channels_org_store", "org_id", "store_id"),)

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    # NULL = organization-wide default recipients.
    store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    target_enc: Mapped[str] = mapped_column(Text, nullable=False)
    target_masked: Mapped[str] = mapped_column(String(320), nullable=False)
    secret_enc: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class DatasetItem(UUIDPk, Base):
    __tablename__ = "dataset_items"
    __table_args__ = (Index("ix_dataset_items_created", "created_at", "id"),)

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("events.id", ondelete="SET NULL"))
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    camera_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    track_id: Mapped[str | None] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    clip_key: Mapped[str | None] = mapped_column(String(512))
    snapshot_key: Mapped[str | None] = mapped_column(String(512))
    annotation: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(320))
    exported_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ManualCount(UUIDPk, Timestamps, Base):
    __tablename__ = "manual_counts"
    __table_args__ = (Index("uq_manual_counts_store_date", "store_id", "date", unique=True),)

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    entries: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320))


class ExportFile(UUIDPk, Base):
    """Generated zip files (event exports, dataset exports); removed after a day."""

    __tablename__ = "export_files"

    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    size: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
