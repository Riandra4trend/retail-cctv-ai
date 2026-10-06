"""Organization -> region -> store -> floor, and edge devices (CV-FR-02)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Float, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Timestamps, UUIDPk
from .coltypes import JSONType, UTCDateTime


class Organization(UUIDPk, Timestamps, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_locale: Mapped[str] = mapped_column(String(5), default="id", nullable=False)
    # OrgSettings fields + "edge_settings" (EdgeSettings overrides) + "feature_flags".
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)


class Region(UUIDPk, Timestamps, Base):
    __tablename__ = "regions"
    __table_args__ = (Index("uq_regions_org_name", "org_id", "name", unique=True),)

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Store(UUIDPk, Timestamps, Base):
    __tablename__ = "stores"
    __table_args__ = (
        Index(
            "uq_stores_org_code_active",
            "org_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("regions.id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Jakarta", nullable=False)
    opening_hours: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    capacity: Mapped[int | None] = mapped_column(Integer)
    occupancy_mode: Mapped[str] = mapped_column(String(20), default="hybrid", nullable=False)
    day_reset_time: Mapped[str] = mapped_column(String(5), default="04:00", nullable=False)
    staff_roles: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    # EdgeSettings overrides for this store (on top of the org overrides).
    edge_settings: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Floor(UUIDPk, Timestamps, Base):
    __tablename__ = "floors"

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    width_m: Mapped[float] = mapped_column(Float, nullable=False)
    height_m: Mapped[float] = mapped_column(Float, nullable=False)
    plan_key: Mapped[str | None] = mapped_column(String(512))
    plan_content_type: Mapped[str | None] = mapped_column(String(64))
    plan_width_px: Mapped[int | None] = mapped_column(Integer)
    plan_height_px: Mapped[int | None] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class EdgeDevice(UUIDPk, Timestamps, Base):
    __tablename__ = "edge_devices"

    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_rotated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_health_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_config_fetch_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    version: Mapped[str | None] = mapped_column(String(64))
    config_version: Mapped[str | None] = mapped_column(String(64))
    health: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    reported_device_id: Mapped[str | None] = mapped_column(String(128))
    offline_marked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
