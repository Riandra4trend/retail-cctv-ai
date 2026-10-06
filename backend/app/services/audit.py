"""Audit log helper (CV-FR-101): every clip view, export, live view and configuration change."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, utcnow

if TYPE_CHECKING:
    from app.auth.principal import Principal

# Known actions (free-form strings are accepted, but these are what the UI filters on).
ACTIONS = (
    "clip.view",
    "snapshot.view",
    "snapshot.live",
    "clip.export",
    "live.view",
    "rule.create",
    "rule.update",
    "rule.delete",
    "zone.create",
    "zone.update",
    "zone.delete",
    "zone_template.create",
    "zone_template.apply",
    "zone_template.delete",
    "camera.create",
    "camera.update",
    "camera.delete",
    "calibration.update",
    "privacy_masks.update",
    "user.create",
    "user.update",
    "assignments.update",
    "retention.update",
    "org.update",
    "dataset.export",
    "event.transition",
    "track.label",
    "store.create",
    "store.update",
    "store.delete",
    "edge_device.create",
    "edge_device.rotate_token",
    "edge_device.delete",
    "channel.create",
    "channel.update",
    "channel.delete",
    "shift.create",
    "shift.update",
    "shift.delete",
)


def client_ip(request: Request | None) -> str | None:
    if request is None:
        return None
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def record(
    session: AsyncSession,
    *,
    principal: Principal | None,
    action: str,
    resource_type: str,
    resource_id: object | None = None,
    store_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    request: Request | None = None,
    org_id: uuid.UUID | None = None,
) -> AuditLog:
    """Add an audit row to the session (committed together with the caller's change)."""
    entry = AuditLog(
        id=uuid.uuid4(),
        org_id=org_id or (principal.org_id if principal else None),
        at=utcnow(),
        user_id=principal.user.id if principal else None,
        user_email=principal.user.email if principal else None,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        store_id=store_id,
        ip=client_ip(request),
        user_agent=(request.headers.get("user-agent", "")[:512] or None) if request else None,
        details=details or {},
    )
    session.add(entry)
    return entry
