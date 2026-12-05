"""Outbox forwarder: drains the durable outbox to the uplink (architecture 2.3).

* Delivers due items in ``(priority, id)`` order in batches; acks successes, reschedules
  transient failures with backoff, drops poison messages (logged, counted).
* Media uploads are retried with backoff; after :data:`MEDIA_MAX_SERVER_FAILURES` server-side
  failures (or a poison answer) the upload is abandoned and the event's queued messages are
  patched to ``clip_status``/``snapshot_status = failed`` with ``attributes.media_error`` (or a
  corrective ``updated`` message is queued when nothing is left to patch).
* 401/403 pause delivery for :data:`AUTH_PAUSE_SECONDS` and expose ``auth_error``.
* Tracks online/offline (the uplink answered recently), outbox depth and oldest age.
* Ephemeral messages (live state, positions) bypass the outbox: published immediately when
  online, dropped (and counted) when offline.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from cctv_contracts.messages import EPHEMERAL_KINDS, EventMessage, MessageKind
from cctv_contracts.subjects import ingest_subject, state_subject
from pydantic import BaseModel

from .store import Outbox, OutboxItem
from .transport import DeliveryResult, DeliveryStatus, Transport

log = logging.getLogger(__name__)

AUTH_PAUSE_SECONDS = 60.0
MEDIA_MAX_SERVER_FAILURES = 8
IDLE_WAIT_SECONDS = 1.0
RETENTION_EVERY_SECONDS = 60.0


class Forwarder:
    def __init__(
        self,
        outbox: Outbox,
        transport: Transport,
        *,
        store_id: str,
        clock: Callable[[], float] = time.time,
        batch_size: int = 100,
    ) -> None:
        self.outbox = outbox
        self.transport = transport
        self.store_id = store_id
        self.clock = clock
        self.batch_size = batch_size
        self.auth_error: str | None = None
        self.last_error: str | None = None
        self._paused_until = 0.0
        self._wake = asyncio.Event()
        self._last_success: float | None = None
        self._last_failure: float | None = None
        self._last_retention = 0.0
        self.sent: dict[str, int] = {}
        self.dropped_ephemeral = 0

    # ------------------------------------------------------------------ status

    @property
    def online(self) -> bool:
        if not self.transport.connected or self.auth_error:
            return False
        if self._last_failure is None:
            return True
        return self._last_success is not None and self._last_success >= self._last_failure

    def stats(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "depth": self.outbox.depth(),
            "oldest_age_seconds": round(self.outbox.oldest_age(self.clock()), 1),
            "dropped": self.outbox.dropped,
            "dropped_ephemeral": self.dropped_ephemeral,
            "sent": dict(self.sent),
            "auth_error": self.auth_error,
            "last_error": self.last_error,
        }

    def wake(self) -> None:
        self._wake.set()

    # ------------------------------------------------------------------ ephemeral

    async def publish_ephemeral(self, msg: BaseModel) -> bool:
        kind = MessageKind(str(msg.kind))
        if kind not in EPHEMERAL_KINDS:
            raise ValueError(f"{kind} is not an ephemeral kind")
        if not self.online:
            self.dropped_ephemeral += 1
            return False
        ok = await self.transport.publish_ephemeral(state_subject(self.store_id, kind), msg.model_dump_json().encode("utf-8"))
        if not ok:
            self.dropped_ephemeral += 1
        return ok

    # ------------------------------------------------------------------ delivery

    async def run(self, stop: asyncio.Event) -> None:
        await self.transport.start()
        while not stop.is_set():
            try:
                n = await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("forwarder step failed")
                n = 0
            if n == 0:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), IDLE_WAIT_SECONDS)
                except TimeoutError:
                    pass

    async def step(self) -> int:
        """One delivery round. Returns the number of items handled (0 = idle)."""
        now = self.clock()
        if now - self._last_retention >= RETENTION_EVERY_SECONDS:
            self._last_retention = now
            await asyncio.to_thread(self.outbox.enforce_retention, now)
        if now < self._paused_until:
            return 0
        batch = await asyncio.to_thread(self.outbox.next_batch, self.batch_size, now)
        if not batch:
            return 0
        messages = [i for i in batch if i.kind != "media"]
        media = [i for i in batch if i.kind == "media"]
        handled = 0
        if messages:
            try:
                results = await self.transport.publish(messages)
            except Exception as exc:
                log.warning("transport publish raised: %s", exc)
                results = [DeliveryResult(DeliveryStatus.RETRY, str(exc))] * len(messages)
            handled += await self._apply(messages, results)
        for item in media:
            if self.clock() < self._paused_until:
                break
            try:
                res = await self.transport.upload_media(item)
            except Exception as exc:
                log.warning("media upload raised: %s", exc)
                res = DeliveryResult(DeliveryStatus.RETRY, str(exc))
            handled += await self._apply_media(item, res)
        return handled

    async def _apply(self, items: list[OutboxItem], results: list[DeliveryResult]) -> int:
        now = self.clock()
        acks: list[int] = []
        for item, res in zip(items, results, strict=False):
            if res.status is DeliveryStatus.OK:
                acks.append(item.id)
                self.sent[item.kind] = self.sent.get(item.kind, 0) + 1
            elif res.status is DeliveryStatus.POISON:
                log.error("dropping undeliverable %s message %s: %s", item.kind, item.msg_id, res.error)
                await asyncio.to_thread(self.outbox.drop, [item.id])
            elif res.status is DeliveryStatus.AUTH:
                self._auth_failed(res.error)
                await asyncio.to_thread(self.outbox.nack, [item.id], res.error)
            else:
                self.last_error = res.error
                await asyncio.to_thread(self.outbox.nack, [item.id], res.error, server_failure=res.server_failure)
        if acks:
            await asyncio.to_thread(self.outbox.ack, acks)
            self._last_success = now
            self.auth_error = None
        if len(acks) < len(items):
            self._last_failure = now
        return len(items)

    def _auth_failed(self, error: str | None) -> None:
        if not self.auth_error:
            log.error("uplink rejected the device credentials (%s); pausing delivery for %.0f s", error, AUTH_PAUSE_SECONDS)
        self.auth_error = error or "unauthorized"
        self._paused_until = self.clock() + AUTH_PAUSE_SECONDS

    async def _apply_media(self, item: OutboxItem, res: DeliveryResult) -> int:
        now = self.clock()
        if res.status is DeliveryStatus.OK:
            await asyncio.to_thread(self._ack_media, item)
            self.sent["media"] = self.sent.get("media", 0) + 1
            self._last_success = now
            return 1
        if res.status is DeliveryStatus.AUTH:
            self._auth_failed(res.error)
            await asyncio.to_thread(self.outbox.nack, [item.id], res.error)
            self._last_failure = now
            return 1
        give_up = res.status is DeliveryStatus.POISON or (res.server_failure and item.failures + 1 >= MEDIA_MAX_SERVER_FAILURES)
        if not give_up:
            self.last_error = res.error
            await asyncio.to_thread(self.outbox.nack, [item.id], res.error, server_failure=res.server_failure)
            self._last_failure = now
            return 1
        log.error("media upload for event %s failed permanently: %s", item.ordering_key, res.error)
        await asyncio.to_thread(self._fail_media, item, res.error or "upload failed")
        return 1

    def _ack_media(self, item: OutboxItem) -> None:
        self.outbox.ack([item.id])
        for f in item.media:
            try:
                Path(f.path).unlink(missing_ok=True)
            except OSError:
                log.warning("could not delete an uploaded media file", exc_info=True, extra={"path": f.path})

    def _fail_media(self, item: OutboxItem, error: str) -> None:
        statuses = {f"{f.field}_status": "failed" for f in item.media}
        self.outbox.drop([item.id])
        if not item.ordering_key:
            return
        patched = self.outbox.patch_event_media(item.ordering_key, statuses, error)
        if patched:
            return
        # Nothing left to patch: queue a corrective update built from the embedded event.
        try:
            data = json.loads(item.payload)
            data["msg_id"] = str(uuid4())
            ev = data["event"]
            if ev.get("action") != "closed":
                ev["action"] = "updated"
            ev.update(statuses)
            ev.setdefault("attributes", {})["media_error"] = error
            msg = EventMessage.model_validate(data)
            self.outbox.put(msg, ingest_subject(self.store_id, MessageKind.EVENT))
        except (ValueError, KeyError) as exc:
            log.warning("could not queue the media failure update: %s", exc)
