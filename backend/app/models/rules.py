"""Rules (CV-FR-80/81). Columns mirror ``cctv_contracts.rules.RuleSpec``."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Timestamps, UUIDPk
from .coltypes import JSONType, UTCDateTime

RULE_SPEC_FIELDS = (
    "name",
    "description",
    "enabled",
    "subject",
    "metric",
    "operator",
    "threshold",
    "duration_seconds",
    "grace_seconds",
    "cooldown_seconds",
    "schedule",
    "scope",
    "severity",
    "actions",
    "template",
)


class Rule(UUIDPk, Timestamps, Base):
    __tablename__ = "rules"

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    # NULL = org-wide rule (applies to scope.store_ids, or every store when that list is empty).
    store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stores.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    subject: Mapped[str] = mapped_column(String(16), nullable=False)
    metric: Mapped[str] = mapped_column(String(40), nullable=False)
    operator: Mapped[str] = mapped_column(String(4), nullable=False)
    threshold: Mapped[Any] = mapped_column(JSONType, nullable=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    grace_seconds: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    schedule: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    severity: Mapped[str] = mapped_column(String(10), default="medium", nullable=False)
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    template: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(320))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
