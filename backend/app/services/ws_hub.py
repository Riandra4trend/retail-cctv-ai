"""Realtime fan-out for ``WS /api/v1/ws``.

Producers (ingest, workflow, health jobs) call :meth:`RealtimeHub.publish`. With NATS available
the message goes through core NATS ``cctv.app.events`` so every API replica (and the worker)
reaches its own WebSocket clients; without NATS it is delivered in-process. Dashboards are
computed by each replica for its own subscribers every 5 seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.subjects import APP_EVENTS_SUBJECT

from app.auth.permissions import Perm
from app.auth.principal import Principal

from .bus import BusError, BusMessage

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.context import AppContext

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

DASHBOARD_INTERVAL_SECONDS = 5.0
_QUEUE_LIMIT = 200


@dataclass(eq=False)
class WSClient:
    websocket: WebSocket
    principal: Principal
    locale: str
    expires_at: float | None = None
    subscribed: set[uuid.UUID] = field(default_factory=set)
    queue: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=_QUEUE_LIMIT))
    dropped: int = 0

    @property
    def user_id(self) -> uuid.UUID:
        return self.principal.user.id

    def can(self, perm: Perm, store_id: uuid.UUID) -> bool:
        return self.principal.can(perm, store_id)

    def subscribe(self, store_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        allowed = [s for s in store_ids if s in self.principal.store_permissions]
        self.subscribed = set(allowed)
        return allowed

    def enqueue(self, text: str) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:  # pragma: no cover
                pass
        self.queue.put_nowait(text)

    def wants(self, msg: dict[str, Any]) -> bool:
        kind = msg.get("type")
        if kind == "notification":
            return str(self.user_id) == str(msg.get("user_id"))
        store_raw = msg.get("store_id")
        if store_raw is None:
            return False
        store_id = uuid.UUID(str(store_raw))
        if store_id not in self.subscribed:
            return False
        if kind == "event":
            return self.can(Perm.EVENTS_VIEW, store_id)
        if kind == "dashboard":
            return self.can(Perm.EVENTS_VIEW, store_id) or self.can(Perm.REPORTS_CUSTOMER, store_id)
        if kind == "camera_status":
            return True
        return False

    def render(self, msg: dict[str, Any]) -> str:
        kind = msg["type"]
        if kind == "notification":
            return json.dumps({"type": "notification", "data": msg["data"]}, ensure_ascii=False)
        if kind == "event":
            by_locale = msg.get("data_by_locale") or {}
            data = by_locale.get(self.locale) or by_locale.get("id") or msg.get("data")
            return json.dumps({"type": "event", "data": data}, ensure_ascii=False)
        if kind == "dashboard":
            return json.dumps({"type": "dashboard", "store_id": msg["store_id"], "data": msg["data"]}, ensure_ascii=False)
        return json.dumps({"type": kind, "data": msg["data"]}, ensure_ascii=False)


class RealtimeHub:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.clients: set[WSClient] = set()
        self._dashboard_task: asyncio.Task[None] | None = None
        self._started = False
        self.local_only = False

    async def start(self, *, dashboards: bool = True) -> None:
        if self._started:
            return
        self._started = True
        await self.ctx.bus.subscribe(APP_EVENTS_SUBJECT, self._on_bus_message)
        if dashboards:
            self._dashboard_task = asyncio.create_task(self._dashboard_loop(), name="ws-dashboards")

    async def stop(self) -> None:
        if self._dashboard_task:
            self._dashboard_task.cancel()
            try:
                await self._dashboard_task
            except (asyncio.CancelledError, Exception):
                pass
        self._started = False

    # ------------------------------------------------------------------ clients
    def register(self, client: WSClient) -> None:
        self.clients.add(client)

    def unregister(self, client: WSClient) -> None:
        self.clients.discard(client)

    # ------------------------------------------------------------------ publishing
    async def publish(self, msg: dict[str, Any]) -> None:
        if self.ctx.bus.connected and not self.local_only:
            try:
                await self.ctx.bus.publish(APP_EVENTS_SUBJECT, json.dumps(msg, ensure_ascii=False, default=str).encode("utf-8"))
                return
            except BusError:
                log.debug("app event publish failed; delivering locally")
        self.deliver(msg)

    async def _on_bus_message(self, bm: BusMessage) -> None:
        try:
            msg = json.loads(bm.data)
        except ValueError:
            return
        self.deliver(msg)

    def deliver(self, msg: dict[str, Any]) -> int:
        n = 0
        for client in list(self.clients):
            try:
                if client.wants(msg):
                    client.enqueue(client.render(msg))
                    n += 1
            except Exception:
                log.exception("failed to queue realtime message")
        return n

    # ------------------------------------------------------------------ dashboards
    def dashboard_stores(self) -> set[uuid.UUID]:
        out: set[uuid.UUID] = set()
        for c in self.clients:
            for sid in c.subscribed:
                if c.can(Perm.EVENTS_VIEW, sid) or c.can(Perm.REPORTS_CUSTOMER, sid):
                    out.add(sid)
        return out

    async def push_dashboards_once(self) -> int:
        from .dashboard import build_dashboard

        stores = self.dashboard_stores()
        if not stores:
            return 0
        from app.schemas.analytics import StoreDashboard

        sent = 0
        async with self.ctx.db.session() as session:
            for sid in stores:
                try:
                    data = await build_dashboard(self.ctx, session, sid)
                except Exception:
                    _throttled_logger.exception("dashboard for a store failed", key=f"dashboard:{sid}", extra={"store_id": str(sid)})
                    continue
                if data is None:
                    continue
                payload = StoreDashboard.model_validate(data).model_dump(mode="json")
                sent += self.deliver({"type": "dashboard", "store_id": str(sid), "data": payload})
        return sent

    async def _dashboard_loop(self) -> None:
        while True:
            started = time.monotonic()
            try:
                await self.push_dashboards_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                _throttled_logger.exception("dashboard push failed")
            await asyncio.sleep(max(0.5, DASHBOARD_INTERVAL_SECONDS - (time.monotonic() - started)))


# ---------------------------------------------------------------------- message builders
def event_message(store_id: uuid.UUID, data_by_locale: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"type": "event", "store_id": str(store_id), "data_by_locale": data_by_locale}


def notification_message(user_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "notification", "user_id": str(user_id), "data": data}


def camera_status_message(store_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "camera_status", "store_id": str(store_id), "data": data}
