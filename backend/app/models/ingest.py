"""Ingest bookkeeping: msg_id de-duplication and the dead-letter table."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, UUIDPk
from .coltypes import UTCDateTime, utcnow


class IngestedMessage(Base):
    __tablename__ = "ingested_messages"
    __table_args__ = (Index("ix_ingested_messages_received", "received_at"),)

    msg_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class IngestFailure(UUIDPk, Base):
    __tablename__ = "ingest_failures"
    __table_args__ = (Index("ix_ingest_failures_received", "received_at"),)

    store_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    transport: Mapped[str] = mapped_column(String(8), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(255))
    kind: Mapped[str | None] = mapped_column(String(16))
    msg_id: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[str | None] = mapped_column(Text)
    deliveries: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
