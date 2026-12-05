"""Infrastructure endpoints: health with the build version, liveness, readiness and Prometheus metrics."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app import __version__
from app.errors import error_body, request_id_of
from app.messages import SERVICE_UNAVAILABLE, error_message

router = APIRouter(tags=["infra"])

STATUS_OK = "ok"
STATUS_READY = "ready"
NATS_DISABLED = "disabled"


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness plus the version of this build (root ``package.json``, else ``APP_VERSION``)."""
    return {"status": STATUS_OK, "version": __version__}


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": STATUS_OK}


@router.get("/readyz")
async def readyz(request: Request) -> Response:
    ctx = request.app.state.ctx
    checks: dict[str, Any] = {
        "database": await ctx.db.ping(),
        "storage": await ctx.storage.ping(),
        "analytics": await ctx.analytics.ping(),
    }
    nats_configured = bool(ctx.settings.nats_url)
    checks["nats"] = ctx.bus.connected if nats_configured else NATS_DISABLED
    ready = bool(checks["database"] and checks["storage"] and checks["analytics"])
    # NATS is optional for serving the API (edge commands degrade to 503), so it does not
    # make the pod unready.
    if not ready:
        body = error_body(SERVICE_UNAVAILABLE, error_message(SERVICE_UNAVAILABLE), checks, request_id_of(request))
        return JSONResponse(body, status_code=503)
    return JSONResponse({"status": STATUS_READY, "checks": checks})


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
