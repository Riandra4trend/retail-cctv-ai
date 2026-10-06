"""Helpers that turn ORM changes into realtime messages (after the DB commit)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Camera, Event, Notification

from .views import camera_view, event_name_maps, event_view
from .ws_hub import camera_status_message, event_message, notification_message

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)


def notification_payload(n: Notification) -> dict[str, object]:
    from app.schemas.events import NotificationOut

    return NotificationOut.model_validate(
        {
            "id": n.id,
            "event_id": n.event_id,
            "store_id": n.store_id,
            "title": n.title,
            "body": n.body,
            "severity": n.severity,
            "created_at": n.created_at,
            "read_at": n.read_at,
        }
    ).model_dump(mode="json")


async def push_events(ctx: AppContext, session: AsyncSession, events: Sequence[Event]) -> None:
    if not events:
        return
    from app.schemas.events import EventOut

    try:
        maps = await event_name_maps(session, events)
        for e in events:
            by_locale = {
                loc: EventOut.model_validate(event_view(e, maps, loc)).model_dump(mode="json") for loc in ("id", "en")
            }
            await ctx.hub.publish(event_message(e.store_id, by_locale))
    except Exception:
        log.exception("realtime event push failed")


async def push_notifications(ctx: AppContext, notifications: Sequence[Notification]) -> None:
    for n in notifications:
        try:
            await ctx.hub.publish(notification_message(n.user_id, notification_payload(n)))
        except Exception:
            log.exception("realtime notification push failed")


async def push_camera_status(ctx: AppContext, cameras: Sequence[Camera]) -> None:
    for c in cameras:
        view = camera_view(c)
        data = {
            "camera_id": str(c.id),
            "store_id": str(c.store_id),
            "status": view["status"],
            "health_flags": view["health_flags"],
            "last_frame_at": c.last_frame_at.isoformat().replace("+00:00", "Z") if c.last_frame_at else None,
        }
        try:
            await ctx.hub.publish(camera_status_message(c.store_id, data))
        except Exception:
            log.exception("realtime camera status push failed")
