"""Uplink transports used by the forwarder.

:class:`NatsConnection` owns the single NATS connection of the box (JetStream ingest, commands,
live frames, ephemeral state). It reconnects forever and never crashes the agent when the server
or the ``CCTV_INGEST`` stream is not there yet.

:class:`NatsTransport` – durable messages are published to JetStream on
``cctv.ingest.<store>.<kind>`` with ``Nats-Msg-Id = msg_id`` (server-side de-duplication) and a 5 s
ack timeout; a missing stream, a timeout or a disconnected client means *retry later*. Ephemeral
state goes over core NATS. Media is always uploaded over HTTPS.

:class:`HttpTransport` – ``POST /api/v1/edge/ingest`` with batches of at most
:data:`HTTP_BATCH` messages (:class:`~cctv_contracts.messages.IngestBatch`). Accepted and duplicate
messages are successes; rejected indices are poison (dropped and logged). Other 4xx answers
(except 408/429) are never retried forever: a batch is split and each message retried alone, a
single message is poison. 401/403 pause delivery and surface an auth error. Media goes to
``POST /api/v1/edge/events/{event_id}/media`` as multipart (``event`` JSON, ``clip``,
``snapshot``); a 413 triggers one re-encode at lower quality, then the upload is failed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

import httpx
from cctv_contracts.messages import IngestResult
from cctv_contracts.subjects import MSG_ID_HEADER

from ..logging import mask_url
from ..media.clips import EncodedMedia, reencode_smaller
from .store import MediaFile, OutboxItem

log = logging.getLogger(__name__)

HTTP_BATCH = 100
JS_ACK_TIMEOUT = 5.0


class DeliveryStatus(Enum):
    OK = "ok"
    RETRY = "retry"  # transient: network, timeout, 5xx, 408/429, stream missing
    POISON = "poison"  # permanent: never deliverable as is
    AUTH = "auth"  # 401/403: pause and surface


@dataclass(slots=True)
class DeliveryResult:
    status: DeliveryStatus
    error: str | None = None
    server_failure: bool = False  # the server answered (counts towards the media retry cap)


OK = DeliveryResult(DeliveryStatus.OK)


class Transport(Protocol):
    name: str

    @property
    def connected(self) -> bool: ...

    async def start(self) -> None: ...

    async def close(self) -> None: ...

    async def publish(self, items: Sequence[OutboxItem]) -> list[DeliveryResult]: ...

    async def publish_ephemeral(self, subject: str, payload: bytes) -> bool: ...

    async def upload_media(self, item: OutboxItem) -> DeliveryResult: ...


# ---------------------------------------------------------------------------------------------
# NATS
# ---------------------------------------------------------------------------------------------


class NatsConnection:
    """Shared NATS client with background (re)connection."""

    def __init__(
        self,
        url: str,
        *,
        name: str = "edge-agent",
        user: str | None = None,
        password: str | None = None,
        token: str | None = None,
        creds: str | None = None,
    ) -> None:
        self.url = url
        self.name = name
        self._kw: dict[str, Any] = {}
        if user:
            self._kw["user"] = user
            self._kw["password"] = password or ""
        if token:
            self._kw["token"] = token
        if creds:
            self._kw["user_credentials"] = creds
        self.nc: Any = None
        self.js: Any = None
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._on_connect: list[Callable[[], Awaitable[None]]] = []
        self.last_error: str | None = None

    @property
    def connected(self) -> bool:
        return bool(self.nc is not None and self.nc.is_connected)

    def on_connect(self, cb: Callable[[], Awaitable[None]]) -> None:
        """Callback run after every (re)connect, e.g. to (re)subscribe to commands."""
        self._on_connect.append(cb)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._connect_loop(), name="nats-connect")

    async def wait_ready(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
            return True
        except TimeoutError:
            return False

    async def _connect_loop(self) -> None:
        import nats

        delay = 1.0
        while self.nc is None:
            try:
                self.nc = await nats.connect(
                    servers=[self.url],
                    name=self.name,
                    allow_reconnect=True,
                    max_reconnect_attempts=-1,
                    reconnect_time_wait=2,
                    connect_timeout=5,
                    error_cb=self._error_cb,
                    reconnected_cb=self._reconnected_cb,
                    disconnected_cb=self._disconnected_cb,
                    **self._kw,
                )
                self.js = self.nc.jetstream(timeout=JS_ACK_TIMEOUT)
                log.info("connected to NATS", extra={"url": mask_url(self.url)})
                self.last_error = None
                self._ready.set()
                await self._run_callbacks()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # NoServersError, auth errors, DNS failures ...
                self.last_error = str(exc)
                log.warning("NATS connect failed (%s); retrying in %.0f s", exc, delay, extra={"url": mask_url(self.url)})
                await asyncio.sleep(delay)
                delay = min(30.0, delay * 2)

    async def _run_callbacks(self) -> None:
        for cb in self._on_connect:
            try:
                await cb()
            except Exception:
                log.exception("NATS on-connect callback failed")

    async def _error_cb(self, exc: Exception) -> None:
        self.last_error = str(exc)
        log.debug("NATS error: %s", exc)

    async def _disconnected_cb(self) -> None:
        log.warning("NATS disconnected")

    async def _reconnected_cb(self) -> None:
        log.info("NATS reconnected")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        if self.nc is not None:
            try:
                await asyncio.wait_for(self.nc.drain(), 5.0)
            except Exception:
                log.debug("NATS drain failed; closing the connection", exc_info=True)
                with contextlib.suppress(Exception):
                    await self.nc.close()
            self.nc = None


def _classify_nats_error(exc: Exception) -> DeliveryResult:
    name = type(exc).__name__
    if name in ("MaxPayloadError", "BadSubjectError", "BadHeaderError"):
        return DeliveryResult(DeliveryStatus.POISON, f"{name}: {exc}")
    if name in ("AuthorizationError", "InvalidUserCredentialsError"):
        return DeliveryResult(DeliveryStatus.AUTH, f"{name}: {exc}")
    return DeliveryResult(DeliveryStatus.RETRY, f"{name}: {exc}")


class NatsTransport:
    name = "nats"

    def __init__(self, conn: NatsConnection, http: HttpTransport | None = None) -> None:
        self.conn = conn
        self.http = http
        self._warned_stream = False

    @property
    def connected(self) -> bool:
        return self.conn.connected

    async def start(self) -> None:
        await self.conn.start()

    async def close(self) -> None:
        if self.http is not None:
            await self.http.close()

    async def publish(self, items: Sequence[OutboxItem]) -> list[DeliveryResult]:
        if not self.connected or self.conn.js is None:
            return [DeliveryResult(DeliveryStatus.RETRY, "NATS not connected")] * len(items)
        out: list[DeliveryResult] = []
        for i, item in enumerate(items):
            try:
                await self.conn.js.publish(item.subject, item.payload, timeout=JS_ACK_TIMEOUT, headers={MSG_ID_HEADER: item.msg_id})
                out.append(OK)
            except Exception as exc:
                res = _classify_nats_error(exc)
                name = type(exc).__name__
                if ("NoStream" in name or "NoResponders" in name) and not self._warned_stream:
                    log.warning("JetStream stream for %s not available yet; will retry", item.subject)
                    self._warned_stream = True
                out.append(res)
                if res.status is DeliveryStatus.RETRY:
                    # The connection is likely unusable: retry the rest later as well.
                    out.extend([DeliveryResult(DeliveryStatus.RETRY, res.error)] * (len(items) - i - 1))
                    break
        else:
            self._warned_stream = False
        return out

    async def publish_ephemeral(self, subject: str, payload: bytes) -> bool:
        if not self.connected:
            return False
        try:
            await self.conn.nc.publish(subject, payload)
            return True
        except Exception as exc:
            log.debug("ephemeral publish failed: %s", exc)
            return False

    async def publish_live(self, subject: str, payload: bytes, headers: dict[str, str]) -> bool:
        if not self.connected:
            return False
        try:
            await self.conn.nc.publish(subject, payload, headers=headers)
            return True
        except Exception as exc:
            log.debug("live publish failed: %s", exc)
            return False

    async def upload_media(self, item: OutboxItem) -> DeliveryResult:
        if self.http is None:
            return DeliveryResult(DeliveryStatus.RETRY, "media upload needs EDGE_BACKEND_URL and EDGE_TOKEN")
        return await self.http.upload_media(item)


# ---------------------------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------------------------


class HttpTransport:
    name = "http"

    def __init__(
        self,
        base_url: str,
        token: str | None,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._own_client = client is None
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._headers = headers
        self._connected = True

    @property
    def connected(self) -> bool:
        return self._connected

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        if self._own_client:
            await self.client.aclose()

    @staticmethod
    def _status_result(resp: httpx.Response) -> DeliveryResult:
        code = resp.status_code
        text = resp.text[:300] if resp.content else ""
        if code in (401, 403):
            return DeliveryResult(DeliveryStatus.AUTH, f"HTTP {code}: {text}", True)
        if code in (408, 429) or code >= 500:
            return DeliveryResult(DeliveryStatus.RETRY, f"HTTP {code}: {text}", True)
        return DeliveryResult(DeliveryStatus.POISON, f"HTTP {code}: {text}", True)

    async def _post_ingest(self, items: Sequence[OutboxItem]) -> list[DeliveryResult]:
        body = b'{"messages":[' + b",".join(i.payload for i in items) + b"]}"
        try:
            resp = await self.client.post(
                f"{self.base_url}/api/v1/edge/ingest",
                content=body,
                headers={**self._headers, "Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            self._connected = False
            return [DeliveryResult(DeliveryStatus.RETRY, f"{type(exc).__name__}: {exc}")] * len(items)
        self._connected = True
        if resp.status_code < 300:
            try:
                result = IngestResult.model_validate(resp.json())
            except (ValueError, json.JSONDecodeError):
                return [OK] * len(items)  # 2xx without a parsable body: delivered
            out = [OK] * len(items)
            for rej in result.rejected:
                if 0 <= rej.index < len(items):
                    out[rej.index] = DeliveryResult(DeliveryStatus.POISON, f"rejected: {rej.error}", True)
            return out
        res = self._status_result(resp)
        if res.status is DeliveryStatus.POISON and len(items) > 1:
            # One bad message must not poison the whole batch: isolate it.
            out: list[DeliveryResult] = []
            for item in items:
                out.extend(await self._post_ingest([item]))
            return out
        return [res] * len(items)

    async def publish(self, items: Sequence[OutboxItem]) -> list[DeliveryResult]:
        out: list[DeliveryResult] = []
        for k in range(0, len(items), HTTP_BATCH):
            chunk = items[k : k + HTTP_BATCH]
            res = await self._post_ingest(chunk)
            out.extend(res)
            if any(r.status in (DeliveryStatus.RETRY, DeliveryStatus.AUTH) for r in res):
                rest = len(items) - len(out)
                out.extend([DeliveryResult(DeliveryStatus.RETRY, "previous batch failed")] * rest)
                break
        return out

    async def publish_ephemeral(self, subject: str, payload: bytes) -> bool:
        """Ephemeral messages ride inside an ingest batch (best effort, never retried)."""
        try:
            resp = await self.client.post(
                f"{self.base_url}/api/v1/edge/ingest",
                content=b'{"messages":[' + payload + b"]}",
                headers={**self._headers, "Content-Type": "application/json"},
            )
            self._connected = True
            return resp.status_code < 300
        except httpx.HTTPError:
            self._connected = False
            return False

    async def _upload(self, event_id: str, event_json: bytes, files: Sequence[MediaFile]) -> httpx.Response:
        parts: list[tuple[str, tuple[str | None, Any, str]]] = [("event", (None, event_json, "application/json"))]
        for f in files:
            # Media files are capped (a few MB): read them off the event loop and send from memory.
            data = await asyncio.to_thread(Path(f.path).read_bytes)
            parts.append((f.field, (Path(f.path).name, data, f.content_type)))
        return await self.client.post(
            f"{self.base_url}/api/v1/edge/events/{event_id}/media",
            files=parts,
            headers=self._headers,
        )

    async def upload_media(self, item: OutboxItem) -> DeliveryResult:
        event_id = item.ordering_key or ""
        files = [f for f in item.media if Path(f.path).exists()]
        missing = [f.field for f in item.media if not Path(f.path).exists()]
        if missing and not files:
            return DeliveryResult(DeliveryStatus.POISON, f"media file(s) missing: {', '.join(missing)}")
        try:
            resp = await self._upload(event_id, item.payload, files)
        except httpx.HTTPError as exc:
            self._connected = False
            return DeliveryResult(DeliveryStatus.RETRY, f"{type(exc).__name__}: {exc}")
        except OSError as exc:
            return DeliveryResult(DeliveryStatus.POISON, f"cannot read media: {exc}")
        self._connected = True
        if resp.status_code < 300:
            return OK
        if resp.status_code == 413:
            smaller: list[MediaFile] = []
            for f in files:
                media = EncodedMedia(Path(f.path), f.content_type, "", 1)
                small = await asyncio.to_thread(reencode_smaller, media)
                if small is None:
                    return DeliveryResult(DeliveryStatus.POISON, f"{f.field} too large and re-encoding failed", True)
                smaller.append(MediaFile(f.field, str(small.path), small.content_type))
            try:
                resp = await self._upload(event_id, item.payload, smaller)
            except httpx.HTTPError as exc:
                return DeliveryResult(DeliveryStatus.RETRY, f"{type(exc).__name__}: {exc}")
            finally:
                for f in smaller:
                    Path(f.path).unlink(missing_ok=True)
            if resp.status_code < 300:
                return OK
            if resp.status_code == 413:
                return DeliveryResult(DeliveryStatus.POISON, "media too large even after re-encoding", True)
        return self._status_result(resp)


class NullTransport:
    """No uplink configured: everything stays buffered in the outbox."""

    name = "none"

    @property
    def connected(self) -> bool:
        return False

    async def start(self) -> None:
        log.warning("no uplink configured (set EDGE_BACKEND_URL + EDGE_TOKEN or EDGE_NATS_URL); messages stay in the outbox")

    async def close(self) -> None:
        return None

    async def publish(self, items: Sequence[OutboxItem]) -> list[DeliveryResult]:
        return [DeliveryResult(DeliveryStatus.RETRY, "no uplink configured")] * len(items)

    async def publish_ephemeral(self, subject: str, payload: bytes) -> bool:
        return False

    async def upload_media(self, item: OutboxItem) -> DeliveryResult:
        return DeliveryResult(DeliveryStatus.RETRY, "no uplink configured")
