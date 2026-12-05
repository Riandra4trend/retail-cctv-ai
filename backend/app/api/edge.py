"""Edge-facing endpoints authenticated by the device token (docs/api.md section 12)."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, File, Form, Header, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from cctv_contracts.config import EdgeConfig
from cctv_contracts.messages import EventMessage, IngestRejection, IngestResult, parse_message

from app.errors import BadRequest, Forbidden, PayloadTooLarge, ValidationFailed, validation_failed_from
from app.messages import EVENT_PART_NOT_JSON, MEDIA_UPLOAD_REJECTED, STORE_FORBIDDEN
from app.models import Event, utcnow
from app.schemas.events import MediaStatusOut
from app.services.edge_config import build_edge_config, etag_matches
from app.services.ingest import IngestContext, IngestEffects, IngestRejected, IngestService, parse_item
from app.services.storage import StorageError, event_media_key

from .deps import CtxDep, EdgeAuthDep, SessionDep
from .org import _read_limited

log = logging.getLogger(__name__)
router = APIRouter(prefix="/edge", tags=["edge"])

MAX_BATCH = 500
MAX_INGEST_BYTES = 32 * 1024 * 1024
EVENT_PART_LOC = ("body", "event")


@router.get("/config", response_model=EdgeConfig, responses={304: {"description": "Not modified"}})
async def edge_config(edge: EdgeAuthDep, session: SessionDep, if_none_match: str | None = Header(default=None)) -> Response:
    config = await build_edge_config(session, edge.store)
    etag = f'"{config.version}"'
    edge.device.last_config_fetch_at = utcnow()
    await session.commit()
    if etag_matches(if_none_match, config.version):
        return Response(status_code=304, headers={"ETag": etag})
    return JSONResponse(config.model_dump(mode="json"), headers={"ETag": etag, "Cache-Control": "no-cache"})


@router.post(
    "/ingest",
    response_model=IngestResult,
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/IngestBatch"}}}, "required": True}},
)
async def ingest(request: Request, edge: EdgeAuthDep, ctx: CtxDep, session: SessionDep) -> dict[str, Any]:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_INGEST_BYTES:
        raise PayloadTooLarge(f"ingest batches are limited to {MAX_INGEST_BYTES // (1024 * 1024)} MB")
    body = await request.body()
    if len(body) > MAX_INGEST_BYTES:
        raise PayloadTooLarge(f"ingest batches are limited to {MAX_INGEST_BYTES // (1024 * 1024)} MB")
    try:
        doc = json.loads(body)
    except ValueError as exc:
        raise BadRequest("the request body must be JSON") from exc
    messages = doc.get("messages") if isinstance(doc, dict) else None
    if not isinstance(messages, list):
        raise ValidationFailed("messages must be a list", details=[{"loc": ["body", "messages"], "msg": "field required"}])
    if len(messages) > MAX_BATCH:
        raise PayloadTooLarge(f"at most {MAX_BATCH} messages per batch")
    service = IngestService(ctx)
    effects = IngestEffects()
    ictx = IngestContext(transport="http", device=edge.device)
    result = IngestResult()
    for index, raw in enumerate(messages):
        msg_id = None
        if isinstance(raw, dict):
            try:
                msg_id = uuid.UUID(str(raw.get("msg_id")))
            except (ValueError, TypeError):
                msg_id = None
        try:
            msg = parse_item(raw)
            outcome = await service.process(session, msg, ictx, effects)
        except IngestRejected as exc:
            result.rejected.append(IngestRejection(index=index, msg_id=msg_id, error=str(exc)))
            await service.record_failure(
                session,
                transport="http",
                error=str(exc),
                payload=json.dumps(raw, default=str)[:65536],
                store_id=edge.store.id,
                kind=raw.get("kind") if isinstance(raw, dict) else None,
                msg_id=str(msg_id) if msg_id else None,
            )
            _count("http", raw.get("kind") if isinstance(raw, dict) else "unknown", "rejected")
            continue
        if outcome == "duplicate":
            result.duplicates += 1
        else:
            result.accepted += 1
        _count("http", msg.kind, outcome)
    await session.commit()
    await service.after_commit(session, effects)
    return result.model_dump(mode="json")


def _count(transport: str, kind: str, outcome: str) -> None:
    try:
        from app.metrics import INGEST_MESSAGES

        INGEST_MESSAGES.labels(transport=transport, kind=str(kind), outcome=outcome).inc()
    except Exception:  # pragma: no cover
        pass


@router.post("/events/{event_id}/media", response_model=MediaStatusOut)
async def upload_media(
    event_id: uuid.UUID,
    edge: EdgeAuthDep,
    ctx: CtxDep,
    session: SessionDep,
    event: str = Form(..., description="JSON EventMessage"),
    clip: UploadFile | None = File(None),
    snapshot: UploadFile | None = File(None),
) -> dict[str, Any]:
    try:
        msg = parse_message(event)
    except ValidationError as exc:
        raise validation_failed_from(exc, EVENT_PART_LOC) from exc
    except (ValueError, TypeError) as exc:
        raise ValidationFailed(EVENT_PART_NOT_JSON, details=[{"loc": list(EVENT_PART_LOC), "msg": EVENT_PART_NOT_JSON}]) from exc
    if not isinstance(msg, EventMessage):
        raise BadRequest("the event part must be an EventMessage")
    if msg.event.event_id != event_id:
        raise BadRequest("event_id in the path does not match the event message")
    if msg.store_id != edge.store.id:
        raise Forbidden("the event belongs to another store", code="store_forbidden")
    clip_data = await _read_limited(clip, ctx.settings.max_clip_bytes) if clip is not None else None
    snap_data = await _read_limited(snapshot, ctx.settings.max_snapshot_bytes) if snapshot is not None else None
    if snap_data is not None and snap_data and not snap_data.startswith(b"\xff\xd8"):
        raise BadRequest("snapshot must be a JPEG image")
    service = IngestService(ctx)
    effects = IngestEffects()
    try:
        await service.upsert_event(session, edge.store, msg, effects, device_id=msg.device_id)
    except IngestRejected as exc:
        log.warning("media upload rejected: %s", exc, extra={"event_id": str(event_id), "device_id": edge.device.device_id})
        raise Forbidden(MEDIA_UPLOAD_REJECTED, code=STORE_FORBIDDEN) from exc
    ev = await session.get(Event, event_id)
    assert ev is not None
    when = ev.triggered_at
    changed = False
    for kind, data, ctype in (("clip", clip_data, "video/mp4"), ("snapshot", snap_data, "image/jpeg")):
        if data is None:
            continue
        if not data:
            continue
        if ev.media_expired_at is not None:
            continue
        key = event_media_key(ev.store_id, ev.id, kind, when)
        try:
            await ctx.storage.put(key, data, ctype)
        except StorageError:
            log.warning("upload of %s for event %s failed", kind, ev.id, exc_info=True)
            setattr(ev, f"{kind}_status", "failed")
            changed = True
            continue
        setattr(ev, f"{kind}_key", key)
        setattr(ev, f"{kind}_size", len(data))
        setattr(ev, f"{kind}_status", "ready")
        changed = True
    if changed:
        ev.updated_at = utcnow()
        effects.add_event(ev)
    await session.commit()
    await service.after_commit(session, effects)
    return {"clip_status": ev.clip_status, "snapshot_status": ev.snapshot_status}

