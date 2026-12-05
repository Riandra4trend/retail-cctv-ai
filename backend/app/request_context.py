"""Request context: a correlation id per request, one access line per request, and the 500 envelope.

* The request id comes from ``X-Request-ID`` (a proxy or client may set it), else Cloudflare's
  ``cf-ray``, else a new one. It is bound to every log line written while the request is handled,
  stored as ``request.state.request_id``, returned in the ``X-Request-ID`` response header and
  included in every error envelope
* The access line logs the route template (never the raw path or query string, which can carry
  tokens), the status, the duration and the caller's user id or edge device id. Probe and metrics
  routes are logged at debug level so they do not drown the rest
* An exception nothing else handled is logged once, with its traceback, and answered with the
  ``internal_error`` envelope. It is not re-raised, so the server does not print a second, raw
  traceback
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import internal_error_body
from .logging import REQUEST_ID, REQUEST_ID_FIELD

log = logging.getLogger("app.access")

REQUEST_ID_HEADER = "X-Request-ID"
CF_RAY_HEADER = "cf-ray"
STATE_KEY = "state"
STATE_USER_ID = "user_id"
STATE_EDGE_DEVICE = "edge_device_id"
SCOPE_HTTP = "http"
SCOPE_WEBSOCKET = "websocket"
RESPONSE_START = "http.response.start"
UNMATCHED_ROUTE = "unmatched"
FASTAPI_SCOPE = "fastapi"
FASTAPI_ROUTE_CONTEXT = "effective_route_context"
SERVER_ERROR = 500
_INCOMING_ID = re.compile(r"[A-Za-z0-9._:\-]{1,128}")
_HEADER_NAMES = (REQUEST_ID_HEADER.lower().encode("latin-1"), CF_RAY_HEADER.encode("latin-1"))


def incoming_request_id(scope: Scope) -> str | None:
    headers = dict(scope.get("headers") or ())
    for name in _HEADER_NAMES:
        value = headers.get(name, b"").decode("latin-1").strip()
        if _INCOMING_ID.fullmatch(value):
            return value
    return None


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, quiet_routes: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.quiet_routes = quiet_routes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in (SCOPE_HTTP, SCOPE_WEBSOCKET):
            await self.app(scope, receive, send)
            return
        request_id = incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault(STATE_KEY, {})[REQUEST_ID_FIELD] = request_id
        token = REQUEST_ID.set(request_id)
        try:
            if scope["type"] == SCOPE_HTTP:
                await self._http(scope, receive, send, request_id)
            else:
                await self.app(scope, receive, send)
        finally:
            REQUEST_ID.reset(token)

    async def _http(self, scope: Scope, receive: Receive, send: Send, request_id: str) -> None:
        started = time.perf_counter()
        status = SERVER_ERROR
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == RESPONSE_START:
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            log.exception("unhandled error on %s %s", scope.get("method"), route_template(scope))
            if not response_started:
                await JSONResponse(internal_error_body(request_id), status_code=SERVER_ERROR)(scope, receive, send_with_id)
        finally:
            self._access_line(scope, status, started, request_id)

    def _access_line(self, scope: Scope, status: int, started: float, request_id: str) -> None:
        route = route_template(scope)
        state = scope.get(STATE_KEY) or {}
        fields: dict[str, Any] = {
            "method": scope.get("method"),
            "route": route,
            "status": status,
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 1),
            REQUEST_ID_FIELD: request_id,
        }
        if state.get(STATE_USER_ID):
            fields["user_id"] = state[STATE_USER_ID]
        if state.get(STATE_EDGE_DEVICE):
            fields["device_id"] = state[STATE_EDGE_DEVICE]
        level = logging.INFO
        if status >= SERVER_ERROR:
            level = logging.WARNING
        elif route in self.quiet_routes:
            level = logging.DEBUG
        log.log(level, "%s %s %s", fields["method"], route, status, extra=fields)


def route_template(scope: Scope) -> str:
    """The matched route with its router prefix (``/api/v1/stores/{store_id}``), never the raw path."""
    context = (scope.get(FASTAPI_SCOPE) or {}).get(FASTAPI_ROUTE_CONTEXT)
    route = scope.get("route")
    return getattr(context, "path_format", None) or getattr(route, "path_format", None) or getattr(route, "path", None) or UNMATCHED_ROUTE
