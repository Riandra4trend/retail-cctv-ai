"""Alert dispatcher: sends pending deliveries with retries.

* At most ``CCTV_ALERT_MAX_ATTEMPTS`` (5) attempts with exponential backoff ``2^n`` seconds
  capped at 5 minutes; Telegram's ``retry_after`` (HTTP 429) is honoured.
* ``latency_ms = sent_at - event.triggered_at`` (PRD goal: p95 <= 10 s).
* A per-target rate limit (``CCTV_ALERT_RATE_LIMIT_PER_MINUTE``) postpones bursts without
  spending attempts.
* Deliveries are claimed with a short lease so several workers can run side by side.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from typing import TYPE_CHECKING

import httpx
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.rules import describe_rule, format_duration

from app.models import AlertDelivery, Camera, Event, NotificationChannel, Rule, Store, Zone, utcnow
from app.services import secrets
from app.services.event_text import SEVERITY_LABELS, event_duration, event_title, local_clock
from app.services.rule_store import rule_to_spec

from .channels.base import AlertMessage, ChannelSender, SendResult
from .channels.email import EmailSender
from .channels.in_app import InAppSender
from .channels.telegram import TelegramSender
from .channels.webhook import WebhookSender
from .channels.whatsapp import WhatsAppSender

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

LEASE_SECONDS = 60
MAX_BACKOFF_SECONDS = 300


def backoff_seconds(attempts: int) -> float:
    return float(min(2**attempts, MAX_BACKOFF_SECONDS))


class RateLimiter:
    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(1, per_minute)
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> float:
        """0 when allowed (and recorded), else seconds to wait."""
        now = time.monotonic() if now is None else now
        q = self._hits[key]
        while q and now - q[0] >= 60.0:
            q.popleft()
        if len(q) >= self.per_minute:
            return max(0.5, 60.0 - (now - q[0]))
        q.append(now)
        return 0.0


class AlertDispatcher:
    def __init__(self, ctx: AppContext, http: httpx.AsyncClient | None = None) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self._http = http or httpx.AsyncClient()
        self._own_http = http is None
        self.limiter = RateLimiter(self.settings.alert_rate_limit_per_minute)
        self.senders: dict[str, ChannelSender] = {
            "in_app": InAppSender(),
            "telegram": TelegramSender(self.settings, self._http),
            "whatsapp": WhatsAppSender(self.settings, self._http),
            "email": EmailSender(self.settings),
            "webhook": WebhookSender(self.settings, self._http),
        }

    async def close(self) -> None:
        if self._own_http:
            await self._http.aclose()

    # ------------------------------------------------------------------ loop
    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("alert dispatcher started")
        while not stop.is_set():
            try:
                processed = await self.process_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                _throttled_logger.exception("alert dispatcher iteration failed")
                processed = 0
            if processed:
                continue
            self.ctx.dispatcher_wakeup.clear()
            try:
                await asyncio.wait_for(self.ctx.dispatcher_wakeup.wait(), timeout=self.settings.dispatcher_poll_seconds)
            except TimeoutError:
                pass

    async def process_due(self, limit: int = 50) -> int:
        now = utcnow()
        async with self.ctx.db.session() as session:
            ids = (
                await session.execute(
                    select(AlertDelivery.id)
                    .where(
                        AlertDelivery.status.in_(("pending", "retrying")),
                        or_(AlertDelivery.next_attempt_at.is_(None), AlertDelivery.next_attempt_at <= now),
                        or_(AlertDelivery.lease_until.is_(None), AlertDelivery.lease_until < now),
                    )
                    .order_by(AlertDelivery.next_attempt_at.asc().nulls_first(), AlertDelivery.created_at.asc())
                    .limit(limit)
                )
            ).scalars().all()
        if not ids:
            return 0
        results = await asyncio.gather(*(self._process_one(i) for i in ids), return_exceptions=True)
        for r in results:
            if isinstance(r, Exception):
                log.error("delivery processing failed", exc_info=r)
        return len(ids)

    async def _claim(self, delivery_id: uuid.UUID) -> bool:
        now = utcnow()
        async with self.ctx.db.session() as session:
            res = await session.execute(
                update(AlertDelivery)
                .where(
                    and_(
                        AlertDelivery.id == delivery_id,
                        AlertDelivery.status.in_(("pending", "retrying")),
                        or_(AlertDelivery.lease_until.is_(None), AlertDelivery.lease_until < now),
                    )
                )
                .values(lease_until=now + timedelta(seconds=LEASE_SECONDS))
            )
            await session.commit()
            return (res.rowcount or 0) == 1

    async def _process_one(self, delivery_id: uuid.UUID) -> None:
        if not await self._claim(delivery_id):
            return
        async with self.ctx.db.session() as session:
            d = await session.get(AlertDelivery, delivery_id)
            if d is None:
                return
            event = await session.get(Event, d.event_id)
            store = await session.get(Store, d.store_id)
            if event is None or store is None:
                d.status, d.last_error, d.lease_until = "failed", "event or store no longer exists", None
                await session.commit()
                return
            sender = self.senders.get(d.channel)
            if sender is None:
                d.status, d.last_error, d.lease_until = "failed", f"unknown channel {d.channel}", None
                await session.commit()
                return
            if not sender.configured():
                d.status, d.last_error, d.lease_until = "skipped", f"{d.channel} is not configured on the server", None
                await session.commit()
                return
            target = secrets.decrypt(d.target_enc) if d.target_enc else ""
            wait = self.limiter.allow(f"{d.channel}:{d.target_hash}")
            if wait > 0:
                d.next_attempt_at = utcnow() + timedelta(seconds=wait)
                d.lease_until = None
                await session.commit()
                return
            secret = None
            if d.channel_id is not None:
                ch = await session.get(NotificationChannel, d.channel_id)
                if ch is not None and ch.secret_enc:
                    secret = secrets.decrypt(ch.secret_enc)
            message = await build_message(self.ctx, session, d, event, store)
            try:
                result = await sender.send(message, target, secret)
            except Exception as exc:  # defensive: a sender bug must not kill the loop
                log.exception("sender %s crashed", d.channel)
                result = SendResult.transient(f"internal error: {exc.__class__.__name__}")
            self._apply_result(d, event, result)
            await session.commit()
            self._observe(d)

    def _apply_result(self, d: AlertDelivery, event: Event, result: SendResult) -> None:
        now = utcnow()
        d.attempts += 1
        d.lease_until = None
        if result.ok:
            d.status = "sent"
            d.sent_at = now
            d.last_error = None
            d.latency_ms = max(0, int((now - event.triggered_at).total_seconds() * 1000))
            return
        d.last_error = (result.error or "delivery failed")[:1000]
        if not result.retryable or d.attempts >= self.settings.alert_max_attempts:
            d.status = "failed"
            d.next_attempt_at = None
            return
        delay = result.retry_after if result.retry_after is not None else backoff_seconds(d.attempts)
        d.status = "retrying"
        d.next_attempt_at = now + timedelta(seconds=min(float(delay), MAX_BACKOFF_SECONDS * 2))

    def _observe(self, d: AlertDelivery) -> None:
        try:
            from app.metrics import ALERT_DELIVERIES, ALERT_LATENCY

            ALERT_DELIVERIES.labels(channel=d.channel, status=d.status).inc()
            if d.status == "sent" and d.latency_ms is not None:
                ALERT_LATENCY.labels(channel=d.channel).observe(d.latency_ms / 1000.0)
        except Exception:  # pragma: no cover - metrics are best effort
            pass

    async def send_test(self, channel: str, target: str, secret: str | None, locale: str) -> SendResult:
        sender = self.senders.get(channel)
        if sender is None:
            return SendResult.permanent(f"unknown channel {channel}")
        if not sender.configured():
            return SendResult.permanent(f"{channel} is not configured on the server")
        title = "Tes notifikasi CCTV" if locale == "id" else "CCTV notification test"
        line = "Saluran ini berfungsi." if locale == "id" else "This channel works."
        msg = AlertMessage(
            event_id="test",
            kind="test",
            locale=locale,
            title=title,
            lines=[line],
            severity="low",
            store_name="-",
            local_time="",
            link=self.settings.public_web_url,
            payload={"test": True},
        )
        return await sender.send(msg, target, secret)


async def build_message(ctx: AppContext, session: AsyncSession, d: AlertDelivery, event: Event, store: Store) -> AlertMessage:
    loc = d.locale if d.locale in ("id", "en") else "id"
    camera = await session.get(Camera, event.camera_id) if event.camera_id else None
    zone = await session.get(Zone, event.zone_id) if event.zone_id else None
    rule = await session.get(Rule, event.rule_id) if event.rule_id else None
    spec = rule_to_spec(rule) if rule is not None else None
    place = (zone.name if zone else None) or (camera.name if camera else None) or store.name
    title = event_title(
        ev_type=event.type,
        value=event.value,
        peak_value=event.peak_value,
        started_at=event.started_at,
        triggered_at=event.triggered_at,
        ended_at=event.ended_at,
        duration_seconds=event.duration_seconds,
        place=place,
        locale=loc,
    )
    if d.kind == "resolved":
        title = ("Selesai: " if loc == "id" else "Resolved: ") + title
    when = event.ended_at if d.kind == "resolved" and event.ended_at else event.triggered_at
    clock = local_clock(when, store.timezone)
    sev = SEVERITY_LABELS[loc].get(event.severity, event.severity)
    lines = [f"{store.name} · {clock} · {sev}"]
    if camera is not None:
        lines.append(("Kamera: " if loc == "id" else "Camera: ") + camera.name)
    if spec is not None:
        lines.append(describe_rule(spec, loc))
    if d.kind == "resolved":
        dur = event_duration(event.started_at, event.triggered_at, event.ended_at, event.duration_seconds)
        lines.append(("Durasi: " if loc == "id" else "Duration: ") + format_duration(dur, loc))
    link = f"{ctx.settings.public_web_url.rstrip('/')}/events/{event.id}"
    payload = {
        "id": str(event.id),
        "store_id": str(event.store_id),
        "store_name": store.name,
        "camera_id": str(event.camera_id) if event.camera_id else None,
        "zone_id": str(event.zone_id) if event.zone_id else None,
        "rule_id": str(event.rule_id) if event.rule_id else None,
        "type": event.type,
        "severity": event.severity,
        "status": event.status,
        "subject": event.subject,
        "subject_role": event.subject_role,
        "started_at": event.started_at.isoformat(),
        "triggered_at": event.triggered_at.isoformat(),
        "ended_at": event.ended_at.isoformat() if event.ended_at else None,
        "duration_seconds": event.duration_seconds,
        "confidence": event.confidence,
        "value": event.value,
        "threshold": event.threshold,
    }
    return AlertMessage(
        event_id=str(event.id),
        kind=d.kind,
        locale=loc,
        title=title,
        lines=lines,
        severity=event.severity,
        store_name=store.name,
        local_time=clock,
        link=link,
        payload=payload,
    )
