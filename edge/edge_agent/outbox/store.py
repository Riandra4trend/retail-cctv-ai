"""Durable SQLite outbox (architecture 2.3): every outgoing message is written here first.

* WAL-mode SQLite at ``DATA_DIR/outbox.db``; one connection guarded by a lock (the pipeline
  thread writes, the forwarder on the event loop reads/acks).
* Columns: ``id`` (autoincrement), ``kind``, ``priority`` (0 events + media, 1 health, 2 metrics /
  visits / segments / crossings / tables, 3 heatmaps), ``subject``, ``msg_id`` (UNIQUE – a
  re-enqueue of the same message is a no-op), ``payload``, ``media`` (JSON file list),
  ``created_at``, ``attempts`` (drives the backoff), ``failures`` (server-side rejections, caps
  media retries), ``next_attempt_at``, ``size`` (payload + media bytes) and ``ordering_key``.
* :meth:`Outbox.next_batch` returns due items by ``(priority, id)``; an item is held back while an
  older item with the same ``ordering_key`` (the event id) is still queued, so an event's
  ``opened < media < updated < closed`` order is preserved even across retries.
* :meth:`Outbox.nack` reschedules with exponential backoff and jitter (1 s doubling, cap 300 s).
* Retention (:meth:`Outbox.enforce_retention`): items older than ``buffer_max_hours`` are dropped
  (events and media only after 7x that), and while the outbox exceeds ``buffer_max_mb`` the
  oldest items are dropped by priority 3 -> 2 -> 1 -> 0. The dropped counter is persisted.
* Ephemeral kinds (:data:`cctv_contracts.messages.EPHEMERAL_KINDS`) are refused – they bypass the
  outbox and are dropped when offline.
* A corrupt database is moved aside (``outbox.db.corrupt-<ts>``) and recreated with a warning; a
  full disk triggers an emergency retention pass and one retry.
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cctv_contracts.messages import EPHEMERAL_KINDS, EventMessage, MessageKind
from pydantic import BaseModel

log = logging.getLogger(__name__)

PRIORITY: dict[str, int] = {
    "event": 0,
    "media": 0,
    "health": 1,
    "metrics": 2,
    "visits": 2,
    "segments": 2,
    "crossings": 2,
    "tables": 2,
    "heatmap": 3,
}
BACKOFF_BASE = 1.0
BACKOFF_CAP = 300.0
EVENT_AGE_FACTOR = 7.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    priority INTEGER NOT NULL,
    subject TEXT NOT NULL,
    msg_id TEXT NOT NULL UNIQUE,
    payload BLOB NOT NULL,
    media TEXT,
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    size INTEGER NOT NULL,
    ordering_key TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbox(priority, id);
CREATE INDEX IF NOT EXISTS ix_outbox_order ON outbox(ordering_key, id);
CREATE INDEX IF NOT EXISTS ix_outbox_created ON outbox(created_at);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(slots=True)
class MediaFile:
    field: str  # "clip" | "snapshot"
    path: str
    content_type: str

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "path": self.path, "content_type": self.content_type}


@dataclass(slots=True)
class OutboxItem:
    id: int
    kind: str
    priority: int
    subject: str
    msg_id: str
    payload: bytes
    media: list[MediaFile]
    created_at: float
    attempts: int
    failures: int
    next_attempt_at: float
    size: int
    ordering_key: str | None


def backoff_delay(attempts: int, rng: random.Random | None = None) -> float:
    r = rng or random
    base = min(BACKOFF_CAP, BACKOFF_BASE * (2 ** max(0, attempts - 1)))
    return min(BACKOFF_CAP, base * r.uniform(0.8, 1.2))


class Outbox:
    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], float] = time.time,
        max_hours: float = 24.0,
        max_mb: float = 2048.0,
    ) -> None:
        self.path = Path(path)
        self.clock = clock
        self.max_hours = max_hours
        self.max_mb = max_mb
        self._lock = threading.RLock()
        self._rng = random.Random()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._open()
        self._dropped = int(self._meta_get("dropped", "0"))

    # ------------------------------------------------------------------ connection

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
        except sqlite3.Error:
            conn.close()  # release the file handle (Windows cannot move an open file aside)
            raise
        return conn

    def _open(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = None
        try:
            conn = self._connect()
            row = conn.execute("PRAGMA quick_check").fetchone()
            if not row or row[0] != "ok":
                raise sqlite3.DatabaseError(f"integrity check failed: {row[0] if row else '?'}")
            return conn
        except sqlite3.DatabaseError as exc:
            log.warning("outbox database is corrupt (%s); moving it aside and starting a new one", exc)
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            stamp = time.strftime("%Y%m%d%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(self.path) + suffix)
                if p.exists():
                    try:
                        p.replace(Path(f"{self.path}.corrupt-{stamp}{suffix}"))
                    except OSError:
                        p.unlink(missing_ok=True)
            return self._connect()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def configure(self, *, max_hours: float, max_mb: float) -> None:
        self.max_hours = max_hours
        self.max_mb = max_mb

    def _meta_get(self, key: str, default: str) -> str:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def _meta_set(self, key: str, value: str) -> None:
        self._conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ------------------------------------------------------------------ enqueue

    def put(self, msg: BaseModel, subject: str) -> bool:
        """Enqueue a durable message. Returns False if it was dropped (disk full)."""
        kind = str(msg.kind)
        if MessageKind(kind) in EPHEMERAL_KINDS:
            raise ValueError(f"ephemeral message kind {kind!r} must not be written to the outbox")
        payload = msg.model_dump_json().encode("utf-8")
        ordering = str(msg.event.event_id) if isinstance(msg, EventMessage) else None
        return self._insert(kind, PRIORITY.get(kind, 2), subject, str(msg.msg_id), payload, None, ordering)

    def put_media(self, event: EventMessage, files: Sequence[MediaFile], subject: str = "") -> bool:
        """Enqueue a media upload carrying the event it belongs to."""
        payload = event.model_dump_json().encode("utf-8")
        return self._insert("media", 0, subject, f"media:{event.msg_id}", payload, list(files), str(event.event.event_id))

    def _insert(
        self,
        kind: str,
        priority: int,
        subject: str,
        msg_id: str,
        payload: bytes,
        media: list[MediaFile] | None,
        ordering: str | None,
    ) -> bool:
        size = len(payload)
        if media:
            for m in media:
                try:
                    size += Path(m.path).stat().st_size
                except OSError:
                    pass
        media_json = json.dumps([m.to_dict() for m in media]) if media else None
        now = self.clock()
        sql = (
            "INSERT OR IGNORE INTO outbox(kind, priority, subject, msg_id, payload, media, created_at, next_attempt_at, size, ordering_key)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        args = (kind, priority, subject, msg_id, payload, media_json, now, 0.0, size, ordering)
        with self._lock:
            for attempt in range(2):
                try:
                    self._conn.execute(sql, args)
                    return True
                except sqlite3.OperationalError as exc:
                    if "full" in str(exc).lower() and attempt == 0:
                        log.error("outbox disk full; dropping low-priority messages")
                        self._shrink(target_bytes=int(self._total_bytes() * 0.7))
                        continue
                    log.error("outbox write failed: %s", exc)
                    break
                except sqlite3.DatabaseError as exc:
                    log.error("outbox database error (%s); recreating", exc)
                    self._conn = self._open()
            self._count_dropped(1)
            return False

    # ------------------------------------------------------------------ dequeue

    def next_batch(self, limit: int = 100, now: float | None = None, kinds: Iterable[str] | None = None) -> list[OutboxItem]:
        now = self.clock() if now is None else now
        where = ["o.next_attempt_at <= ?"]
        args: list[Any] = [now]
        if kinds is not None:
            kl = list(kinds)
            where.append(f"o.kind IN ({','.join('?' * len(kl))})")
            args.extend(kl)
        sql = (
            "SELECT o.id, o.kind, o.priority, o.subject, o.msg_id, o.payload, o.media, o.created_at, o.attempts, o.failures,"
            " o.next_attempt_at, o.size, o.ordering_key FROM outbox o WHERE "
            + " AND ".join(where)
            + " AND (o.ordering_key IS NULL OR NOT EXISTS (SELECT 1 FROM outbox p WHERE p.ordering_key = o.ordering_key AND p.id < o.id))"
            " ORDER BY o.priority, o.id LIMIT ?"
        )
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out: list[OutboxItem] = []
        for r in rows:
            media = [MediaFile(**m) for m in json.loads(r[6])] if r[6] else []
            out.append(OutboxItem(r[0], r[1], r[2], r[3], r[4], bytes(r[5]), media, r[7], r[8], r[9], r[10], r[11], r[12]))
        return out

    def ack(self, ids: Iterable[int]) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._lock:
            self._conn.executemany("DELETE FROM outbox WHERE id = ?", [(i,) for i in ids])

    def nack(self, ids: Iterable[int], error: str | None = None, *, server_failure: bool = False, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        with self._lock:
            for i in ids:
                row = self._conn.execute("SELECT attempts FROM outbox WHERE id = ?", (i,)).fetchone()
                if row is None:
                    continue
                attempts = int(row[0]) + 1
                delay = backoff_delay(attempts, self._rng)
                self._conn.execute(
                    "UPDATE outbox SET attempts = ?, failures = failures + ?, next_attempt_at = ?, last_error = ? WHERE id = ?",
                    (attempts, 1 if server_failure else 0, now + delay, (error or "")[:500], i),
                )

    def drop(self, ids: Iterable[int], reason: str = "") -> int:
        """Remove poison / expired items (counted as dropped; media files deleted)."""
        ids = list(ids)
        if not ids:
            return 0
        with self._lock:
            self._delete_media_files(ids)
            self._conn.executemany("DELETE FROM outbox WHERE id = ?", [(i,) for i in ids])
            self._count_dropped(len(ids))
        if reason:
            log.warning("dropped %d outbox item(s): %s", len(ids), reason)
        return len(ids)

    def _delete_media_files(self, ids: Sequence[int]) -> None:
        for i in ids:
            row = self._conn.execute("SELECT media FROM outbox WHERE id = ?", (i,)).fetchone()
            if row and row[0]:
                for m in json.loads(row[0]):
                    try:
                        Path(m["path"]).unlink(missing_ok=True)
                    except OSError:
                        log.warning("could not delete a dropped media file", exc_info=True, extra={"path": m["path"]})

    def _count_dropped(self, n: int) -> None:
        self._dropped += n
        try:
            self._meta_set("dropped", str(self._dropped))
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ event patching

    def patch_event_media(self, event_id: str, statuses: dict[str, str], error: str | None) -> int:
        """Rewrite queued event messages of ``event_id`` (e.g. media upload permanently failed).

        Returns the number of patched messages (0 = nothing queued; the caller may enqueue a
        corrective update instead).
        """
        patched = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, payload FROM outbox WHERE ordering_key = ? ORDER BY id", (event_id,)
            ).fetchall()
            for rid, kind, payload in rows:
                data = json.loads(bytes(payload))
                ev = data.get("event") if isinstance(data, dict) else None
                if not isinstance(ev, dict):
                    continue
                for fld, status in statuses.items():
                    ev[fld] = status
                if error:
                    ev.setdefault("attributes", {})["media_error"] = error
                self._conn.execute("UPDATE outbox SET payload = ? WHERE id = ?", (json.dumps(data).encode("utf-8"), rid))
                if kind == "event":
                    patched += 1
        return patched

    # ------------------------------------------------------------------ stats & retention

    def depth(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0])

    def depth_by_kind(self) -> dict[str, int]:
        with self._lock:
            return {k: int(n) for k, n in self._conn.execute("SELECT kind, COUNT(*) FROM outbox GROUP BY kind")}

    def oldest_age(self, now: float | None = None) -> float:
        now = self.clock() if now is None else now
        with self._lock:
            row = self._conn.execute("SELECT MIN(created_at) FROM outbox").fetchone()
        return max(0.0, now - row[0]) if row and row[0] is not None else 0.0

    @property
    def dropped(self) -> int:
        return self._dropped

    def _total_bytes(self) -> int:
        row = self._conn.execute("SELECT COALESCE(SUM(size), 0) FROM outbox").fetchone()
        return int(row[0])

    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes()

    def _shrink(self, target_bytes: int) -> int:
        dropped = 0
        for prio in (3, 2, 1, 0):
            while self._total_bytes() > target_bytes:
                ids = [r[0] for r in self._conn.execute("SELECT id FROM outbox WHERE priority = ? ORDER BY id LIMIT 200", (prio,))]
                if not ids:
                    break
                self._delete_media_files(ids)
                self._conn.executemany("DELETE FROM outbox WHERE id = ?", [(i,) for i in ids])
                dropped += len(ids)
            if self._total_bytes() <= target_bytes:
                break
        if dropped:
            self._count_dropped(dropped)
        return dropped

    def enforce_retention(self, now: float | None = None) -> int:
        """Drop expired items and shrink to ``buffer_max_mb``. Returns the number dropped."""
        now = self.clock() if now is None else now
        dropped = 0
        with self._lock:
            cutoff = now - self.max_hours * 3600.0
            event_cutoff = now - self.max_hours * 3600.0 * EVENT_AGE_FACTOR
            ids = [r[0] for r in self._conn.execute("SELECT id FROM outbox WHERE priority > 0 AND created_at < ?", (cutoff,))]
            ids += [r[0] for r in self._conn.execute("SELECT id FROM outbox WHERE priority = 0 AND created_at < ?", (event_cutoff,))]
            if ids:
                self._delete_media_files(ids)
                self._conn.executemany("DELETE FROM outbox WHERE id = ?", [(i,) for i in ids])
                self._count_dropped(len(ids))
                dropped += len(ids)
            limit = int(self.max_mb * 1024 * 1024)
            if self._total_bytes() > limit:
                dropped += self._shrink(limit)
        if dropped:
            log.warning("outbox retention dropped %d item(s)", dropped)
        return dropped
