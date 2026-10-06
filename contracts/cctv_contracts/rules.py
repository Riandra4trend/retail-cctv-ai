"""Rule model (CV-FR-80/81): subject + metric + operator + threshold + duration + schedule +
scope + severity + cooldown + actions.

The backend validates and stores rules; the edge agent evaluates them in its real-time loop.
Both import this module so validation and comparison semantics can never drift apart.

Evaluation semantics (implemented by the edge rules engine)
----------------------------------------------------------
* Every evaluation tick (1 Hz) the engine computes the metric value for each subject instance in
  scope (a person track, a zone, the store or a camera) and evaluates
  ``compare(value, operator, threshold)``. An unknown value (``None``) is never a match.
* Outside the rule schedule the condition is false and timers reset.
* When the condition has held continuously for ``duration_seconds`` the rule fires once for that
  episode, unless the same (rule, subject) fired less than ``cooldown_seconds`` ago.
* Short false readings of at most ``grace_seconds`` do not break an episode (detection flicker).
* When an episode that fired ends, the event is closed with its end time and duration.
* The event type equals the metric key (e.g. ``phone_use``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import ActivityState, AlertChannel, Severity, ZoneType
from .schedule import TimeWindow


class RuleSubject(StrEnum):
    EMPLOYEE = "employee"
    CUSTOMER = "customer"
    PERSON = "person"  # any tracked person regardless of role
    ZONE = "zone"
    STORE = "store"
    CAMERA = "camera"


TRACK_SUBJECTS: frozenset[RuleSubject] = frozenset(
    {RuleSubject.EMPLOYEE, RuleSubject.CUSTOMER, RuleSubject.PERSON}
)


class RuleMetric(StrEnum):
    OUTSIDE_ASSIGNED_ZONE = "outside_assigned_zone"
    PHONE_USE = "phone_use"
    ACTIVITY_STATE = "activity_state"
    IN_ZONE = "in_zone"
    OCCUPANCY_COUNT = "occupancy_count"
    OCCUPANCY_PCT = "occupancy_pct"
    DENSITY = "density"
    QUEUE_LENGTH = "queue_length"
    QUEUE_WAIT_SECONDS = "queue_wait_seconds"
    STAFF_COUNT = "staff_count"
    CUSTOMER_COUNT = "customer_count"
    BOTTLENECK = "bottleneck"
    OUTSIDE_FOOD = "outside_food"
    CAMERA_OFFLINE = "camera_offline"
    CAMERA_BLOCKED = "camera_blocked"
    CAMERA_MOVED = "camera_moved"
    CAMERA_LOW_LIGHT = "camera_low_light"


class ValueType(StrEnum):
    BOOL = "bool"
    NUMBER = "number"
    ENUM = "enum"


class Operator(StrEnum):
    GT = ">"
    GTE = ">="
    LT = "<"
    LTE = "<="
    EQ = "=="
    NEQ = "!="
    IN = "in"


OPERATORS_BY_TYPE: dict[ValueType, tuple[Operator, ...]] = {
    ValueType.BOOL: (Operator.EQ, Operator.NEQ),
    ValueType.NUMBER: (
        Operator.GT,
        Operator.GTE,
        Operator.LT,
        Operator.LTE,
        Operator.EQ,
        Operator.NEQ,
    ),
    ValueType.ENUM: (Operator.EQ, Operator.NEQ, Operator.IN),
}


class ScheduleMode(StrEnum):
    ALWAYS = "always"
    OPENING_HOURS = "opening_hours"  # store opening hours
    SHIFT = "shift"  # employee subjects: while the track's assigned zone has an active shift
    CUSTOM = "custom"  # explicit weekly windows


@dataclass(frozen=True)
class MetricSpec:
    key: RuleMetric
    value_type: ValueType
    subjects: frozenset[RuleSubject]
    priority: str  # PRD priority of the capability: "P0", "P1" or "P2"
    label_en: str
    label_id: str
    description: str
    unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: tuple[str, ...] = ()
    requires_zone_scope: bool = False
    # When the subject is a zone, only zones of these types produce a value (empty = all).
    zone_types: frozenset[ZoneType] = frozenset()
    feature_flag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key.value,
            "value_type": self.value_type.value,
            "subjects": sorted(s.value for s in self.subjects),
            "priority": self.priority,
            "label_en": self.label_en,
            "label_id": self.label_id,
            "description": self.description,
            "unit": self.unit,
            "min_value": self.min_value,
            "max_value": self.max_value,
            "enum_values": list(self.enum_values),
            "operators": [o.value for o in OPERATORS_BY_TYPE[self.value_type]],
            "requires_zone_scope": self.requires_zone_scope,
            "zone_types": sorted(z.value for z in self.zone_types),
            "feature_flag": self.feature_flag,
        }


_ACTIVITY_VALUES = tuple(s.value for s in ActivityState if s is not ActivityState.UNKNOWN)
_PEOPLE = frozenset({RuleSubject.EMPLOYEE, RuleSubject.CUSTOMER, RuleSubject.PERSON})
_AREA = frozenset({RuleSubject.ZONE, RuleSubject.STORE})
_CAMERA = frozenset({RuleSubject.CAMERA})

METRICS: dict[RuleMetric, MetricSpec] = {
    m.key: m
    for m in (
        MetricSpec(
            RuleMetric.OUTSIDE_ASSIGNED_ZONE,
            ValueType.BOOL,
            frozenset({RuleSubject.EMPLOYEE}),
            "P0",
            "Outside assigned zone",
            "Di luar zona tugas",
            "Employee is outside the work zone they are assigned to. Assignment is inferred from "
            "where the employee works during an active shift for that zone.",
        ),
        MetricSpec(
            RuleMetric.PHONE_USE,
            ValueType.BOOL,
            _PEOPLE,
            "P0",
            "Using phone",
            "Menggunakan ponsel",
            "Phone in hand (phone near a wrist, head tilted towards it). Exempt zones and fixed "
            "devices (POS / order tablets) are ignored.",
        ),
        MetricSpec(
            RuleMetric.ACTIVITY_STATE,
            ValueType.ENUM,
            _PEOPLE,
            "P0",
            "Activity state",
            "Status aktivitas",
            "Smoothed activity state of the person (a state must persist 3 s before it changes).",
            enum_values=_ACTIVITY_VALUES,
        ),
        MetricSpec(
            RuleMetric.IN_ZONE,
            ValueType.BOOL,
            _PEOPLE,
            "P0",
            "Inside zone",
            "Berada di zona",
            "Person is inside one of the zones in the rule scope (e.g. a customer in a "
            "staff-only or restricted zone).",
            requires_zone_scope=True,
        ),
        MetricSpec(
            RuleMetric.OCCUPANCY_COUNT,
            ValueType.NUMBER,
            _AREA,
            "P0",
            "Occupancy (people)",
            "Okupansi (orang)",
            "Number of people currently in the zone or store.",
            unit="people",
            min_value=0,
            max_value=100_000,
        ),
        MetricSpec(
            RuleMetric.OCCUPANCY_PCT,
            ValueType.NUMBER,
            _AREA,
            "P0",
            "Occupancy (% of capacity)",
            "Okupansi (% kapasitas)",
            "Current occupancy as a percentage of the configured capacity. Zones or stores "
            "without a capacity never match.",
            unit="%",
            min_value=0,
            max_value=1000,
        ),
        MetricSpec(
            RuleMetric.DENSITY,
            ValueType.NUMBER,
            frozenset({RuleSubject.ZONE}),
            "P0",
            "Density (people/m²)",
            "Kepadatan (orang/m²)",
            "People per square metre; needs a floor-calibrated camera.",
            unit="people/m2",
            min_value=0,
            max_value=20,
        ),
        MetricSpec(
            RuleMetric.QUEUE_LENGTH,
            ValueType.NUMBER,
            frozenset({RuleSubject.ZONE}),
            "P0",
            "Queue length",
            "Panjang antrean",
            "Customers waiting in a queue zone.",
            unit="people",
            min_value=0,
            max_value=1000,
            zone_types=frozenset({ZoneType.QUEUE}),
        ),
        MetricSpec(
            RuleMetric.QUEUE_WAIT_SECONDS,
            ValueType.NUMBER,
            frozenset({RuleSubject.ZONE}),
            "P0",
            "Estimated queue wait",
            "Estimasi waktu tunggu",
            "Estimated wait time in a queue zone (queue length / service rate, falling back to "
            "the median recent wait).",
            unit="s",
            min_value=0,
            max_value=86_400,
            zone_types=frozenset({ZoneType.QUEUE}),
        ),
        MetricSpec(
            RuleMetric.STAFF_COUNT,
            ValueType.NUMBER,
            _AREA,
            "P0",
            "Staff present",
            "Staf hadir",
            "Employees currently in the zone or store (e.g. work zone unstaffed when 0).",
            unit="people",
            min_value=0,
            max_value=10_000,
        ),
        MetricSpec(
            RuleMetric.CUSTOMER_COUNT,
            ValueType.NUMBER,
            _AREA,
            "P0",
            "Customers present",
            "Pelanggan hadir",
            "Customers currently in the zone or store.",
            unit="people",
            min_value=0,
            max_value=100_000,
        ),
        MetricSpec(
            RuleMetric.BOTTLENECK,
            ValueType.BOOL,
            _AREA,
            "P1",
            "Bottleneck",
            "Titik kemacetan",
            "High density combined with low walking speed at the same spot.",
        ),
        MetricSpec(
            RuleMetric.OUTSIDE_FOOD,
            ValueType.BOOL,
            frozenset({RuleSubject.CUSTOMER}),
            "P2",
            "Outside food or drink",
            "Makanan/minuman dari luar",
            "Food or drink packaging that does not match the store's packaging catalog.",
            feature_flag="outside_food",
        ),
        MetricSpec(
            RuleMetric.CAMERA_OFFLINE,
            ValueType.BOOL,
            _CAMERA,
            "P1",
            "Camera offline",
            "Kamera offline",
            "No frames received from the camera.",
        ),
        MetricSpec(
            RuleMetric.CAMERA_BLOCKED,
            ValueType.BOOL,
            _CAMERA,
            "P1",
            "Lens blocked",
            "Lensa tertutup",
            "The view is covered or almost uniform.",
        ),
        MetricSpec(
            RuleMetric.CAMERA_MOVED,
            ValueType.BOOL,
            _CAMERA,
            "P1",
            "Camera moved",
            "Kamera bergeser",
            "The scene drifted from the reference frame; zones and calibration may be wrong.",
        ),
        MetricSpec(
            RuleMetric.CAMERA_LOW_LIGHT,
            ValueType.BOOL,
            _CAMERA,
            "P1",
            "Low light",
            "Cahaya kurang",
            "The image is too dark for reliable detection.",
        ),
    )
}

# --------------------------------------------------------------------------------------------
# Rule building blocks
# --------------------------------------------------------------------------------------------

_TELEGRAM_TARGET = re.compile(r"^(-?\d{3,20}|@[A-Za-z][A-Za-z0-9_]{3,64})$")
_PHONE_TARGET = re.compile(r"^\+[1-9]\d{6,14}$")
_EMAIL_TARGET = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ROLE_NAME = re.compile(r"^[a-z0-9][a-z0-9 _\-]{0,63}$")


class RuleSchedule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: ScheduleMode = ScheduleMode.ALWAYS
    windows: list[TimeWindow] = Field(default_factory=list, max_length=28)

    @model_validator(mode="after")
    def _check(self) -> RuleSchedule:
        if self.mode is ScheduleMode.CUSTOM and not self.windows:
            raise ValueError("a custom schedule needs at least one time window")
        return self


class RuleScope(BaseModel):
    """Where a rule applies. Empty lists mean "no restriction" for that dimension.

    * Track subjects: the track must be on a scoped camera; when zones/zone types are given the
      condition only counts while the person stands inside one of them – except for
      ``outside_assigned_zone`` where the zone filter selects the *assigned* zone, and
      ``in_zone`` where the zones *are* the condition. ``roles`` filters employees by the staff
      role of their assigned zone.
    * Zone subjects: zones matching all given filters.
    * Store / camera subjects: the listed stores / cameras.
    """

    model_config = ConfigDict(extra="ignore")

    store_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    camera_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    zone_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    zone_types: list[ZoneType] = Field(default_factory=list, max_length=len(ZoneType))
    roles: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("store_ids", "camera_ids", "zone_ids", "zone_types")
    @classmethod
    def _dedupe(cls, v: list[Any]) -> list[Any]:
        return list(dict.fromkeys(v))

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for r in v:
            name = normalize_role(r)
            if name not in out:
                out.append(name)
        return out

    def has_zone_filter(self) -> bool:
        return bool(self.zone_ids or self.zone_types)


def normalize_role(role: str) -> str:
    """Staff role names are case-insensitive identifiers such as ``barista`` or ``cashier``."""
    name = " ".join(role.strip().lower().split())
    if not _ROLE_NAME.match(name):
        raise ValueError(
            f"invalid role name {role!r}: use letters, digits, spaces, '-' or '_' (max 64)"
        )
    return name


class RuleAction(BaseModel):
    """A notification action. ``target=None`` uses the store's default recipients."""

    model_config = ConfigDict(extra="ignore")

    channel: AlertChannel
    target: str | None = Field(default=None, max_length=500)
    notify_on_resolve: bool = False

    @model_validator(mode="after")
    def _check_target(self) -> RuleAction:
        target = self.target.strip() if self.target else None
        if self.channel is AlertChannel.IN_APP:
            target = None
        elif target:
            if self.channel is AlertChannel.WEBHOOK and not target.startswith(
                ("https://", "http://")
            ):
                raise ValueError("a webhook target must be an http(s) URL")
            if self.channel is AlertChannel.EMAIL and not _EMAIL_TARGET.match(target):
                raise ValueError(f"invalid e-mail address {target!r}")
            if self.channel is AlertChannel.TELEGRAM and not _TELEGRAM_TARGET.match(target):
                raise ValueError("a Telegram target must be a numeric chat id or @channel")
            if self.channel is AlertChannel.WHATSAPP and not _PHONE_TARGET.match(target):
                raise ValueError("a WhatsApp target must be an E.164 number such as +6281234567890")
        self.target = target
        return self


Threshold = bool | float | str | list[str]


def _coerce_threshold(spec: MetricSpec, op: Operator, threshold: Any) -> bool | float | str | list[str]:
    if spec.value_type is ValueType.BOOL:
        if isinstance(threshold, bool):
            return threshold
        if isinstance(threshold, str):
            low = threshold.strip().lower()
            if low in {"true", "yes", "1", "ya", "benar"}:
                return True
            if low in {"false", "no", "0", "tidak", "salah"}:
                return False
        if isinstance(threshold, (int, float)) and threshold in (0, 1):
            return bool(threshold)
        raise ValueError(f"metric {spec.key.value} needs a true/false threshold")

    if spec.value_type is ValueType.NUMBER:
        if isinstance(threshold, bool):
            raise ValueError(f"metric {spec.key.value} needs a numeric threshold")
        value: float
        if isinstance(threshold, (int, float)):
            value = float(threshold)
        elif isinstance(threshold, str):
            try:
                value = float(threshold.strip().rstrip("%").replace(",", "."))
            except ValueError as exc:
                raise ValueError(f"metric {spec.key.value} needs a numeric threshold") from exc
        else:
            raise ValueError(f"metric {spec.key.value} needs a numeric threshold")
        if not math.isfinite(value):
            raise ValueError("the threshold must be a finite number")
        if spec.min_value is not None and value < spec.min_value:
            raise ValueError(f"the threshold must be at least {spec.min_value:g}")
        if spec.max_value is not None and value > spec.max_value:
            raise ValueError(f"the threshold must be at most {spec.max_value:g}")
        return value

    # ENUM
    allowed = set(spec.enum_values)
    if op is Operator.IN:
        items = [threshold] if isinstance(threshold, str) else threshold
        if not isinstance(items, list) or not items:
            raise ValueError("the 'in' operator needs a non-empty list of values")
        values: list[str] = []
        for item in items:
            s = str(item).strip().lower()
            if s not in allowed:
                raise ValueError(f"{item!r} is not a valid value; choose from {sorted(allowed)}")
            if s not in values:
                values.append(s)
        return values
    if isinstance(threshold, list):
        if len(threshold) != 1:
            raise ValueError("use the 'in' operator to compare against several values")
        threshold = threshold[0]
    s = str(threshold).strip().lower()
    if s not in allowed:
        raise ValueError(f"{threshold!r} is not a valid value; choose from {sorted(allowed)}")
    return s


class RuleSpec(BaseModel):
    """A rule as authored by a user (or proposed by Gemini and confirmed by a user)."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool = True
    subject: RuleSubject
    metric: RuleMetric
    operator: Operator
    threshold: Threshold
    duration_seconds: int = Field(default=0, ge=0, le=86_400)
    grace_seconds: int = Field(default=3, ge=0, le=600)
    cooldown_seconds: int = Field(default=300, ge=0, le=86_400)
    schedule: RuleSchedule = Field(default_factory=RuleSchedule)
    scope: RuleScope = Field(default_factory=RuleScope)
    severity: Severity = Severity.MEDIUM
    actions: list[RuleAction] = Field(
        default_factory=lambda: [RuleAction(channel=AlertChannel.IN_APP)], max_length=20
    )
    template: str | None = Field(default=None, max_length=64)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("the rule name must not be empty")
        return v

    @model_validator(mode="after")
    def _semantics(self) -> RuleSpec:
        spec = METRICS[self.metric]
        if self.subject not in spec.subjects:
            allowed = ", ".join(sorted(s.value for s in spec.subjects))
            raise ValueError(
                f"metric '{self.metric.value}' does not apply to subject '{self.subject.value}'; "
                f"allowed subjects: {allowed}"
            )
        allowed_ops = OPERATORS_BY_TYPE[spec.value_type]
        if self.operator not in allowed_ops:
            raise ValueError(
                f"operator '{self.operator.value}' is not valid for metric '{self.metric.value}'; "
                f"use one of {[o.value for o in allowed_ops]}"
            )
        self.threshold = _coerce_threshold(spec, self.operator, self.threshold)
        if spec.requires_zone_scope and not self.scope.has_zone_filter():
            raise ValueError(
                f"metric '{self.metric.value}' needs at least one zone or zone type in the scope"
            )
        if (
            spec.zone_types
            and self.subject is RuleSubject.ZONE
            and self.scope.zone_types
            and not set(self.scope.zone_types) <= spec.zone_types
        ):
            raise ValueError(
                f"metric '{self.metric.value}' only applies to zones of type "
                f"{sorted(z.value for z in spec.zone_types)}"
            )
        seen: set[tuple[str, str | None]] = set()
        unique: list[RuleAction] = []
        for action in self.actions:
            key = (action.channel.value, action.target)
            if key not in seen:
                seen.add(key)
                unique.append(action)
        self.actions = unique
        return self


class RuleDefinition(RuleSpec):
    """A stored rule as distributed to edge boxes."""

    id: UUID
    version: int = Field(default=1, ge=1)


def metric_spec(metric: RuleMetric | str) -> MetricSpec:
    return METRICS[RuleMetric(metric)]


# --------------------------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------------------------


def compare(value: Any, operator: Operator | str, threshold: Any) -> bool:
    """Evaluate ``value <operator> threshold``. ``None`` / non-comparable values never match."""
    if value is None:
        return False
    op = Operator(operator)
    try:
        if op is Operator.IN:
            items = threshold if isinstance(threshold, (list, tuple, set, frozenset)) else [threshold]
            return str(value).lower() in {str(t).lower() for t in items}
        if op in (Operator.EQ, Operator.NEQ):
            if isinstance(threshold, bool) or isinstance(value, bool):
                result = bool(value) == bool(threshold)
            elif isinstance(threshold, (int, float)) and isinstance(value, (int, float)):
                result = math.isclose(float(value), float(threshold), rel_tol=0.0, abs_tol=1e-9)
            else:
                result = str(value).lower() == str(threshold).lower()
            return result if op is Operator.EQ else not result
        if isinstance(value, bool) or isinstance(threshold, bool):
            return False
        v = float(value)
        t = float(threshold)
        if not (math.isfinite(v) and math.isfinite(t)):
            return False
        if op is Operator.GT:
            return v > t
        if op is Operator.GTE:
            return v >= t
        if op is Operator.LT:
            return v < t
        if op is Operator.LTE:
            return v <= t
    except (TypeError, ValueError):
        return False
    return False


# --------------------------------------------------------------------------------------------
# Human readable descriptions (Indonesian and English UI)
# --------------------------------------------------------------------------------------------

_SUBJECT_LABELS = {
    "en": {
        RuleSubject.EMPLOYEE: "Employee",
        RuleSubject.CUSTOMER: "Customer",
        RuleSubject.PERSON: "Person",
        RuleSubject.ZONE: "Zone",
        RuleSubject.STORE: "Store",
        RuleSubject.CAMERA: "Camera",
    },
    "id": {
        RuleSubject.EMPLOYEE: "Karyawan",
        RuleSubject.CUSTOMER: "Pelanggan",
        RuleSubject.PERSON: "Orang",
        RuleSubject.ZONE: "Zona",
        RuleSubject.STORE: "Toko",
        RuleSubject.CAMERA: "Kamera",
    },
}

_OPERATOR_LABELS = {
    "en": {
        Operator.GT: "above",
        Operator.GTE: "at least",
        Operator.LT: "below",
        Operator.LTE: "at most",
        Operator.EQ: "is",
        Operator.NEQ: "is not",
        Operator.IN: "is one of",
    },
    "id": {
        Operator.GT: "lebih dari",
        Operator.GTE: "minimal",
        Operator.LT: "kurang dari",
        Operator.LTE: "maksimal",
        Operator.EQ: "adalah",
        Operator.NEQ: "bukan",
        Operator.IN: "salah satu dari",
    },
}

_SCHEDULE_LABELS = {
    "en": {
        ScheduleMode.ALWAYS: "",
        ScheduleMode.OPENING_HOURS: "during opening hours",
        ScheduleMode.SHIFT: "during shift",
        ScheduleMode.CUSTOM: "during scheduled hours",
    },
    "id": {
        ScheduleMode.ALWAYS: "",
        ScheduleMode.OPENING_HOURS: "selama jam buka",
        ScheduleMode.SHIFT: "selama shift",
        ScheduleMode.CUSTOM: "selama jam terjadwal",
    },
}


_UNIT_LABELS = {
    "en": {"people": "people", "people/m2": "people/m²"},
    "id": {"people": "orang", "people/m2": "orang/m²"},
}


def format_duration(seconds: float, locale: str = "en") -> str:
    """Compact duration: ``45 s``, ``5 min``, ``1 min 30 s``, ``2 h 5 min`` (``j``/``mnt``/``dtk`` in id)."""
    loc = "id" if locale.lower().startswith("id") else "en"
    units = {"en": ("h", "min", "s"), "id": ("j", "mnt", "dtk")}[loc]
    total = int(round(max(0.0, seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    parts: list[str] = []
    if h:
        parts.append(f"{h} {units[0]}")
    if m:
        parts.append(f"{m} {units[1]}")
    if s or not parts:
        parts.append(f"{s} {units[2]}")
    return " ".join(parts[:2])


def describe_rule(spec: RuleSpec, locale: str = "en") -> str:
    """One-line description used in the rule list, NL-rule confirmation and notifications."""
    loc = "id" if locale.lower().startswith("id") else "en"
    m = METRICS[spec.metric]
    subject = _SUBJECT_LABELS[loc][spec.subject]
    metric_label = m.label_id if loc == "id" else m.label_en
    if m.value_type is ValueType.BOOL:
        positive = (spec.operator is Operator.EQ) == bool(spec.threshold)
        neg = {"en": "not ", "id": "tidak "}[loc]
        text = f"{subject}: {'' if positive else neg}{metric_label.lower()}"
    else:
        op = _OPERATOR_LABELS[loc][spec.operator]
        if isinstance(spec.threshold, list):
            thr = ", ".join(spec.threshold)
        elif isinstance(spec.threshold, float):
            thr = f"{spec.threshold:g}"
            if m.unit == "%":
                thr += "%"
            elif m.unit == "s":
                thr = format_duration(spec.threshold, loc)
            elif m.unit:
                thr += f" {_UNIT_LABELS[loc].get(m.unit, m.unit)}"
        else:
            thr = str(spec.threshold)
        text = f"{subject}: {metric_label.lower()} {op} {thr}"
    if spec.duration_seconds:
        lead = {"en": "for more than", "id": "selama lebih dari"}[loc]
        text += f" {lead} {format_duration(spec.duration_seconds, loc)}"
    sched = _SCHEDULE_LABELS[loc][spec.schedule.mode]
    if sched:
        text += f" {sched}"
    return text


# --------------------------------------------------------------------------------------------
# Starter templates (CV-FR-80) and recommended defaults
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleTemplate:
    key: str
    priority: str
    name_en: str
    name_id: str
    spec: RuleSpec
    starter: bool = False  # one of the four starter rules from the PRD
    auto_create: bool = False  # created automatically for every new store

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "priority": self.priority,
            "name_en": self.name_en,
            "name_id": self.name_id,
            "starter": self.starter,
            "auto_create": self.auto_create,
            "spec": self.spec.model_dump(mode="json"),
            "description_en": describe_rule(self.spec, "en"),
            "description_id": describe_rule(self.spec, "id"),
        }


def _tpl(key: str, priority: str, name_en: str, name_id: str, starter: bool = False, auto: bool = False, **spec: Any) -> RuleTemplate:
    spec.setdefault("name", name_en)
    spec.setdefault("template", key)
    return RuleTemplate(key, priority, name_en, name_id, RuleSpec(**spec), starter, auto)


_DEFAULT_ACTIONS = [
    {"channel": AlertChannel.IN_APP},
    {"channel": AlertChannel.TELEGRAM},
]

RULE_TEMPLATES: dict[str, RuleTemplate] = {
    t.key: t
    for t in (
        _tpl(
            "employee_outside_zone",
            "P0",
            "Employee outside zone > 5 min",
            "Karyawan di luar zona > 5 menit",
            starter=True,
            auto=True,
            subject=RuleSubject.EMPLOYEE,
            metric=RuleMetric.OUTSIDE_ASSIGNED_ZONE,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=300,
            grace_seconds=5,
            cooldown_seconds=900,
            schedule={"mode": ScheduleMode.SHIFT},
            severity=Severity.MEDIUM,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "employee_phone_use",
            "P0",
            "Phone use > 3 min",
            "Penggunaan ponsel > 3 menit",
            starter=True,
            auto=True,
            subject=RuleSubject.EMPLOYEE,
            metric=RuleMetric.PHONE_USE,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=180,
            grace_seconds=5,
            cooldown_seconds=600,
            schedule={"mode": ScheduleMode.SHIFT},
            severity=Severity.MEDIUM,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "store_occupancy_high",
            "P0",
            "Occupancy > 80%",
            "Okupansi > 80%",
            starter=True,
            auto=True,
            subject=RuleSubject.STORE,
            metric=RuleMetric.OCCUPANCY_PCT,
            operator=Operator.GT,
            threshold=80,
            duration_seconds=60,
            grace_seconds=10,
            cooldown_seconds=900,
            schedule={"mode": ScheduleMode.OPENING_HOURS},
            severity=Severity.HIGH,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "outside_food",
            "P2",
            "Outside food detected",
            "Makanan dari luar terdeteksi",
            starter=True,
            subject=RuleSubject.CUSTOMER,
            metric=RuleMetric.OUTSIDE_FOOD,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=10,
            cooldown_seconds=1800,
            schedule={"mode": ScheduleMode.OPENING_HOURS},
            severity=Severity.LOW,
            enabled=False,
            actions=[{"channel": AlertChannel.IN_APP}],
        ),
        _tpl(
            "queue_long",
            "P0",
            "Queue longer than 6 people for 2 min",
            "Antrean lebih dari 6 orang selama 2 menit",
            subject=RuleSubject.ZONE,
            metric=RuleMetric.QUEUE_LENGTH,
            operator=Operator.GT,
            threshold=6,
            duration_seconds=120,
            grace_seconds=10,
            cooldown_seconds=600,
            schedule={"mode": ScheduleMode.OPENING_HOURS},
            scope={"zone_types": [ZoneType.QUEUE]},
            severity=Severity.HIGH,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "work_zone_unstaffed",
            "P0",
            "Work zone unstaffed > 5 min",
            "Zona kerja kosong > 5 menit",
            subject=RuleSubject.ZONE,
            metric=RuleMetric.STAFF_COUNT,
            operator=Operator.EQ,
            threshold=0,
            duration_seconds=300,
            grace_seconds=10,
            cooldown_seconds=900,
            schedule={"mode": ScheduleMode.SHIFT},
            scope={"zone_types": [ZoneType.WORK, ZoneType.COUNTER]},
            severity=Severity.MEDIUM,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "crowded_area",
            "P0",
            "Crowded area > 5 min",
            "Area padat > 5 menit",
            subject=RuleSubject.ZONE,
            metric=RuleMetric.DENSITY,
            operator=Operator.GT,
            threshold=1.5,
            duration_seconds=300,
            grace_seconds=15,
            cooldown_seconds=900,
            schedule={"mode": ScheduleMode.OPENING_HOURS},
            severity=Severity.MEDIUM,
            actions=[{"channel": AlertChannel.IN_APP}],
        ),
        _tpl(
            "customer_in_staff_area",
            "P0",
            "Customer in staff-only area",
            "Pelanggan di area khusus staf",
            subject=RuleSubject.CUSTOMER,
            metric=RuleMetric.IN_ZONE,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=10,
            grace_seconds=3,
            cooldown_seconds=300,
            scope={"zone_types": [ZoneType.STAFF_ONLY, ZoneType.RESTRICTED]},
            severity=Severity.HIGH,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "camera_offline",
            "P1",
            "Camera offline > 2 min",
            "Kamera offline > 2 menit",
            auto=True,
            subject=RuleSubject.CAMERA,
            metric=RuleMetric.CAMERA_OFFLINE,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=120,
            grace_seconds=0,
            cooldown_seconds=3600,
            severity=Severity.HIGH,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "camera_blocked",
            "P1",
            "Camera lens blocked > 1 min",
            "Lensa kamera tertutup > 1 menit",
            auto=True,
            subject=RuleSubject.CAMERA,
            metric=RuleMetric.CAMERA_BLOCKED,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=60,
            grace_seconds=5,
            cooldown_seconds=3600,
            severity=Severity.HIGH,
            actions=_DEFAULT_ACTIONS,
        ),
        _tpl(
            "camera_moved",
            "P1",
            "Camera moved",
            "Kamera bergeser",
            auto=True,
            subject=RuleSubject.CAMERA,
            metric=RuleMetric.CAMERA_MOVED,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=30,
            grace_seconds=5,
            cooldown_seconds=21_600,
            severity=Severity.MEDIUM,
            actions=[{"channel": AlertChannel.IN_APP}],
        ),
        _tpl(
            "camera_low_light",
            "P1",
            "Camera low light > 10 min",
            "Cahaya kamera kurang > 10 menit",
            auto=True,
            subject=RuleSubject.CAMERA,
            metric=RuleMetric.CAMERA_LOW_LIGHT,
            operator=Operator.EQ,
            threshold=True,
            duration_seconds=600,
            grace_seconds=30,
            cooldown_seconds=21_600,
            schedule={"mode": ScheduleMode.OPENING_HOURS},
            severity=Severity.LOW,
            actions=[{"channel": AlertChannel.IN_APP}],
        ),
    )
}
