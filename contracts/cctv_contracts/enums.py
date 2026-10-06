"""Enumerations shared by the edge agent, the backend and (through the API) the web app."""

from __future__ import annotations

from enum import StrEnum


class ZoneType(StrEnum):
    """Zone types (CV-FR-11). ``break_room`` and ``device`` support phone exemptions (CV-FR-42)."""

    WORK = "work"
    COUNTER = "counter"
    QUEUE = "queue"
    SEATING = "seating"
    ENTRANCE_LINE = "entrance_line"
    STAFF_ONLY = "staff_only"
    RESTRICTED = "restricted"
    BREAK_ROOM = "break_room"
    DEVICE = "device"

    @property
    def is_line(self) -> bool:
        return self is ZoneType.ENTRANCE_LINE


class PersonRole(StrEnum):
    EMPLOYEE = "employee"
    CUSTOMER = "customer"
    UNKNOWN = "unknown"


class LabelSource(StrEnum):
    """Where a track's employee/customer label came from (CV-FR-21)."""

    MODEL = "model"  # uniform classifier fused with the zone prior
    ZONE_PRIOR = "zone_prior"  # only zone evidence was available
    MANUAL = "manual"  # corrected by a manager; never overridden by the model


class ActivityState(StrEnum):
    """One state per track per second (CV-FR-30, CV-FR-70, CV-FR-71)."""

    WORKING = "working"
    WALKING = "walking"
    STANDING = "standing"
    SITTING = "sitting"
    IDLE = "idle"
    EATING = "eating"
    USING_PHONE = "using_phone"
    OUTSIDE_ZONE = "outside_zone"
    QUEUEING = "queueing"
    DRINKING = "drinking"
    CARRYING_FOOD = "carrying_food"
    CARRYING_DRINK = "carrying_drink"
    UNKNOWN = "unknown"


EMPLOYEE_STATES: frozenset[ActivityState] = frozenset(
    {
        ActivityState.WORKING,
        ActivityState.WALKING,
        ActivityState.STANDING,
        ActivityState.SITTING,
        ActivityState.IDLE,
        ActivityState.EATING,
        ActivityState.USING_PHONE,
        ActivityState.OUTSIDE_ZONE,
        ActivityState.UNKNOWN,
    }
)

CUSTOMER_STATES: frozenset[ActivityState] = frozenset(
    {
        ActivityState.WALKING,
        ActivityState.STANDING,
        ActivityState.SITTING,
        ActivityState.QUEUEING,
        ActivityState.EATING,
        ActivityState.DRINKING,
        ActivityState.CARRYING_FOOD,
        ActivityState.CARRYING_DRINK,
        ActivityState.USING_PHONE,
        ActivityState.UNKNOWN,
    }
)

# States that ship in the MVP (P0). The remaining states are P1 and are only emitted when the
# corresponding feature flag is enabled in ``EdgeSettings``.
P0_EMPLOYEE_STATES: frozenset[ActivityState] = frozenset(
    {
        ActivityState.WALKING,
        ActivityState.STANDING,
        ActivityState.SITTING,
        ActivityState.USING_PHONE,
        ActivityState.OUTSIDE_ZONE,
    }
)
P0_CUSTOMER_STATES: frozenset[ActivityState] = frozenset(
    {ActivityState.SITTING, ActivityState.STANDING, ActivityState.QUEUEING}
)


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


SEVERITY_RANK: dict[Severity, int] = {
    Severity.CRITICAL: 4,
    Severity.HIGH: 3,
    Severity.MEDIUM: 2,
    Severity.LOW: 1,
}


class EventStatus(StrEnum):
    """Event workflow (CV-FR-84): new -> acknowledged -> resolved | false_positive."""

    NEW = "new"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    FALSE_POSITIVE = "false_positive"


EVENT_STATUS_TRANSITIONS: dict[EventStatus, frozenset[EventStatus]] = {
    EventStatus.NEW: frozenset(
        {EventStatus.ACKNOWLEDGED, EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE}
    ),
    EventStatus.ACKNOWLEDGED: frozenset({EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE}),
    # Re-opening a closed event puts it back to "acknowledged" (it has already been seen).
    EventStatus.RESOLVED: frozenset({EventStatus.ACKNOWLEDGED}),
    EventStatus.FALSE_POSITIVE: frozenset({EventStatus.ACKNOWLEDGED}),
}


def can_transition(current: EventStatus, target: EventStatus) -> bool:
    return target in EVENT_STATUS_TRANSITIONS.get(current, frozenset())


class Direction(StrEnum):
    IN = "in"
    OUT = "out"


class CameraStatus(StrEnum):
    ONLINE = "online"
    DEGRADED = "degraded"  # frames arrive but fps is low or a health flag is raised
    OFFLINE = "offline"
    DISABLED = "disabled"
    UNKNOWN = "unknown"


class CameraHealthFlag(StrEnum):
    """Camera health conditions (CV-FR-05)."""

    BLOCKED = "blocked"  # lens covered / sprayed / pointed at a wall
    MOVED = "moved"  # scene drift relative to the reference frame
    LOW_LIGHT = "low_light"
    LOW_FPS = "low_fps"


class AlertChannel(StrEnum):
    IN_APP = "in_app"
    TELEGRAM = "telegram"
    WHATSAPP = "whatsapp"
    EMAIL = "email"
    WEBHOOK = "webhook"


class OccupancyMode(StrEnum):
    """How store occupancy is computed (CV-FR-51).

    * ``line_balance`` – entries minus exits since the daily reset (drifts over a day).
    * ``visible``      – people currently visible in non-overlapping coverage.
    * ``hybrid``       – max(line balance, visible); the balance is corrected upwards whenever
                          more people are visible than the balance claims.
    """

    LINE_BALANCE = "line_balance"
    VISIBLE = "visible"
    HYBRID = "hybrid"


class MediaStatus(StrEnum):
    NONE = "none"
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
