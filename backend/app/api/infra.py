"""Infrastructure endpoints: liveness, readiness and Prometheus metrics."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

router = APIRouter(tags=["infra"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> Response:
    ctx = request.app.state.ctx
    checks: dict[str, Any] = {
        "database": await ctx.db.ping(),
        "storage": await ctx.storage.ping(),
        "analytics": await ctx.analytics.ping(),
    }
    nats_configured = bool(ctx.settings.nats_url)
    checks["nats"] = ctx.bus.connected if nats_configured else "disabled"
    ready = bool(checks["database"] and checks["storage"] and checks["analytics"])
    # NATS is optional for serving the API (edge commands degrade to 503), so it does not
    # make the pod unready.
    body = {"status": "ready" if ready else "not_ready", "checks": checks}
    if not ready:
        return JSONResponse({"error": {"code": "service_unavailable", "message": "not ready", "details": checks}}, status_code=503)
    return JSONResponse(body)


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
