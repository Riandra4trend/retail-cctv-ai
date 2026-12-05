"""FastAPI application factory (``uvicorn app.main:app`` or ``create_app()``)."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi

from cctv_contracts.messages import IngestBatch, LiveStateMessage
from cctv_contracts.subjects import STATE_FILTER

from . import __version__
from .config import Settings, get_settings
from .context import AppContext, build_context
from .errors import install_error_handlers
from .logging import SERVICE_API, configure_logging
from .request_context import REQUEST_ID_HEADER, RequestContextMiddleware, route_template
from .services.bus import Bus, BusMessage

log = logging.getLogger(__name__)

INFRA_PATHS = ("/health", "/healthz", "/readyz", "/metrics")


def quiet_routes(prefix: str) -> frozenset[str]:
    """Probe and scrape routes, logged at debug level by the request middleware."""
    return frozenset((*INFRA_PATHS, *(f"{prefix}{path}" for path in INFRA_PATHS)))


async def _on_state(ctx: AppContext, msg: BusMessage) -> None:
    parts = msg.subject.split(".")
    if len(parts) != 4 or parts[3] != "live_state":
        return  # positions are consumed by PRD 2 services, not by the API
    try:
        state = LiveStateMessage.model_validate_json(msg.data)
    except Exception:
        log.debug("invalid live_state on %s", msg.subject)
        return
    if str(state.store_id) != parts[2]:
        log.warning("live_state store mismatch on %s", msg.subject)
        return
    ctx.live_state.put(state)


async def start_context(ctx: AppContext, *, run_workers: bool, dashboards: bool = True) -> None:
    s = ctx.settings
    if s.is_sqlite and s.db_auto_create:
        await ctx.db.create_all(include_analytics=s.analytics_backend == "sql")
    await ctx.storage.start()
    await ctx.analytics.start()
    await ctx.bus.start()

    async def state_handler(msg: BusMessage) -> None:
        await _on_state(ctx, msg)

    await ctx.bus.subscribe(STATE_FILTER, state_handler)
    await ctx.hub.start(dashboards=dashboards)
    if run_workers:
        from .workers.main import Worker

        worker = Worker(ctx)
        await worker.start()
        ctx.extras["worker"] = worker


async def stop_context(ctx: AppContext) -> None:
    worker = ctx.extras.pop("worker", None)
    if worker is not None:
        await worker.stop()
    dispatcher = ctx.extras.pop("dispatcher", None)
    if dispatcher is not None:
        await dispatcher.close()
    ctx.config_notifier.cancel_all()
    await ctx.hub.stop()
    await ctx.live.close()
    for task in list(ctx.background):
        task.cancel()
    await ctx.bus.close()
    await ctx.analytics.close()
    await ctx.storage.close()
    await ctx.verifier.close()
    await ctx.db.dispose()


def create_app(settings: Settings | None = None, *, bus: Bus | None = None, context: AppContext | None = None) -> FastAPI:
    settings = settings or get_settings()
    problems = settings.production_problems()
    if problems:
        raise RuntimeError("refusing to start: " + "; ".join(problems))
    configure_logging(settings, SERVICE_API)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ctx = context or await build_context(settings, bus=bus)
        app.state.ctx = ctx
        await start_context(ctx, run_workers=settings.run_workers_in_api)
        log.info(
            "API started",
            extra={"auth_mode": settings.auth_mode, "analytics": settings.analytics_backend, "workers_in_api": settings.run_workers_in_api},
        )
        try:
            yield
        finally:
            await stop_context(ctx)

    prefix = settings.api_prefix
    app = FastAPI(
        title="Retail CCTV AI - Cloud API",
        version=__version__,
        description="Store & Workforce Vision (PRD 1) backend. See docs/api.md for the binding contract.",
        lifespan=lifespan,
        openapi_url=f"{prefix}/openapi.json",
        docs_url=f"{prefix}/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    install_error_handlers(app)
    # Middleware added later wraps the earlier ones: CORS (outermost, so error responses carry CORS
    # headers too) -> metrics -> request context (request id, access line, 500 envelope) -> routes.
    app.add_middleware(RequestContextMiddleware, quiet_routes=quiet_routes(prefix))

    @app.middleware("http")
    async def _metrics(request: Request, call_next: Any) -> Response:
        started = time.perf_counter()
        response: Response = await call_next(request)
        path = route_template(request.scope)
        try:
            from .metrics import HTTP_LATENCY, HTTP_REQUESTS

            HTTP_REQUESTS.labels(method=request.method, route=path, status=str(response.status_code)).inc()
            HTTP_LATENCY.labels(method=request.method, route=path).observe(time.perf_counter() - started)
        except Exception:  # pragma: no cover
            log.debug("HTTP metrics update failed", exc_info=True)
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag", "Content-Range", "Content-Disposition", "Retry-After", REQUEST_ID_HEADER],
    )

    from .api import admin, analytics, auth, cameras, edge, events, health, infra, org, realtime, reports, rules, zones

    for module in (auth, org, cameras, zones, rules, events, realtime, analytics, reports, admin, health, edge):
        app.include_router(module.router, prefix=prefix)
    app.include_router(infra.router)
    app.include_router(infra.router, prefix=prefix, include_in_schema=False)

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        batch = IngestBatch.model_json_schema(ref_template="#/components/schemas/{model}")
        for name, sub in batch.pop("$defs", {}).items():
            components.setdefault(name, sub)
        components.setdefault("IngestBatch", batch)
        schema.setdefault("components", {})["securitySchemes"] = {
            "bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
            "edgeToken": {"type": "http", "scheme": "bearer", "description": "Edge device token (cctv_edge_...)"},
        }
        schema["security"] = [{"bearer": []}]
        # WebSocket routes are not part of OpenAPI; document them as an extension.
        schema["x-websockets"] = {
            f"{prefix}/ws": {
                "auth": "query parameter ?token=<access token>; optional ?locale=id|en",
                "client_messages": [{"type": "subscribe", "store_ids": ["<uuid>"]}, {"type": "ping"}],
                "server_messages": ["subscribed", "pong", "notification", "event", "dashboard", "camera_status", "error"],
                "server_error": {"type": "error", "code": "invalid_json|unknown_message_type", "message": "string"},
                "close_codes": {"4401": "unauthenticated / token expired", "4403": "forbidden"},
            },
            f"{prefix}/live/{{camera_id}}": {
                "auth": "query parameter ?token=<access token> (live.view on the camera's store)",
                "client_messages": [{"type": "settings", "fps": 5, "width": 960}],
                "server_text": {
                    "type": "status",
                    "state": "connecting|live|edge_offline|camera_offline|error",
                    "message": "string|null",
                    "code": "edge_unavailable|edge_timeout|edge_error|camera_offline|unknown_camera|live_limit|internal_error|null",
                },
                "server_error": {"type": "error", "code": "not_found|forbidden|store_forbidden", "message": "string", "sent": "before closing with 4404 / 4403"},
                "server_binary": "[uint32 big-endian N][N bytes UTF-8 JSON LiveFrameMeta][JPEG bytes]",
                "close_codes": {"4401": "unauthenticated / token expired", "4403": "forbidden", "4404": "camera not found"},
            },
        }
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """``uvicorn app.main:app`` builds the app lazily from environment settings (the Docker
    image uses ``uvicorn app.main:create_app --factory``)."""
    if name == "app":
        global _app
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
