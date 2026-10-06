"""Cameras (CV-FR-01..05), zones with versions (CV-FR-10..15) and shifts (CV-FR-12)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Timestamps, UUIDPk
from .coltypes import JSONType, UTCDateTime, utcnow


class Camera(UUIDPk, Timestamps, Base):
    __tablename__ = "cameras"

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    floor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("floors.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Fernet-encrypted stream URL (credentials are secrets).
    stream_url_enc: Mapped[str] = mapped_column(Text, nullable=False)
    stream_url_masked: Mapped[str] = mapped_column(String(2048), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    analysis_fps: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    ptz: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onvif_xaddr: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    input_fps: Mapped[float | None] = mapped_column(Float)
    analysis_fps_actual: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    codec: Mapped[str | None] = mapped_column(String(32))
    last_frame_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    health_flags: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    # brightness, sharpness, drift_score, reconnects, error (from the latest health message)
    health: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    health_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    privacy_masks: Mapped[list[Any]] = mapped_column(JSONType, default=list, nullable=False)
    calibration: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    overlaps_with: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Zone(UUIDPk, Timestamps, Base):
    __tablename__ = "zones"
    __table_args__ = (Index("ix_zones_store_camera", "store_id", "camera_id"),)

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    points: Mapped[list[Any]] = mapped_column(JSONType, nullable=False)
    in_side: Mapped[str] = mapped_column(String(8), default="right", nullable=False)
    counting_group: Mapped[str | None] = mapped_column(String(64))
    capacity: Mapped[int | None] = mapped_column(Integer)
    role: Mapped[str | None] = mapped_column(String(64))
    is_table: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    seats: Mapped[int | None] = mapped_column(Integer)
    phone_exempt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    color: Mapped[str] = mapped_column(String(7), default="#3b82f6", nullable=False)
    floor_points: Mapped[list[Any] | None] = mapped_column(JSONType)
    area_m2: Mapped[float | None] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ZoneVersion(UUIDPk, Base):
    __tablename__ = "zone_versions"
    __table_args__ = (Index("uq_zone_versions_zone_version", "zone_id", "version", unique=True),)

    zone_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    points: Mapped[list[Any]] = mapped_column(JSONType, nullable=False)
    in_side: Mapped[str] = mapped_column(String(8), default="right", nullable=False)
    floor_points: Mapped[list[Any] | None] = mapped_column(JSONType)
    valid_from: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[str | None] = mapped_column(String(320))


class ZoneTemplate(UUIDPk, Base):
    __tablename__ = "zone_templates"

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_camera_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("cameras.id", ondelete="SET NULL"))
    source_store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="SET NULL"))
    zones: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(320))


class Shift(UUIDPk, Timestamps, Base):
    __tablename__ = "shifts"

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    zone_ids: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    days: Mapped[list[int]] = mapped_column(JSONType, default=list, nullable=False)
    start: Mapped[str] = mapped_column(String(5), nullable=False)
    end: Mapped[str] = mapped_column(String(5), nullable=False)
    breaks: Mapped[list[dict[str, str]]] = mapped_column(JSONType, default=list, nullable=False)
    required_staff: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    note: Mapped[str | None] = mapped_column(Text)
