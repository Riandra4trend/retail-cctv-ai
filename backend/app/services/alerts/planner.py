"""Create alert deliveries and in-app notifications when an event is first seen / resolved."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.rules import RuleAction, describe_rule

from app.auth.permissions import Perm, role_permissions
from app.models import AlertDelivery, Event, Notification, NotificationChannel, Organization, RoleAssignment, Rule, Store, User, utcnow
from app.services import secrets
from app.services.event_text import event_title, notification_body
from app.services.rule_store import rule_to_spec

if TYPE_CHECKING:
    from app.config import Settings

log = logging.getLogger(__name__)


@dataclass
class AlertPlan:
    deliveries: list[AlertDelivery] = field(default_factory=list)
    notifications: list[Notification] = field(default_factory=list)


def channel_configured(channel: str, settings: Settings) -> bool:
    if channel == "telegram":
        return settings.telegram_bot_token is not None and bool(settings.telegram_bot_token.get_secret_value())
    if channel == "whatsapp":
        return settings.whatsapp_token is not None and bool(settings.whatsapp_phone_number_id)
    if channel == "email":
        return bool(settings.smtp_host)
    return True  # in_app, webhook


async def event_recipients(session: AsyncSession, store: Store) -> list[User]:
    """Active users holding ``events.view`` on the store (org, region or store scope)."""
    scope_conds = [
        and_(RoleAssignment.scope_type == "org", RoleAssignment.scope_id == store.org_id),
        and_(RoleAssignment.scope_type == "store", RoleAssignment.scope_id == store.id),
    ]
    if store.region_id is not None:
        scope_conds.append(and_(RoleAssignment.scope_type == "region", RoleAssignment.scope_id == store.region_id))
    rows = (
        await session.execute(
            select(User, RoleAssignment.role)
            .join(RoleAssignment, RoleAssignment.user_id == User.id)
            .where(User.org_id == store.org_id, User.is_active.is_(True), or_(*scope_conds))
        )
    ).all()
    users: dict[uuid.UUID, User] = {}
    for user, role in rows:
        if Perm.EVENTS_VIEW in role_permissions(role):
            users[user.id] = user
    return list(users.values())


def _names(event: Event, store: Store, camera_name: str | None, zone_name: str | None) -> str:
    return zone_name or camera_name or store.name


async def plan_alerts(
    session: AsyncSession,
    settings: Settings,
    *,
    event: Event,
    store: Store,
    kind: str,
    camera_name: str | None = None,
    zone_name: str | None = None,
) -> AlertPlan:
    """Deliveries per rule action (rule missing -> in-app only) and in-app notifications."""
    plan = AlertPlan()
    now = utcnow()
    rule = await session.get(Rule, event.rule_id) if event.rule_id else None
    if rule is not None and rule.deleted_at is not None:
        rule = None
    spec = rule_to_spec(rule) if rule is not None else None
    actions: list[RuleAction] = list(spec.actions) if spec else [RuleAction(channel="in_app")]
    if kind == "resolved":
        actions = [a for a in actions if a.notify_on_resolve]
    if not actions:
        return plan
    org = await session.get(Organization, store.org_id)
    org_locale = (org.default_locale if org else "id") or "id"
    place = _names(event, store, camera_name, zone_name)
    latency_ms = max(0, int((now - event.triggered_at).total_seconds() * 1000))
    seen: set[tuple[str, str]] = set()

    def add_delivery(channel: str, target: str | None, channel_id: uuid.UUID | None, status: str, error: str | None = None) -> None:
        th = secrets.target_hash(target)
        if (channel, th) in seen:
            return
        seen.add((channel, th))
        d = AlertDelivery(
            id=uuid.uuid4(),
            event_id=event.id,
            store_id=event.store_id,
            kind=kind,
            channel=channel,
            channel_id=channel_id,
            target_enc=secrets.encrypt(target, settings) if target else None,
            target_masked=secrets.mask_target(channel, target),
            target_hash=th,
            status=status,
            attempts=1 if status == "sent" else 0,
            last_error=error,
            next_attempt_at=now if status == "pending" else None,
            sent_at=now if status == "sent" else None,
            latency_ms=latency_ms if status == "sent" else None,
            locale=org_locale,
            created_at=now,
            updated_at=now,
        )
        session.add(d)
        plan.deliveries.append(d)

    for action in actions:
        channel = action.channel.value
        if channel == "in_app":
            recipients = await event_recipients(session, store)
            for user in recipients:
                loc = user.locale if user.locale in ("id", "en") else org_locale
                title = event_title(
                    ev_type=event.type,
                    value=event.value,
                    peak_value=event.peak_value,
                    started_at=event.started_at,
                    triggered_at=event.triggered_at,
                    ended_at=event.ended_at,
                    duration_seconds=event.duration_seconds,
                    place=place,
                    locale=loc,
                )
                body = notification_body(
                    store_name=store.name,
                    when=event.triggered_at if kind == "opened" else (event.ended_at or now),
                    tz=store.timezone,
                    rule_text=describe_rule(spec, loc) if spec else None,
                    severity=event.severity,
                    locale=loc,
                    resolved=kind == "resolved",
                )
                n = Notification(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    org_id=store.org_id,
                    event_id=event.id,
                    store_id=store.id,
                    kind="event" if kind == "opened" else "resolved",
                    title=title,
                    body=body,
                    severity=event.severity,
                    created_at=now,
                )
                session.add(n)
                plan.notifications.append(n)
            add_delivery("in_app", None, None, "sent")
            continue
        if not channel_configured(channel, settings):
            add_delivery(channel, action.target, None, "skipped", f"{channel} is not configured on the server")
            continue
        if action.target:
            add_delivery(channel, action.target, None, "pending")
            continue
        defaults = await default_channels(session, store, channel)
        if not defaults:
            add_delivery(channel, None, None, "skipped", "no default recipients configured for this channel")
            continue
        for ch in defaults:
            try:
                target = secrets.decrypt(ch.target_enc, settings)
            except ValueError:
                log.error("notification channel %s cannot be decrypted", ch.id)
                continue
            add_delivery(channel, target, ch.id, "pending")
    return plan


async def default_channels(session: AsyncSession, store: Store, channel: str) -> list[NotificationChannel]:
    """Store-level recipients for the channel, else organization-wide ones."""
    rows = (
        await session.execute(
            select(NotificationChannel).where(
                NotificationChannel.org_id == store.org_id,
                NotificationChannel.channel == channel,
                NotificationChannel.enabled.is_(True),
                or_(NotificationChannel.store_id == store.id, NotificationChannel.store_id.is_(None)),
            )
        )
    ).scalars().all()
    store_level = [c for c in rows if c.store_id == store.id]
    return store_level or [c for c in rows if c.store_id is None]


def plan_summary(plan: AlertPlan) -> dict[str, Any]:
    return {
        "deliveries": [(d.channel, d.status) for d in plan.deliveries],
        "notifications": len(plan.notifications),
    }
