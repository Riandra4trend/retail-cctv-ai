"""Role -> permission matrix (docs/api.md section 1, CV-FR-100)."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    AREA_MANAGER = "area_manager"
    STORE_MANAGER = "store_manager"
    HR_VIEWER = "hr_viewer"
    ANALYST = "analyst"
    ADMIN = "admin"


class ScopeType(StrEnum):
    ORG = "org"
    REGION = "region"
    STORE = "store"


class Perm(StrEnum):
    ORG_MANAGE = "org.manage"
    USERS_MANAGE = "users.manage"
    STORES_MANAGE = "stores.manage"
    CAMERAS_MANAGE = "cameras.manage"
    ZONES_MANAGE = "zones.manage"
    SHIFTS_MANAGE = "shifts.manage"
    RULES_MANAGE = "rules.manage"
    NOTIFICATIONS_MANAGE = "notifications.manage"
    LIVE_VIEW = "live.view"
    EVENTS_VIEW = "events.view"
    EVENTS_MANAGE = "events.manage"
    CLIPS_VIEW = "clips.view"
    CLIPS_EXPORT = "clips.export"
    REPORTS_WORKFORCE = "reports.workforce"
    REPORTS_WORKFORCE_INDIVIDUAL = "reports.workforce_individual"
    REPORTS_CUSTOMER = "reports.customer"
    REPORTS_COMPARISON = "reports.comparison"
    AI_CHAT = "ai.chat"
    AUDIT_VIEW = "audit.view"
    RETENTION_MANAGE = "retention.manage"
    HEALTH_VIEW = "health.view"
    DATASET_MANAGE = "dataset.manage"


P = Perm

ROLE_PERMISSIONS: dict[Role, frozenset[Perm]] = {
    Role.OWNER: frozenset(Perm),
    Role.AREA_MANAGER: frozenset(
        {
            P.SHIFTS_MANAGE,
            P.RULES_MANAGE,
            P.NOTIFICATIONS_MANAGE,
            P.LIVE_VIEW,
            P.EVENTS_VIEW,
            P.EVENTS_MANAGE,
            P.CLIPS_VIEW,
            P.CLIPS_EXPORT,
            P.REPORTS_WORKFORCE,
            P.REPORTS_CUSTOMER,
            P.REPORTS_COMPARISON,
            P.AI_CHAT,
            P.HEALTH_VIEW,
        }
    ),
    Role.STORE_MANAGER: frozenset(
        {
            P.ZONES_MANAGE,
            P.SHIFTS_MANAGE,
            P.RULES_MANAGE,
            P.NOTIFICATIONS_MANAGE,
            P.LIVE_VIEW,
            P.EVENTS_VIEW,
            P.EVENTS_MANAGE,
            P.CLIPS_VIEW,
            P.CLIPS_EXPORT,
            P.REPORTS_WORKFORCE,
            P.REPORTS_CUSTOMER,
            P.AI_CHAT,
            P.HEALTH_VIEW,
        }
    ),
    Role.HR_VIEWER: frozenset({P.REPORTS_WORKFORCE, P.REPORTS_WORKFORCE_INDIVIDUAL}),
    Role.ANALYST: frozenset({P.EVENTS_VIEW, P.REPORTS_CUSTOMER, P.REPORTS_COMPARISON, P.AI_CHAT, P.DATASET_MANAGE}),
    Role.ADMIN: frozenset(
        {
            P.USERS_MANAGE,
            P.STORES_MANAGE,
            P.CAMERAS_MANAGE,
            P.ZONES_MANAGE,
            P.RULES_MANAGE,
            P.NOTIFICATIONS_MANAGE,
            P.LIVE_VIEW,
            P.EVENTS_VIEW,
            P.AUDIT_VIEW,
            P.HEALTH_VIEW,
            P.DATASET_MANAGE,
        }
    ),
}


def role_permissions(role: str) -> frozenset[Perm]:
    try:
        return ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return frozenset()


def sorted_perms(perms: set[Perm] | frozenset[Perm] | set[str]) -> list[str]:
    order = {p.value: i for i, p in enumerate(Perm)}
    return sorted({str(p) for p in perms}, key=lambda p: order.get(p, 999))
