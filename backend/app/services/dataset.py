"""Labeled dataset for retraining (CV-FR-85, CV-FR-21 corrections) and zip exports."""

from __future__ import annotations

import io
import json
import logging
import uuid
import zipfile
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import escape, quoteattr

from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.commands import CommandType, LabelCorrectionPayload

from app.errors import EdgeError, EdgeTimeout, EdgeUnavailable
from app.models import DatasetItem, Event, ExportFile, Store, utcnow

from .storage import ObjectNotFound, StorageError

if TYPE_CHECKING:
    from app.auth.principal import Principal
    from app.context import AppContext

log = logging.getLogger(__name__)

EXPORT_TTL = timedelta(days=1)


async def _copy_media(ctx: AppContext, src: str | None, item_id: uuid.UUID, org_id: uuid.UUID, name: str) -> str | None:
    if not src:
        return None
    dst = f"dataset/{org_id}/{item_id}/{name}"
    try:
        await ctx.storage.copy(src, dst)
        return dst
    except (StorageError, ObjectNotFound, Exception):
        log.warning("could not copy %s into the dataset; referencing the original", src, exc_info=True)
        return src


def event_annotation(event: Event) -> dict[str, Any]:
    return {
        "event_id": str(event.id),
        "type": event.type,
        "subject": event.subject,
        "subject_role": event.subject_role,
        "track_id": event.track_id,
        "camera_id": str(event.camera_id) if event.camera_id else None,
        "zone_id": str(event.zone_id) if event.zone_id else None,
        "bbox": event.bbox,
        "confidence": event.confidence,
        "started_at": event.started_at.isoformat(),
        "triggered_at": event.triggered_at.isoformat(),
        "ended_at": event.ended_at.isoformat() if event.ended_at else None,
        "value": event.value,
        "threshold": event.threshold,
        "attributes": event.attributes or {},
    }


async def from_false_positive(ctx: AppContext, session: AsyncSession, event: Event, principal: Principal, reason: str | None) -> DatasetItem:
    item_id = uuid.uuid4()
    item = DatasetItem(
        id=item_id,
        org_id=event.org_id,
        source="false_positive",
        event_id=event.id,
        store_id=event.store_id,
        camera_id=event.camera_id,
        track_id=event.track_id,
        label=f"false_positive:{event.type}",
        notes=reason,
        status="pending",
        clip_key=await _copy_media(ctx, event.clip_key, item_id, event.org_id, "clip.mp4"),
        snapshot_key=await _copy_media(ctx, event.snapshot_key, item_id, event.org_id, "snapshot.jpg"),
        annotation=event_annotation(event),
        created_at=utcnow(),
        created_by=principal.user.email,
    )
    session.add(item)
    return item


async def from_label_correction(
    ctx: AppContext,
    session: AsyncSession,
    *,
    store: Store,
    camera_id: uuid.UUID,
    track_id: str,
    role: str,
    event: Event | None,
    principal: Principal,
) -> tuple[DatasetItem, bool]:
    applied = False
    try:
        reply = await ctx.commands.send(
            store.id,
            CommandType.LABEL_CORRECTION,
            LabelCorrectionPayload(camera_id=camera_id, track_id=track_id, role=role).model_dump(mode="json"),  # type: ignore[arg-type]
            timeout=5.0,
        )
        applied = reply.ok
    except (EdgeUnavailable, EdgeTimeout, EdgeError) as exc:
        log.info("label correction not applied on the edge (%s); stored for retraining only", exc.code)
    item_id = uuid.uuid4()
    annotation: dict[str, Any] = {"track_id": track_id, "camera_id": str(camera_id), "corrected_role": role}
    if event is not None:
        annotation["event"] = event_annotation(event)
    item = DatasetItem(
        id=item_id,
        org_id=store.org_id,
        source="role_correction",
        event_id=event.id if event else None,
        store_id=store.id,
        camera_id=camera_id,
        track_id=track_id,
        label=f"role:{role}",
        notes=None,
        status="pending",
        clip_key=await _copy_media(ctx, event.clip_key, item_id, store.org_id, "clip.mp4") if event else None,
        snapshot_key=await _copy_media(ctx, event.snapshot_key, item_id, store.org_id, "snapshot.jpg") if event else None,
        annotation=annotation,
        created_at=utcnow(),
        created_by=principal.user.email,
    )
    session.add(item)
    return item, applied


def item_view(item: DatasetItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "source": item.source,
        "event_id": item.event_id,
        "store_id": item.store_id,
        "camera_id": item.camera_id,
        "label": item.label,
        "notes": item.notes,
        "status": item.status,
        "has_clip": bool(item.clip_key),
        "has_snapshot": bool(item.snapshot_key),
        "created_at": item.created_at,
        "created_by": item.created_by,
        "exported_at": item.exported_at,
    }


async def _read(ctx: AppContext, key: str | None) -> bytes | None:
    if not key:
        return None
    try:
        return await ctx.storage.get(key)
    except (ObjectNotFound, StorageError, Exception):
        log.warning("media %s missing during export", key)
        return None


def _image_size(data: bytes | None) -> tuple[int, int]:
    if not data:
        return (1280, 720)
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return (1280, 720)


def _pixel_box(bbox: list[float] | None, w: int, h: int) -> list[float] | None:
    if not bbox or len(bbox) != 4:
        return None
    x1, y1, x2, y2 = bbox
    return [round(x1 * w, 1), round(y1 * h, 1), round((x2 - x1) * w, 1), round((y2 - y1) * h, 1)]


def _cvat_xml(item: DatasetItem, label: str, width: int, height: int, bbox: list[float] | None) -> str:
    box = ""
    if bbox and len(bbox) == 4:
        x1, y1, x2, y2 = bbox[0] * width, bbox[1] * height, bbox[2] * width, bbox[3] * height
        box = (
            f'    <box frame="0" outside="0" occluded="0" keyframe="1" xtl="{x1:.2f}" ytl="{y1:.2f}" xbr="{x2:.2f}" ybr="{y2:.2f}" z_order="0"/>\n'
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<annotations>\n  <version>1.1</version>\n'
        f"  <meta><task><name>{escape(str(item.id))}</name><mode>interpolation</mode>"
        f"<original_size><width>{width}</width><height>{height}</height></original_size>"
        f"<labels><label><name>{escape(label)}</name></label></labels></task></meta>\n"
        f'  <track id="0" label={quoteattr(label)} source="manual">\n{box}  </track>\n</annotations>\n'
    )


async def build_dataset_zip(ctx: AppContext, items: list[DatasetItem], events: dict[uuid.UUID, Event], fmt: str) -> bytes:
    buf = io.BytesIO()
    categories: dict[str, int] = {}
    coco_images: list[dict[str, Any]] = []
    coco_annotations: list[dict[str, Any]] = []
    manifest: list[dict[str, Any]] = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, item in enumerate(items, start=1):
            base = f"items/{item.id}"
            clip = await _read(ctx, item.clip_key)
            snap = await _read(ctx, item.snapshot_key)
            if clip:
                zf.writestr(f"{base}/clip.mp4", clip, compress_type=zipfile.ZIP_STORED)
            if snap:
                zf.writestr(f"{base}/snapshot.jpg", snap, compress_type=zipfile.ZIP_STORED)
            ann = dict(item.annotation or {})
            ev = events.get(item.event_id) if item.event_id else None
            doc = {
                "item_id": str(item.id),
                "source": item.source,
                "label": item.label,
                "notes": item.notes,
                "store_id": str(item.store_id),
                "camera_id": str(item.camera_id) if item.camera_id else None,
                "track_id": item.track_id,
                "annotation": ann,
                "event": event_annotation(ev) if ev else ann.get("event"),
                "created_at": item.created_at.isoformat(),
            }
            zf.writestr(f"{base}/event.json", json.dumps(doc, ensure_ascii=False, indent=2, default=str))
            width, height = _image_size(snap)
            bbox = (ev.bbox if ev else None) or (ann.get("bbox") if isinstance(ann.get("bbox"), list) else None)
            cat_id = categories.setdefault(item.label, len(categories) + 1)
            if fmt == "cvat_video":
                zf.writestr(f"{base}/annotations.xml", _cvat_xml(item, item.label, width, height, bbox))
            elif snap:
                coco_images.append({"id": idx, "file_name": f"{base}/snapshot.jpg", "width": width, "height": height})
                box = _pixel_box(bbox, width, height)
                if box:
                    coco_annotations.append(
                        {"id": idx, "image_id": idx, "category_id": cat_id, "bbox": box, "area": round(box[2] * box[3], 1), "iscrowd": 0}
                    )
            manifest.append({"item_id": str(item.id), "label": item.label, "has_clip": bool(clip), "has_snapshot": bool(snap)})
        if fmt == "coco":
            coco = {
                "info": {"description": "CCTV retraining dataset", "date_created": utcnow().isoformat()},
                "images": coco_images,
                "annotations": coco_annotations,
                "categories": [{"id": i, "name": n} for n, i in categories.items()],
            }
            zf.writestr("annotations.json", json.dumps(coco, ensure_ascii=False, indent=2))
        zf.writestr("manifest.json", json.dumps({"format": fmt, "items": manifest}, ensure_ascii=False, indent=2))
    return buf.getvalue()


async def store_export(ctx: AppContext, session: AsyncSession, *, data: bytes, kind: str, org_id: uuid.UUID | None, created_by: str | None) -> tuple[str, datetime]:
    key = f"exports/{uuid.uuid4()}.zip"
    await ctx.storage.put(key, data, "application/zip")
    expires = utcnow() + EXPORT_TTL
    session.add(ExportFile(id=uuid.uuid4(), org_id=org_id, key=key, kind=kind, size=len(data), created_by=created_by, created_at=utcnow(), expires_at=expires))
    return key, expires
