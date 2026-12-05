"""JetStream consumer for ``cctv.ingest.>`` (stream ``CCTV_INGEST``).

* The stream is ensured on startup (file storage, 7 day max age, 2 h duplicate window).
* Durable pull consumer ``backend-ingest`` (scale by running more workers), explicit ack after
  the DB commit, ``max_deliver`` 10 with backoff.
* Poison messages (invalid / ownership mismatch, or still failing on the last delivery) are
  written to ``ingest_failures`` and acked so they never block the stream.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import TYPE_CHECKING, Any

from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.subjects import (
    INGEST_DUPLICATE_WINDOW_SECONDS,
    INGEST_FILTER,
    INGEST_MAX_AGE_SECONDS,
    INGEST_STREAM,
    parse_ingest_subject,
)

from app.services.ingest import IngestContext, IngestEffects, IngestRejected, IngestService, parse_item

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

DURABLE = "backend-ingest"
BACKOFF_SECONDS = [1, 2, 5, 10, 20, 30, 60, 120, 300]
ACK_WAIT_SECONDS = 60


def _num_delivered(msg: Any) -> int:
    try:
        return int(msg.metadata.num_delivered)
    except Exception:
        return 1


class IngestConsumer:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.service = IngestService(ctx)
        self.max_deliver = ctx.settings.worker_ingest_max_deliver

    # ------------------------------------------------------------------ JetStream plumbing
    async def ensure_stream(self, js: Any) -> None:
        from nats.js.api import StorageType, StreamConfig
        from nats.js.errors import NotFoundError

        config = StreamConfig(
            name=INGEST_STREAM,
            subjects=[INGEST_FILTER],
            max_age=float(INGEST_MAX_AGE_SECONDS),
            duplicate_window=float(INGEST_DUPLICATE_WINDOW_SECONDS),
            storage=StorageType.FILE,
        )
        try:
            await js.stream_info(INGEST_STREAM)
            try:
                await js.update_stream(config)
            except Exception:
                log.debug("stream update skipped", exc_info=True)
        except NotFoundError:
            await js.add_stream(config)
            log.info("created JetStream stream %s", INGEST_STREAM)

    async def run(self, stop: asyncio.Event) -> None:
        from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy

        while not stop.is_set():
            bus = self.ctx.bus
            nc = getattr(bus, "nc", None)
            if not bus.connected or nc is None:
                await _sleep(stop, 2.0)
                continue
            try:
                js = nc.jetstream()
                await self.ensure_stream(js)
                psub = await js.pull_subscribe(
                    INGEST_FILTER,
                    durable=DURABLE,
                    stream=INGEST_STREAM,
                    config=ConsumerConfig(
                        durable_name=DURABLE,
                        ack_policy=AckPolicy.EXPLICIT,
                        deliver_policy=DeliverPolicy.ALL,
                        max_deliver=self.max_deliver,
                        ack_wait=float(ACK_WAIT_SECONDS),
                        backoff=[float(b) for b in BACKOFF_SECONDS[: max(1, self.max_deliver - 1)]],
                        max_ack_pending=10_000,
                    ),
                )
                log.info("ingest consumer %s attached to %s", DURABLE, INGEST_STREAM)
                while not stop.is_set() and bus.connected:
                    try:
                        msgs = await psub.fetch(self.ctx.settings.worker_ingest_batch, timeout=2.0)
                    except TimeoutError:
                        continue
                    except Exception as exc:
                        if exc.__class__.__name__ == "TimeoutError":
                            continue
                        raise
                    for msg in msgs:
                        await self.handle(msg)
            except asyncio.CancelledError:
                raise
            except Exception:
                _throttled_logger.exception("ingest consumer error; restarting in 5 s")
                await _sleep(stop, 5.0)

    # ------------------------------------------------------------------ message handling
    async def handle(self, msg: Any) -> str:
        """Process one JetStream message; returns ``accepted|duplicate|poison|retry``."""
        subject = getattr(msg, "subject", "")
        data: bytes = bytes(getattr(msg, "data", b""))
        try:
            store_raw, kind = parse_ingest_subject(subject)
            subject_store = uuid.UUID(store_raw)
        except ValueError as exc:
            await self._poison(msg, subject, data, f"invalid subject: {exc}")
            return "poison"
        try:
            parsed = parse_item(data)
        except IngestRejected as exc:
            await self._poison(msg, subject, data, str(exc), store_id=subject_store, kind=kind.value)
            return "poison"
        if parsed.kind != kind.value:
            await self._poison(msg, subject, data, f"message kind {parsed.kind!r} does not match subject kind {kind.value!r}", store_id=subject_store, kind=kind.value)
            return "poison"
        effects = IngestEffects()
        ictx = IngestContext(transport="nats", subject_store_id=subject_store, subject=subject)
        async with self.ctx.db.session() as session:
            try:
                outcome = await self.service.process(session, parsed, ictx, effects)
                await session.commit()
            except IngestRejected as exc:
                await session.rollback()
                await self._poison(msg, subject, data, str(exc), store_id=subject_store, kind=kind.value, msg_id=str(parsed.msg_id))
                return "poison"
            except Exception as exc:
                await session.rollback()
                delivered = _num_delivered(msg)
                if delivered >= self.max_deliver:
                    log.error("ingest of %s failed on the last delivery; dead-lettering", subject, exc_info=True)
                    await self._poison(
                        msg, subject, data, f"processing failed after {delivered} deliveries: {exc.__class__.__name__}: {exc}",
                        store_id=subject_store, kind=kind.value, msg_id=str(parsed.msg_id), deliveries=delivered,
                    )
                    return "poison"
                log.warning("ingest of %s failed (delivery %d); will retry", subject, delivered, exc_info=True)
                delay = BACKOFF_SECONDS[min(delivered - 1, len(BACKOFF_SECONDS) - 1)]
                try:
                    await msg.nak(delay=delay)
                except TypeError:
                    await msg.nak()
                return "retry"
            await self.service.after_commit(session, effects)
        await msg.ack()
        self._count(kind.value, outcome)
        return outcome

    async def _poison(
        self,
        msg: Any,
        subject: str,
        data: bytes,
        error: str,
        *,
        store_id: uuid.UUID | None = None,
        kind: str | None = None,
        msg_id: str | None = None,
        deliveries: int | None = None,
    ) -> None:
        try:
            async with self.ctx.db.session() as session:
                await self.service.record_failure(
                    session,
                    transport="nats",
                    error=error,
                    payload=data,
                    subject=subject,
                    store_id=store_id,
                    kind=kind,
                    msg_id=msg_id,
                    deliveries=deliveries or _num_delivered(msg),
                )
                await session.commit()
        except Exception:
            log.exception("could not record ingest failure for %s", subject)
        await msg.ack()
        self._count(kind or "unknown", "poison")

    def _count(self, kind: str, outcome: str) -> None:
        try:
            from app.metrics import INGEST_MESSAGES

            INGEST_MESSAGES.labels(transport="nats", kind=kind, outcome=outcome).inc()
        except Exception:  # pragma: no cover
            pass


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass
