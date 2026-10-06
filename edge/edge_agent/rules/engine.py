"""Edge rules engine (CV-FR-80/81) – evaluation semantics of :mod:`cctv_contracts.rules`.

Every tick (1 Hz) the runtime hands the engine a :class:`RuleInputs` snapshot: the live tracks,
zones, the store and the cameras with their current metric values. For every enabled rule the
engine enumerates the subject instances in scope, computes the metric value and evaluates the
condition with the configured evaluator. State is kept per ``(rule_id, subject_key)``:

* **Schedule** – outside the rule schedule the condition is false and the episode ends at once
  (no grace). ``always``; ``opening_hours`` (empty = always open); ``shift`` (an employee: the
  working time of the shift on duty for their *assigned* zone, breaks excluded, unassigned =
  outside the schedule; a zone: any covering shift in working time; store / camera / customer /
  person: any shift of the store in working time); ``custom`` weekly windows. All in the store
  timezone.
* **Duration** – the rule fires once the condition has held continuously for
  ``duration_seconds`` (0 fires on the first true tick). One event per episode.
* **Grace** – false readings for at most ``grace_seconds`` after the last true reading do not
  break the episode. A subject that disappears (track lost) reads as false, so grace applies and
  the episode then closes.
* **Cooldown** – a (rule, subject) that fired less than ``cooldown_seconds`` ago does not fire
  again; if the duration is reached during the cooldown it fires as soon as the cooldown expires
  while the condition still holds.
* **Close** – when a fired episode ends, a close event carries ``ended_at`` = the last time the
  condition held. ``None`` values never match. Feature flags gate metrics (``outside_food`` ->
  ``outside_food_enabled``, ``bottleneck`` -> ``bottleneck_detection``).
* **Config reloads** – unchanged rules (same id and version) keep their state; a changed,
  disabled or deleted rule closes its open episodes with ``attributes.closed_reason`` and resets.
* **Clock skew** – a clock that goes backwards is treated as no time passing.

Scope semantics (``RuleScope``): track subjects must be on a scoped camera; a zone filter
(``zone_ids`` / ``zone_types``, union) requires the person to stand in a matching zone, except
for ``outside_assigned_zone`` (the filter selects the *assigned* zone) and ``in_zone`` (the
zones are the condition); ``roles`` keeps employees whose assigned zone has one of the staff
roles (other roles are out of scope; ignored for customer rules). Zone subjects must match every
given filter (camera, zone ids, zone types, zone role) and the metric's zone types.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from cctv_contracts.config import EdgeSettings, StoreConfig, ZoneConfig
from cctv_contracts.enums import ActivityState, PersonRole, ZoneType
from cctv_contracts.rules import (
    METRICS,
    TRACK_SUBJECTS,
    Operator,
    RuleDefinition,
    RuleMetric,
    RuleSubject,
    ScheduleMode,
)
from cctv_contracts.schedule import to_local, windows_active

from ..analytics.assignment import ShiftIndex
from ..clock import to_datetime
from .evaluators import Evaluator, NativeEvaluator

log = logging.getLogger(__name__)

FEATURE_GATES: dict[RuleMetric, str] = {
    RuleMetric.OUTSIDE_FOOD: "outside_food_enabled",
    RuleMetric.BOTTLENECK: "bottleneck_detection",
}

# Zone types preferred when picking "the zone" a track event happened in.
_ZONE_PRIORITY = (
    ZoneType.WORK,
    ZoneType.COUNTER,
    ZoneType.STAFF_ONLY,
    ZoneType.RESTRICTED,
    ZoneType.QUEUE,
    ZoneType.SEATING,
    ZoneType.BREAK_ROOM,
    ZoneType.DEVICE,
)


# ---------------------------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------------------------


@dataclass(slots=True)
class TrackSubject:
    track_id: str
    camera_id: UUID
    role: PersonRole = PersonRole.UNKNOWN
    role_confidence: float = 0.0
    person_id: str | None = None
    zone_ids: frozenset[UUID] = frozenset()
    assigned_zone_id: UUID | None = None
    in_break: bool = False
    outside_assigned_zone: bool | None = None
    phone_active: bool = False
    phone_confidence: float = 0.0
    activity_state: ActivityState = ActivityState.UNKNOWN
    activity_confidence: float = 0.0
    outside_food: bool | None = None
    bbox: tuple[float, float, float, float] | None = None
    detection_confidence: float = 1.0
    # Stable employee identity across track fragments (see AssignmentManager.identity).
    continuity_key: str | None = None

    @property
    def key(self) -> str:
        if self.continuity_key:
            return f"emp:{self.continuity_key}"
        return f"track:{self.track_id}"


def dedupe_track_subjects(tracks: list[TrackSubject]) -> list[TrackSubject]:
    """One subject per key and tick.

    With re-ID (or a fragment that already inherited an identity) two cameras can report the
    same person in the same tick. The camera that sees the person's assigned zone decides
    inside/outside (a camera that cannot see the zone would always say "outside"), then the
    more confident detection wins; phone / outside-food evidence from any view counts.
    """
    by_key: dict[str, list[TrackSubject]] = {}
    for tr in tracks:
        by_key.setdefault(tr.key, []).append(tr)
    out: list[TrackSubject] = []
    for group in by_key.values():
        if len(group) == 1:
            out.append(group[0])
            continue
        best = max(
            group,
            key=lambda tr: (
                tr.assigned_zone_id is not None and tr.assigned_zone_id in tr.zone_ids,
                tr.detection_confidence,
            ),
        )
        phone = [tr for tr in group if tr.phone_active]
        if phone and not best.phone_active:
            strongest = max(phone, key=lambda tr: tr.phone_confidence)
            best = replace(best, phone_active=True, phone_confidence=strongest.phone_confidence)
        if any(tr.outside_food for tr in group) and not best.outside_food:
            best = replace(best, outside_food=True)
        out.append(best)
    return out


@dataclass(slots=True)
class ZoneSubject:
    zone: ZoneConfig
    occupancy: int = 0
    employees: int = 0
    customers: int = 0
    occupancy_pct: float | None = None
    density: float | None = None
    queue_length: int | None = None
    queue_wait_seconds: float | None = None
    bottleneck: bool | None = None
    camera_online: bool = True
    required_staff: int | None = None
    coverage_pct: float | None = None

    @property
    def key(self) -> str:
        return f"zone:{self.zone.id}"


@dataclass(slots=True)
class StoreSubject:
    occupancy: int = 0
    occupancy_pct: float | None = None
    capacity: int | None = None
    employees: int = 0
    customers: int = 0
    bottleneck: bool | None = None
    best_camera_id: UUID | None = None
    cameras_online_fraction: float = 1.0

    key = "store"


@dataclass(slots=True)
class CameraSubject:
    camera_id: UUID
    name: str = ""
    offline: bool = False
    blocked: bool | None = False
    moved: bool | None = False
    low_light: bool | None = False

    @property
    def key(self) -> str:
        return f"camera:{self.camera_id}"


@dataclass
class RuleInputs:
    t: float
    store: StoreConfig
    settings: EdgeSettings
    shifts: ShiftIndex
    store_subject: StoreSubject = field(default_factory=StoreSubject)
    tracks: Sequence[TrackSubject] = ()
    zones: Sequence[ZoneSubject] = ()
    cameras: Sequence[CameraSubject] = ()
    zone_configs: dict[UUID, ZoneConfig] = field(default_factory=dict)
    camera_names: dict[UUID, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------------------------


@dataclass(slots=True)
class SubjectContext:
    camera_id: UUID | None = None
    zone_id: UUID | None = None
    zone_version: int | None = None
    track_id: str | None = None
    person_id: str | None = None
    subject_role: PersonRole | None = None
    bbox: tuple[float, float, float, float] | None = None
    confidence: float = 1.0
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RuleEvent:
    kind: Literal["open", "close"]
    episode: int
    rule: RuleDefinition
    subject_key: str
    started_at: float
    triggered_at: float
    ended_at: float | None
    value: Any
    peak: float | None
    context: SubjectContext
    closed_reason: str | None = None


@dataclass(slots=True)
class _Instance:
    key: str
    value: Any
    scheduled: bool
    zone_ok: bool
    context: SubjectContext


@dataclass(slots=True)
class _State:
    started_at: float
    last_true: float
    fired: bool = False
    fired_at: float | None = None
    peak: float | None = None
    value_at_fire: Any = None
    context: SubjectContext | None = None
    episode: int = 0


def _numeric(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def zone_bbox(zone: ZoneConfig) -> tuple[float, float, float, float]:
    xs = [p[0] for p in zone.points]
    ys = [p[1] for p in zone.points]
    return (min(xs), min(ys), max(xs), max(ys))


class RulesEngine:
    def __init__(self, evaluator: Evaluator | None = None) -> None:
        self.evaluator: Evaluator = evaluator or NativeEvaluator()
        self._rules: dict[UUID, RuleDefinition] = {}
        self._states: dict[tuple[UUID, str], _State] = {}
        self._last_fired: dict[tuple[UUID, str], float] = {}
        self._last_t: float | None = None
        self._episodes = itertools.count(1)

    # ------------------------------------------------------------------ rules

    @property
    def rules(self) -> list[RuleDefinition]:
        return list(self._rules.values())

    def update_rules(self, rules: Iterable[RuleDefinition], t: float) -> list[RuleEvent]:
        """Install a new rule set. Unchanged rules keep their state."""
        new = {r.id: r for r in rules}
        events: list[RuleEvent] = []
        for rid, old in list(self._rules.items()):
            nr = new.get(rid)
            reason: str | None = None
            if nr is None:
                reason = "rule_deleted"
            elif nr.version != old.version:
                reason = "rule_changed"
            elif old.enabled and not nr.enabled:
                reason = "rule_disabled"
            if reason:
                events.extend(self._close_rule(rid, t, reason))
        self._rules = new
        return events

    def _close_rule(self, rule_id: UUID, t: float, reason: str) -> list[RuleEvent]:
        events: list[RuleEvent] = []
        for key in [k for k in self._states if k[0] == rule_id]:
            st = self._states.pop(key)
            if st.fired:
                events.append(self._close_event(self._rules[rule_id], key[1], st, max(st.last_true, min(t, st.last_true + 1.0)), reason))
        for key in [k for k in self._last_fired if k[0] == rule_id]:
            del self._last_fired[key]
        return events

    def close_all(self, t: float, reason: str) -> list[RuleEvent]:
        events: list[RuleEvent] = []
        for (rid, key), st in list(self._states.items()):
            if st.fired and rid in self._rules:
                events.append(self._close_event(self._rules[rid], key, st, max(st.last_true, min(t, st.last_true + 1.0)), reason))
        self._states.clear()
        return events

    def open_episodes(self) -> list[tuple[UUID, str]]:
        return [k for k, st in self._states.items() if st.fired]

    def state_of(self, rule_id: UUID, subject_key: str) -> _State | None:
        return self._states.get((rule_id, subject_key))

    # ------------------------------------------------------------------ evaluation

    def tick(self, inp: RuleInputs) -> list[RuleEvent]:
        t = inp.t
        if self._last_t is not None and t < self._last_t:
            t = self._last_t  # clock went backwards: no time passes
        self._last_t = t
        local = to_local(to_datetime(t), inp.store.timezone)
        events: list[RuleEvent] = []
        for rule in self._rules.values():
            if not rule.enabled:
                continue
            seen: set[str] = set()
            gate = FEATURE_GATES.get(rule.metric)
            gated_off = gate is not None and not bool(getattr(inp.settings, gate, False))
            for inst in self._instances(rule, inp, local):
                seen.add(inst.key)
                value = None if gated_off else inst.value
                cond = inst.scheduled and inst.zone_ok and self.evaluator.compare(value, rule.operator, rule.threshold)
                self._advance(rule, inst.key, cond, inst.scheduled, value, t, inst.context, events)
            for _rid, key in [k for k in self._states if k[0] == rule.id and k[1] not in seen]:
                self._advance(rule, key, False, True, None, t, None, events)
        self._expire_cooldowns(t)
        return events

    def _advance(
        self,
        rule: RuleDefinition,
        key: str,
        cond: bool,
        scheduled: bool,
        value: Any,
        t: float,
        ctx: SubjectContext | None,
        events: list[RuleEvent],
    ) -> None:
        sk = (rule.id, key)
        st = self._states.get(sk)
        if cond:
            if st is None:
                st = self._states[sk] = _State(started_at=t, last_true=t, episode=next(self._episodes))
            st.last_true = t
            num = _numeric(value)
            if num is not None:
                lower_is_worse = rule.operator in (Operator.LT, Operator.LTE)
                if st.peak is None or (num < st.peak if lower_is_worse else num > st.peak):
                    st.peak = num
            if ctx is not None:
                st.context = ctx
            if not st.fired and t - st.started_at >= rule.duration_seconds - 1e-9:
                last = self._last_fired.get(sk)
                if last is None or t - last >= rule.cooldown_seconds - 1e-9:
                    st.fired = True
                    st.fired_at = t
                    st.value_at_fire = value
                    self._last_fired[sk] = t
                    events.append(
                        RuleEvent(
                            kind="open",
                            episode=st.episode,
                            rule=rule,
                            subject_key=key,
                            started_at=st.started_at,
                            triggered_at=t,
                            ended_at=None,
                            value=value,
                            peak=st.peak,
                            context=self._ctx_with(rule, st, value),
                        )
                    )
            return
        if st is None:
            return
        if scheduled and t - st.last_true <= rule.grace_seconds + 1e-9:
            return  # short false reading inside the grace period
        del self._states[sk]
        if st.fired:
            events.append(self._close_event(rule, key, st, st.last_true, None))

    def _ctx_with(self, rule: RuleDefinition, st: _State, value: Any) -> SubjectContext:
        ctx = st.context or SubjectContext()
        attrs = dict(ctx.attributes)
        attrs.update({"value": value, "threshold": rule.threshold, "peak": st.peak})
        return SubjectContext(
            camera_id=ctx.camera_id,
            zone_id=ctx.zone_id,
            zone_version=ctx.zone_version,
            track_id=ctx.track_id,
            person_id=ctx.person_id,
            subject_role=ctx.subject_role,
            bbox=ctx.bbox,
            confidence=ctx.confidence,
            attributes=attrs,
        )

    def _close_event(self, rule: RuleDefinition, key: str, st: _State, ended_at: float, reason: str | None) -> RuleEvent:
        ctx = self._ctx_with(rule, st, st.value_at_fire)
        if reason:
            ctx.attributes["closed_reason"] = reason
        return RuleEvent(
            kind="close",
            episode=st.episode,
            rule=rule,
            subject_key=key,
            started_at=st.started_at,
            triggered_at=st.fired_at if st.fired_at is not None else st.started_at,
            ended_at=max(ended_at, st.started_at),
            value=st.value_at_fire,
            peak=st.peak,
            context=ctx,
            closed_reason=reason,
        )

    def _expire_cooldowns(self, t: float) -> None:
        if len(self._last_fired) < 256:
            return
        for sk, last in list(self._last_fired.items()):
            rule = self._rules.get(sk[0])
            if rule is None or (t - last > rule.cooldown_seconds and sk not in self._states):
                del self._last_fired[sk]

    # ------------------------------------------------------------------ subjects

    def _schedule(self, rule: RuleDefinition, inp: RuleInputs, local: datetime, *, track: TrackSubject | None = None, zone: ZoneConfig | None = None) -> bool:
        mode = rule.schedule.mode
        if mode is ScheduleMode.ALWAYS:
            return True
        if mode is ScheduleMode.OPENING_HOURS:
            return not inp.store.opening_hours or windows_active(inp.store.opening_hours, local)
        if mode is ScheduleMode.CUSTOM:
            return windows_active(rule.schedule.windows, local)
        # SHIFT
        if track is not None and track.role is PersonRole.EMPLOYEE and rule.subject is not RuleSubject.CUSTOMER:
            if track.assigned_zone_id is None:
                return False
            return inp.shifts.zone_working(track.assigned_zone_id, local)
        if zone is not None:
            return inp.shifts.zone_working(zone.id, local)
        return inp.shifts.any_working(local)

    def _instances(self, rule: RuleDefinition, inp: RuleInputs, local: datetime) -> Iterator[_Instance]:
        if rule.subject in TRACK_SUBJECTS:
            yield from self._track_instances(rule, inp, local)
        elif rule.subject is RuleSubject.ZONE:
            yield from self._zone_instances(rule, inp, local)
        elif rule.subject is RuleSubject.STORE:
            yield from self._store_instances(rule, inp, local)
        elif rule.subject is RuleSubject.CAMERA:
            yield from self._camera_instances(rule, inp, local)

    @staticmethod
    def _track_zone_match(rule: RuleDefinition, zone_id: UUID, inp: RuleInputs) -> bool:
        scope = rule.scope
        if scope.zone_ids and zone_id in scope.zone_ids:
            return True
        if scope.zone_types:
            z = inp.zone_configs.get(zone_id)
            if z is not None and z.type in scope.zone_types:
                return True
        return False

    def _primary_zone(self, zone_ids: Iterable[UUID], inp: RuleInputs) -> ZoneConfig | None:
        zones = [inp.zone_configs[z] for z in zone_ids if z in inp.zone_configs]
        if not zones:
            return None
        rank = {zt: i for i, zt in enumerate(_ZONE_PRIORITY)}
        return min(zones, key=lambda z: (rank.get(z.type, 99), z.name))

    def _track_instances(self, rule: RuleDefinition, inp: RuleInputs, local: datetime) -> Iterator[_Instance]:
        scope = rule.scope
        metric = rule.metric
        has_zone_filter = scope.has_zone_filter()
        for tr in inp.tracks:
            if scope.camera_ids and tr.camera_id not in scope.camera_ids:
                continue
            if rule.subject is RuleSubject.EMPLOYEE and tr.role is not PersonRole.EMPLOYEE:
                continue
            if rule.subject is RuleSubject.CUSTOMER and tr.role is not PersonRole.CUSTOMER:
                continue
            assigned = inp.zone_configs.get(tr.assigned_zone_id) if tr.assigned_zone_id else None
            if (
                scope.roles
                and rule.subject is not RuleSubject.CUSTOMER
                and (tr.role is not PersonRole.EMPLOYEE or assigned is None or assigned.role not in scope.roles)
            ):
                continue
            zone_ok = True
            event_zone: ZoneConfig | None = None
            matched = [z for z in tr.zone_ids if has_zone_filter and self._track_zone_match(rule, z, inp)]
            if metric is RuleMetric.OUTSIDE_ASSIGNED_ZONE:
                if has_zone_filter and (tr.assigned_zone_id is None or not self._track_zone_match(rule, tr.assigned_zone_id, inp)):
                    continue
                event_zone = assigned
                value: Any = tr.outside_assigned_zone
            elif metric is RuleMetric.IN_ZONE:
                value = bool(matched)
                event_zone = self._primary_zone(matched, inp)
            else:
                if has_zone_filter:
                    zone_ok = bool(matched)
                    event_zone = self._primary_zone(matched, inp)
                else:
                    event_zone = self._primary_zone(tr.zone_ids, inp)
                if metric is RuleMetric.PHONE_USE:
                    value = tr.phone_active
                elif metric is RuleMetric.ACTIVITY_STATE:
                    value = None if tr.activity_state is ActivityState.UNKNOWN else tr.activity_state.value
                elif metric is RuleMetric.OUTSIDE_FOOD:
                    value = tr.outside_food
                else:
                    value = None
            # Track confidence: detection x role certainty (role-specific subjects) x metric evidence.
            confidence = tr.detection_confidence
            if rule.subject in (RuleSubject.EMPLOYEE, RuleSubject.CUSTOMER):
                confidence *= tr.role_confidence if tr.role_confidence > 0 else 0.5
            if metric is RuleMetric.PHONE_USE:
                confidence *= 0.5 + 0.5 * max(0.0, min(1.0, tr.phone_confidence))
            elif metric is RuleMetric.ACTIVITY_STATE and tr.activity_confidence > 0:
                confidence *= tr.activity_confidence
            attrs: dict[str, Any] = {
                "camera_name": inp.camera_names.get(tr.camera_id),
                "role": tr.role.value,
                "role_confidence": round(tr.role_confidence, 3),
            }
            if event_zone is not None:
                attrs["zone_name"] = event_zone.name
            if assigned is not None:
                attrs["assigned_zone_id"] = str(assigned.id)
                attrs["assigned_zone_name"] = assigned.name
                if assigned.role:
                    attrs["staff_role"] = assigned.role
            if tr.person_id:
                attrs["person_id"] = tr.person_id
            ctx = SubjectContext(
                camera_id=tr.camera_id,
                zone_id=event_zone.id if event_zone else None,
                zone_version=event_zone.version if event_zone else None,
                track_id=tr.track_id,
                person_id=tr.person_id,
                subject_role=tr.role,
                bbox=tr.bbox,
                confidence=float(min(1.0, max(0.0, confidence))),
                attributes=attrs,
            )
            yield _Instance(tr.key, value, self._schedule(rule, inp, local, track=tr), zone_ok, ctx)

    def _zone_instances(self, rule: RuleDefinition, inp: RuleInputs, local: datetime) -> Iterator[_Instance]:
        scope = rule.scope
        spec = METRICS[rule.metric]
        for zs in inp.zones:
            z = zs.zone
            if z.type.is_line:
                continue
            if scope.camera_ids and z.camera_id not in scope.camera_ids:
                continue
            if scope.zone_ids and z.id not in scope.zone_ids:
                continue
            if scope.zone_types and z.type not in scope.zone_types:
                continue
            if scope.roles and z.role not in scope.roles:
                continue
            if spec.zone_types and z.type not in spec.zone_types:
                continue
            m = rule.metric
            if not zs.camera_online:
                value: Any = None  # counts from an offline camera are unknown, not zero
            elif m is RuleMetric.OCCUPANCY_COUNT:
                value = zs.occupancy
            elif m is RuleMetric.OCCUPANCY_PCT:
                value = zs.occupancy_pct
            elif m is RuleMetric.DENSITY:
                value = zs.density
            elif m is RuleMetric.QUEUE_LENGTH:
                value = zs.queue_length
            elif m is RuleMetric.QUEUE_WAIT_SECONDS:
                value = zs.queue_wait_seconds
            elif m is RuleMetric.STAFF_COUNT:
                value = zs.employees
            elif m is RuleMetric.CUSTOMER_COUNT:
                value = zs.customers
            elif m is RuleMetric.BOTTLENECK:
                value = zs.bottleneck
            else:
                value = None
            attrs: dict[str, Any] = {
                "zone_name": z.name,
                "zone_type": z.type.value,
                "camera_name": inp.camera_names.get(z.camera_id),
                "capacity": z.capacity,
                "occupancy": zs.occupancy,
            }
            if zs.queue_length is not None:
                attrs["queue_length"] = zs.queue_length
                attrs["wait_seconds"] = None if zs.queue_wait_seconds is None else round(zs.queue_wait_seconds, 1)
            if zs.required_staff:
                attrs["required_staff"] = zs.required_staff
                attrs["staff_count"] = zs.employees
            ctx = SubjectContext(
                camera_id=z.camera_id,
                zone_id=z.id,
                zone_version=z.version,
                bbox=zone_bbox(z),
                confidence=0.9 if zs.camera_online else 0.5,
                attributes=attrs,
            )
            yield _Instance(zs.key, value, self._schedule(rule, inp, local, zone=z), True, ctx)

    def _store_instances(self, rule: RuleDefinition, inp: RuleInputs, local: datetime) -> Iterator[_Instance]:
        scope = rule.scope
        if scope.store_ids and inp.store.id not in scope.store_ids:
            return
        s = inp.store_subject
        m = rule.metric
        if m is RuleMetric.OCCUPANCY_COUNT:
            value: Any = s.occupancy
        elif m is RuleMetric.OCCUPANCY_PCT:
            value = s.occupancy_pct
        elif m is RuleMetric.STAFF_COUNT:
            value = s.employees
        elif m is RuleMetric.CUSTOMER_COUNT:
            value = s.customers
        elif m is RuleMetric.BOTTLENECK:
            value = s.bottleneck
        else:
            value = None
        attrs = {
            "store_name": inp.store.name,
            "capacity": s.capacity,
            "occupancy": s.occupancy,
            "camera_name": inp.camera_names.get(s.best_camera_id) if s.best_camera_id else None,
        }
        ctx = SubjectContext(
            camera_id=s.best_camera_id,
            confidence=round(0.6 + 0.35 * max(0.0, min(1.0, s.cameras_online_fraction)), 3),
            attributes=attrs,
        )
        yield _Instance(StoreSubject.key, value, self._schedule(rule, inp, local), True, ctx)

    def _camera_instances(self, rule: RuleDefinition, inp: RuleInputs, local: datetime) -> Iterator[_Instance]:
        scope = rule.scope
        m = rule.metric
        for c in inp.cameras:
            if scope.camera_ids and c.camera_id not in scope.camera_ids:
                continue
            if m is RuleMetric.CAMERA_OFFLINE:
                value: Any = c.offline
            elif c.offline:
                value = None  # an offline camera's image health is unknown
            elif m is RuleMetric.CAMERA_BLOCKED:
                value = c.blocked
            elif m is RuleMetric.CAMERA_MOVED:
                value = c.moved
            elif m is RuleMetric.CAMERA_LOW_LIGHT:
                value = c.low_light
            else:
                value = None
            ctx = SubjectContext(camera_id=c.camera_id, confidence=1.0, attributes={"camera_name": c.name})
            yield _Instance(c.key, value, self._schedule(rule, inp, local), True, ctx)
