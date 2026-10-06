"""Where outgoing messages go.

* :class:`OutboxSink` (production) – durable kinds are written to the SQLite outbox under their
  JetStream subject; ephemeral kinds (live state, positions) are handed to a callback that
  publishes them immediately (or drops them when offline). Media uploads go to the outbox too.
* :class:`MemorySink` – keeps everything in memory (tests).
* :class:`JsonlSink` – writes every message as one JSON line (``simulate``).
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import IO, Protocol

from cctv_contracts.messages import EPHEMERAL_KINDS, EventMessage, MessageKind
from cctv_contracts.subjects import ingest_subject
from pydantic import BaseModel

from .outbox.store import MediaFile, Outbox


class MessageSink(Protocol):
    def emit(self, msg: BaseModel) -> None: ...

    def emit_media(self, event: EventMessage, files: list[MediaFile]) -> None: ...


def _kind(msg: BaseModel) -> MessageKind:
    return MessageKind(str(msg.kind))


class OutboxSink:
    def __init__(
        self,
        outbox: Outbox,
        store_id: str,
        *,
        ephemeral: Callable[[BaseModel], None] | None = None,
        wake: Callable[[], None] | None = None,
    ) -> None:
        self.outbox = outbox
        self.store_id = store_id
        self._ephemeral = ephemeral
        self._wake = wake
        self.counts: Counter[str] = Counter()

    def emit(self, msg: BaseModel) -> None:
        kind = _kind(msg)
        self.counts[kind.value] += 1
        if kind in EPHEMERAL_KINDS:
            if self._ephemeral is not None:
                self._ephemeral(msg)
            return
        self.outbox.put(msg, ingest_subject(self.store_id, kind))
        if self._wake is not None:
            self._wake()

    def emit_media(self, event: EventMessage, files: list[MediaFile]) -> None:
        self.counts["media"] += 1
        self.outbox.put_media(event, files)
        if self._wake is not None:
            self._wake()


class MemorySink:
    def __init__(self) -> None:
        self.messages: list[BaseModel] = []
        self.media: list[tuple[EventMessage, list[MediaFile]]] = []
        self._lock = threading.Lock()

    def emit(self, msg: BaseModel) -> None:
        with self._lock:
            self.messages.append(msg)

    def emit_media(self, event: EventMessage, files: list[MediaFile]) -> None:
        with self._lock:
            self.media.append((event, list(files)))

    def of_kind(self, kind: str) -> list[BaseModel]:
        return [m for m in self.messages if str(m.kind) == kind]


class JsonlSink:
    """One JSON object per line; media uploads are summarised in :attr:`media`."""

    def __init__(self, path: Path | None = None, stream: IO[str] | None = None) -> None:
        self._fh: IO[str] | None = None
        self._own = False
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(path, "w", encoding="utf-8")  # noqa: SIM115 - kept open for the sink lifetime, closed by close()
            self._own = True
        elif stream is not None:
            self._fh = stream
        self.counts: Counter[str] = Counter()
        self.events_by_type: Counter[str] = Counter()
        self.media: list[dict[str, object]] = []
        self.crossings: Counter[str] = Counter()
        self._lock = threading.Lock()

    def emit(self, msg: BaseModel) -> None:
        kind = _kind(msg)
        with self._lock:
            self.counts[kind.value] += 1
            if isinstance(msg, EventMessage) and msg.event.action.value == "opened":
                self.events_by_type[msg.event.type] += 1
            if kind is MessageKind.CROSSINGS:
                for c in msg.crossings:  # type: ignore[attr-defined]
                    key = f"{c.direction.value}{' (duplicate)' if c.duplicate_of else ''}"
                    self.crossings[key] += 1
            if self._fh is not None:
                self._fh.write(msg.model_dump_json())
                self._fh.write("\n")

    def emit_media(self, event: EventMessage, files: list[MediaFile]) -> None:
        with self._lock:
            self.counts["media"] += 1
            self.media.append({"event_id": str(event.event.event_id), "files": [f.to_dict() for f in files]})

    def close(self) -> None:
        if self._fh is not None:
            self._fh.flush()
            if self._own:
                self._fh.close()
            self._fh = None


def dump_jsonl(messages: list[BaseModel], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for m in messages:
            fh.write(json.dumps(json.loads(m.model_dump_json())))
            fh.write("\n")
