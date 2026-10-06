"""NATS subject and stream naming shared by the edge agent and the backend."""

from __future__ import annotations

from uuid import UUID

from .messages import MessageKind

INGEST_STREAM = "CCTV_INGEST"
INGEST_PREFIX = "cctv.ingest"
INGEST_FILTER = f"{INGEST_PREFIX}.>"
# JetStream de-duplicates by Nats-Msg-Id inside this window (seconds). Longer gaps are handled
# by the backend's idempotent upserts.
INGEST_DUPLICATE_WINDOW_SECONDS = 2 * 60 * 60
INGEST_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

COMMAND_PREFIX = "cctv.cmd"
LIVE_PREFIX = "cctv.live"
STATE_PREFIX = "cctv.state"  # LiveStateMessage / PositionsMessage, core NATS, ephemeral
STATE_FILTER = f"{STATE_PREFIX}.>"
APP_EVENTS_SUBJECT = "cctv.app.events"  # backend worker -> API replicas (WebSocket fan-out)

MSG_ID_HEADER = "Nats-Msg-Id"
LIVE_META_HEADER = "Cctv-Live-Meta"


def ingest_subject(store_id: UUID | str, kind: MessageKind | str) -> str:
    return f"{INGEST_PREFIX}.{store_id}.{MessageKind(kind).value}"


def parse_ingest_subject(subject: str) -> tuple[str, MessageKind]:
    """Return ``(store_id, kind)`` for an ingest subject; raises ``ValueError`` otherwise."""
    parts = subject.split(".")
    if len(parts) != 4 or ".".join(parts[:2]) != INGEST_PREFIX:
        raise ValueError(f"not an ingest subject: {subject!r}")
    return parts[2], MessageKind(parts[3])


def command_subject(store_id: UUID | str) -> str:
    return f"{COMMAND_PREFIX}.{store_id}"


def live_subject(store_id: UUID | str, camera_id: UUID | str) -> str:
    return f"{LIVE_PREFIX}.{store_id}.{camera_id}"


def state_subject(store_id: UUID | str, kind: MessageKind | str = MessageKind.LIVE_STATE) -> str:
    """Ephemeral per-store state: ``cctv.state.<store_id>.live_state`` / ``.positions``."""
    return f"{STATE_PREFIX}.{store_id}.{MessageKind(kind).value}"
