"""Store dashboard, realtime WebSocket and live-view WebSocket (docs/api.md section 8)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.auth.permissions import Perm
from app.auth.principal import Principal, build_principal
from app.auth.provisioning import resolve_user
from app.context import AppContext
from app.errors import AppError, NotFound, Unauthenticated
from app.messages import (
    FORBIDDEN,
    INVALID_JSON,
    NOT_FOUND,
    STORE_FORBIDDEN,
    UNKNOWN_MESSAGE_TYPE,
    WS_MESSAGES,
)
from app.models import Camera
from app.schemas.analytics import StoreDashboard
from app.services import audit
from app.services.dashboard import build_dashboard
from app.services.live import LiveViewer
from app.services.ws_hub import WSClient

from .deps import CtxDep, PrincipalDep, SessionDep, load_store, parse_locale

log = logging.getLogger(__name__)
router = APIRouter(tags=["realtime"])

WS_UNAUTHORIZED = 4401
WS_FORBIDDEN = 4403
WS_NOT_FOUND = 4404


def ws_error(code: str) -> str:
    """The one WebSocket error shape: ``{"type": "error", "code", "message"}``."""
    return json.dumps({"type": "error", "code": code, "message": WS_MESSAGES[code]})


@router.get("/stores/{store_id}/dashboard", response_model=StoreDashboard)
async def dashboard(store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    await load_store(session, principal, store_id, Perm.EVENTS_VIEW, Perm.REPORTS_CUSTOMER)
    data = await build_dashboard(ctx, session, store_id)
    if data is None:
        raise NotFound("store not found")
    return data


async def _ws_principal(websocket: WebSocket, ctx: AppContext) -> tuple[Principal, float | None] | None:
    """Authenticate a WebSocket via ``?token=``; closes the socket (4401/4403) on failure."""
    token = websocket.query_params.get("token")
    try:
        if not token:
            raise Unauthenticated()
        claims = await ctx.verifier.verify(token)
        async with ctx.db.session() as session:
            user = await resolve_user(session, claims, ctx.settings)
            principal = await build_principal(session, user)
    except AppError as exc:
        await websocket.close(code=WS_UNAUTHORIZED if exc.status_code == 401 else WS_FORBIDDEN, reason=exc.code)
        return None
    exp = claims.raw.get("exp")
    return principal, float(exp) if exp else None


@router.websocket("/ws")
async def realtime_ws(websocket: WebSocket) -> None:
    ctx: AppContext = websocket.app.state.ctx
    await websocket.accept()
    auth = await _ws_principal(websocket, ctx)
    if auth is None:
        return
    principal, exp = auth
    locale = websocket.query_params.get("locale") or principal.user.locale or parse_locale(websocket.headers.get("accept-language"))
    client = WSClient(websocket=websocket, principal=principal, locale="en" if str(locale).startswith("en") else "id", expires_at=exp)
    ctx.hub.register(client)
    _gauge(ctx)
    sender = asyncio.create_task(_ws_sender(client), name="ws-sender")
    try:
        while True:
            timeout = 30.0
            if client.expires_at is not None:
                timeout = max(0.1, min(timeout, client.expires_at - time.time()))
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except TimeoutError:
                if client.expires_at is not None and time.time() >= client.expires_at:
                    await websocket.close(code=WS_UNAUTHORIZED, reason="token_expired")
                    break
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                client.enqueue(ws_error(INVALID_JSON))
                continue
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "ping":
                client.enqueue(json.dumps({"type": "pong"}))
            elif kind == "subscribe":
                ids: list[uuid.UUID] = []
                for raw_id in msg.get("store_ids") or []:
                    try:
                        ids.append(uuid.UUID(str(raw_id)))
                    except ValueError:
                        continue
                allowed = client.subscribe(ids)
                client.enqueue(json.dumps({"type": "subscribed", "store_ids": [str(s) for s in allowed]}))
                await _initial_dashboards(ctx, client, allowed)
            else:
                client.enqueue(ws_error(UNKNOWN_MESSAGE_TYPE))
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("realtime websocket failed")
    finally:
        ctx.hub.unregister(client)
        _gauge(ctx)
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sender


async def _initial_dashboards(ctx: AppContext, client: WSClient, store_ids: list[uuid.UUID]) -> None:
    targets = [s for s in store_ids if client.can(Perm.EVENTS_VIEW, s) or client.can(Perm.REPORTS_CUSTOMER, s)]
    if not targets:
        return
    async with ctx.db.session() as session:
        for sid in targets:
            try:
                data = await build_dashboard(ctx, session, sid)
            except Exception:
                log.exception("initial dashboard failed")
                continue
            if data is not None:
                payload = StoreDashboard.model_validate(data).model_dump(mode="json")
                client.enqueue(json.dumps({"type": "dashboard", "store_id": str(sid), "data": payload}, ensure_ascii=False))


async def _ws_sender(client: WSClient) -> None:
    while True:
        text = await client.queue.get()
        await client.websocket.send_text(text)


def _gauge(ctx: AppContext) -> None:
    try:
        from app.metrics import WS_CLIENTS

        WS_CLIENTS.set(len(ctx.hub.clients))
    except Exception:  # pragma: no cover
        pass


# ------------------------------------------------------------------ live view
@router.websocket("/live/{camera_id}")
async def live_ws(websocket: WebSocket, camera_id: uuid.UUID) -> None:
    ctx: AppContext = websocket.app.state.ctx
    await websocket.accept()
    auth = await _ws_principal(websocket, ctx)
    if auth is None:
        return
    principal, exp = auth
    async with ctx.db.session() as session:
        cam = await session.get(Camera, camera_id)
        if cam is None or cam.deleted_at is not None:
            await websocket.send_text(ws_error(NOT_FOUND))
            await websocket.close(code=WS_NOT_FOUND, reason=NOT_FOUND)
            return
        if not principal.can(Perm.LIVE_VIEW, cam.store_id):
            reason = STORE_FORBIDDEN if cam.store_id not in principal.store_permissions else FORBIDDEN
            await websocket.send_text(ws_error(reason))
            await websocket.close(code=WS_FORBIDDEN, reason=reason)
            return
        store_id = cam.store_id
        audit.record(
            session,
            principal=principal,
            action="live.view",
            resource_type="camera",
            resource_id=cam.id,
            store_id=store_id,
            details={"user_agent": websocket.headers.get("user-agent", "")[:200]},
            org_id=principal.org_id,
        )
        await session.commit()
    viewer = LiveViewer(camera_id=camera_id)
    await ctx.live.join(store_id, camera_id, viewer)  # pushes the current state ("connecting" first)
    sender = asyncio.create_task(_live_sender(websocket, viewer), name=f"live-sender-{camera_id}")
    try:
        while True:
            timeout = 30.0
            if exp is not None:
                timeout = max(0.1, min(timeout, exp - time.time()))
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except TimeoutError:
                if exp is not None and time.time() >= exp:
                    await websocket.close(code=WS_UNAUTHORIZED, reason="token_expired")
                    break
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("type") == "settings":
                fps = msg.get("fps")
                width = msg.get("width")
                await ctx.live.update_settings(
                    viewer,
                    float(fps) if isinstance(fps, (int, float)) else None,
                    int(width) if isinstance(width, (int, float)) else None,
                )
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("live websocket failed")
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sender
        await ctx.live.leave(viewer)


async def _live_sender(websocket: WebSocket, viewer: LiveViewer) -> None:
    while True:
        await viewer.signal.wait()
        statuses, frame = viewer.take()
        for text in statuses:
            await websocket.send_text(text)
        if frame is not None:
            await websocket.send_bytes(frame)
            viewer.frames_sent += 1
