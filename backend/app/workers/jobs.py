"""Scheduled jobs: stale edge detection, summaries, retention and export cleanup."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.models import Camera, EdgeDevice, utcnow
from app.services.realtime import push_camera_status

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)


async def mark_stale_edges(ctx: AppContext) -> int:
    """Edge offline when not seen for ``edge_offline_after_seconds`` (90 s): its store's cameras
    become ``offline`` and a ``camera_status`` realtime message is pushed once."""
    now = utcnow()
    threshold = now - timedelta(seconds=ctx.settings.edge_offline_after_seconds)
    changed: list[Camera] = []
    async with ctx.db.session() as session:
        stale = (
            await session.execute(
                select(EdgeDevice).where(
                    EdgeDevice.revoked_at.is_(None),
                    EdgeDevice.last_seen_at.is_not(None),
                    EdgeDevice.last_seen_at < threshold,
                    EdgeDevice.offline_marked_at.is_(None),
                )
            )
        ).scalars().all()
        for device in stale:
            device.offline_marked_at = now
            others_online = (
                await session.execute(
                    select(EdgeDevice.id).where(
                        EdgeDevice.store_id == device.store_id,
                        EdgeDevice.id != device.id,
                        EdgeDevice.revoked_at.is_(None),
                        EdgeDevice.last_seen_at >= threshold,
                    )
                )
            ).first()
            if others_online:
                continue
            cams = (
                await session.execute(
                    select(Camera).where(
                        Camera.store_id == device.store_id,
                        Camera.deleted_at.is_(None),
                        Camera.enabled.is_(True),
                        Camera.status.in_(("online", "degraded", "unknown")),
                    )
                )
            ).scalars().all()
            for cam in cams:
                cam.status = "offline"
                changed.append(cam)
            log.warning("edge device %s (store %s) is offline; %d camera(s) marked offline", device.device_id, device.store_id, len(cams))
        await session.commit()
    if changed:
        await push_camera_status(ctx, changed)
    return len(changed)


async def run_summaries(ctx: AppContext) -> int:
    from app.llm.summaries import run_due_summaries

    return await run_due_summaries(ctx)


async def run_retention(ctx: AppContext) -> dict[str, object]:
    from app.services.retention import run_retention as _run

    return await _run(ctx)


async def cleanup_exports(ctx: AppContext) -> int:
    from app.services.retention import purge_exports

    async with ctx.db.session() as session:
        return await purge_exports(ctx, session, utcnow())
