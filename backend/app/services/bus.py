"""NATS connection wrapper.

NATS is optional for the API: when it is down the API keeps serving and edge commands answer
503 ``edge_unavailable``. The client keeps retrying in the background and re-applies the
registered subscriptions after every (re)connect.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from cctv_contracts.log_throttle import ThrottledLogger

from app.logging import redact_url

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)


class BusError(Exception):
    pass


class BusUnavailable(BusError):
    """Not connected, or nobody is listening on the subject."""


class BusTimeout(BusError):
    pass


@dataclass
class BusMessage:
    subject: str
    data: bytes
    headers: dict[str, str] = field(default_factory=dict)
    reply: str | None = None


Handler = Callable[[BusMessage], Awaitable[None]]


class Subscription:
    """Handle returned by :meth:`Bus.subscribe`; subscriptions made while disconnected are
    applied on the next connect."""

    def __init__(self, bus: Any, subject: str, handler: Handler, queue: str | None) -> None:
        self.bus = bus
        self.subject = subject
        self.handler = handler
        self.queue = queue
        self.native: Any = None
        self.active = True

    async def unsubscribe(self) -> None:
        self.active = False
        await self.bus._unsubscribe(self)


class Bus(Protocol):
    @property
    def connected(self) -> bool: ...

    async def start(self) -> None: ...
    async def close(self) -> None: ...
    async def publish(self, subject: str, data: bytes, headers: dict[str, str] | None = None) -> None: ...
    async def request(self, subject: str, data: bytes, timeout: float) -> bytes: ...
    async def subscribe(self, subject: str, handler: Handler, queue: str | None = None) -> Subscription: ...


class NullBus:
    """Used when ``CCTV_NATS_URL`` is not configured."""

    connected = False

    async def start(self) -> None:
        log.info("NATS disabled (CCTV_NATS_URL not set); edge commands will answer 503")

    async def close(self) -> None:
        return None

    async def publish(self, subject: str, data: bytes, headers: dict[str, str] | None = None) -> None:
        raise BusUnavailable("NATS is not configured")

    async def request(self, subject: str, data: bytes, timeout: float) -> bytes:
        raise BusUnavailable("NATS is not configured")

    async def subscribe(self, subject: str, handler: Handler, queue: str | None = None) -> Subscription:
        return Subscription(self, subject, handler, queue)

    async def _unsubscribe(self, sub: Subscription) -> None:
        return None


class NatsBus:
    def __init__(
        self,
        url: str,
        *,
        name: str = "cctv-backend",
        user: str | None = None,
        password: str | None = None,
        token: str | None = None,
        connect_timeout: float = 3.0,
    ) -> None:
        self.url = url
        self.safe_url = redact_url(url)
        self.name = name
        self._auth: dict[str, Any] = {}
        if user:
            self._auth["user"] = user
            self._auth["password"] = password or ""
        if token:
            self._auth["token"] = token
        self.connect_timeout = connect_timeout
        self.nc: Any = None
        self._subs: list[Subscription] = []
        self._connector: asyncio.Task[None] | None = None
        self._closing = False
        self.on_connect: list[Callable[[], Awaitable[None]]] = []

    @property
    def connected(self) -> bool:
        return bool(self.nc is not None and self.nc.is_connected)

    async def start(self) -> None:
        try:
            await self._connect()
        except Exception as exc:
            log.warning(
                "NATS connection failed; retrying in the background",
                extra={"nats_url": self.safe_url, "error": exc.__class__.__name__},
            )
            self._connector = asyncio.create_task(self._connect_loop(), name="nats-connect")

    async def _connect_loop(self) -> None:
        delay = 1.0
        while not self._closing and not self.connected:
            await asyncio.sleep(delay)
            try:
                await self._connect()
                return
            except Exception as exc:
                _throttled_logger.warning(
                    "NATS reconnect attempt failed",
                    extra={"nats_url": self.safe_url, "error": exc.__class__.__name__, "retry_seconds": delay},
                )
                delay = min(delay * 2, 30.0)

    async def _connect(self) -> None:
        import nats

        async def _reconnected() -> None:
            log.info("NATS reconnected")
            await self._run_on_connect()

        async def _disconnected() -> None:
            if not self._closing:
                log.warning("NATS disconnected")

        async def _error(exc: Exception) -> None:
            log.debug("NATS error: %s", exc)

        self.nc = await nats.connect(
            servers=[self.url],
            name=self.name,
            connect_timeout=self.connect_timeout,
            max_reconnect_attempts=-1,
            reconnect_time_wait=2,
            allow_reconnect=True,
            reconnected_cb=_reconnected,
            disconnected_cb=_disconnected,
            error_cb=_error,
            **self._auth,
        )
        log.info("connected to NATS", extra={"nats_url": self.safe_url})
        for sub in list(self._subs):
            if sub.active and sub.native is None:
                await self._do_subscribe(sub)
        await self._run_on_connect()

    async def _run_on_connect(self) -> None:
        for cb in list(self.on_connect):
            try:
                await cb()
            except Exception:
                log.exception("NATS on-connect callback failed")

    async def close(self) -> None:
        self._closing = True
        if self._connector:
            self._connector.cancel()
        if self.nc is not None:
            try:
                await self.nc.drain()
            except Exception:
                log.debug("NATS drain failed; closing the connection", exc_info=True)
                try:
                    await self.nc.close()
                except Exception:
                    log.debug("NATS close failed", exc_info=True)

    async def publish(self, subject: str, data: bytes, headers: dict[str, str] | None = None) -> None:
        if not self.connected:
            raise BusUnavailable("NATS is not connected")
        await self.nc.publish(subject, data, headers=headers)

    async def request(self, subject: str, data: bytes, timeout: float) -> bytes:
        if not self.connected:
            raise BusUnavailable("NATS is not connected")
        from nats.errors import NoRespondersError, TimeoutError as NatsTimeout

        try:
            msg = await self.nc.request(subject, data, timeout=timeout)
        except NoRespondersError as exc:
            raise BusUnavailable("no edge is listening") from exc
        except (NatsTimeout, asyncio.TimeoutError) as exc:
            raise BusTimeout("edge did not reply in time") from exc
        return bytes(msg.data)

    async def _do_subscribe(self, sub: Subscription) -> None:
        handler = sub.handler

        async def _cb(msg: Any) -> None:
            try:
                await handler(
                    BusMessage(
                        subject=msg.subject,
                        data=bytes(msg.data),
                        headers=dict(msg.headers or {}),
                        reply=msg.reply or None,
                    )
                )
            except Exception:
                log.exception("handler for %s failed", msg.subject)

        sub.native = await self.nc.subscribe(sub.subject, queue=sub.queue or "", cb=_cb)

    async def subscribe(self, subject: str, handler: Handler, queue: str | None = None) -> Subscription:
        sub = Subscription(self, subject, handler, queue)
        self._subs.append(sub)
        if self.connected:
            await self._do_subscribe(sub)
        return sub

    async def _unsubscribe(self, sub: Subscription) -> None:
        if sub in self._subs:
            self._subs.remove(sub)
        if sub.native is not None:
            try:
                await sub.native.unsubscribe()
            except Exception:
                log.debug("unsubscribe from %s failed", sub.subject, exc_info=True)
            sub.native = None
