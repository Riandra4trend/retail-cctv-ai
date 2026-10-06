"""Per-person activity state (CV-FR-30/31, CV-FR-70/71).

Pipeline per analysed frame:

1. A classifier proposes *candidate* states with confidences – :class:`OnnxActivityClassifier`
   when ``EDGE_ACTIVITY_MODEL`` exists (input ``(B, T, F)`` from
   :mod:`~edge_agent.perception.activity_features`), otherwise the rule-based
   :class:`HeuristicActivityClassifier`.
2. :func:`select_primary` applies the P1 feature gate (``EdgeSettings.p1_activity_states``; P1
   states map to their P0 equivalents when off), the role filter, the priority
   ``using_phone > eating/drinking > working > queueing > (carrying) > walking > sitting > idle >
   standing`` and, for employees outside their assigned zone, replaces walking / standing /
   sitting / idle with ``outside_zone``.
3. :class:`ActivitySmoother` only switches once a new candidate state has persisted
   ``activity_min_persist_seconds`` (3 s, time based) and starts in ``unknown``.

Heuristics (normalized units, ``h`` = person box height):

* walking – floor speed above ``walking_speed_mps``; uncalibrated cameras use 0.3 h/s.
* sitting – a bent knee (< 140 deg) with confident hip/knee/ankle, or (no pose) a wide box in a
  seating zone.
* idle (P1) – still for the window with low wrist motion (std < 0.025 h).
* working (P1) – employee in the assigned work zone (or any work/counter zone while unassigned)
  with active hands (wrist std >= 0.025 h) or an object within reach.
* eating / drinking (P1) – food / a drink within reach and repeated hand-to-mouth movements.
* carrying food / drink (P1) – an object at the wrist while walking.
* queueing – a non-employee standing (not walking) in a queue zone.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from cctv_contracts.enums import ActivityState, PersonRole, ZoneType

from .activity_features import (
    FEATURE_NAMES,
    WINDOW_SECONDS,
    FrameObservation,
    T,
    build_window,
    knee_angles,
    wrist_nose_distances,
)
from .types import KEYPOINT_CONF, KP

log = logging.getLogger(__name__)

A = ActivityState

PRIORITY: tuple[ActivityState, ...] = (
    A.USING_PHONE,
    A.EATING,
    A.DRINKING,
    A.WORKING,
    A.QUEUEING,
    A.CARRYING_FOOD,
    A.CARRYING_DRINK,
    A.WALKING,
    A.SITTING,
    A.IDLE,
    A.STANDING,
)
_RANK = {s: i for i, s in enumerate(PRIORITY)}

P1_STATES = frozenset({A.WORKING, A.IDLE, A.EATING, A.DRINKING, A.CARRYING_FOOD, A.CARRYING_DRINK})
OUTSIDE_REPLACES = frozenset({A.WALKING, A.STANDING, A.SITTING, A.IDLE})
EMPLOYEE_ONLY = frozenset({A.WORKING, A.IDLE, A.OUTSIDE_ZONE})
CUSTOMER_ONLY = frozenset({A.QUEUEING, A.DRINKING, A.CARRYING_FOOD, A.CARRYING_DRINK})

UNCALIBRATED_WALK_HPS = 0.3
SIT_KNEE_ANGLE = 140.0
STILL_MPS = 0.15
STILL_HPS = 0.1
WRIST_ACTIVE_STD = 0.025
REACH = 0.8  # box heights
AT_WRIST = 0.35
HAND_TO_MOUTH = 0.28  # wrist-nose distance in box heights


@dataclass(slots=True)
class ActivityContext:
    role: PersonRole = PersonRole.UNKNOWN
    in_assigned_zone: bool | None = None
    outside_assigned_zone: bool | None = None
    phone_active: bool = False
    walking_speed_mps: float = 0.5
    hand_to_mouth_recent: int = 0  # hand-to-mouth events in the last 60 s
    p1_enabled: bool = True  # skip the P1 heuristics entirely when the feature is off


Candidates = dict[ActivityState, float]


def _median(values: Sequence[float]) -> float:
    """Median of a short list (pure Python: much faster than numpy for a handful of values)."""
    n = len(values)
    if n == 0:
        return 0.0
    v = sorted(values)
    mid = n // 2
    return float(v[mid]) if n % 2 else 0.5 * (v[mid - 1] + v[mid])


def recent_speed(history: Sequence[FrameObservation], seconds: float = 1.0) -> tuple[float | None, float]:
    """Median floor speed (or ``None``) and image speed over the last ``seconds``."""
    if not history:
        return None, 0.0
    t_end = history[-1].t
    mps: list[float] = []
    hps: list[float] = []
    for o in reversed(history):
        if o.t < t_end - seconds and hps:
            break
        hps.append(o.speed_hps)
        if o.speed_mps is not None:
            mps.append(o.speed_mps)
    return (_median(mps) if mps else None), _median(hps)


def _wrists_rel(o: FrameObservation) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    if o.keypoints is None:
        return None, None
    x1, y1, x2, y2 = o.box
    h = max(y2 - y1, 1e-6)
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    out: list[tuple[float, float] | None] = []
    for w in KP.WRISTS:
        x, y, c = o.keypoints[w]
        out.append(((float(x) - cx) * o.frame_aspect / h, (float(y) - cy) / h) if c >= KEYPOINT_CONF else None)
    return out[0], out[1]


def _spread(points: list[tuple[float, float]]) -> float | None:
    n = len(points)
    if n < 2:
        return None
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    vx = sum((p[0] - mx) ** 2 for p in points) / n
    vy = sum((p[1] - my) ** 2 for p in points) / n
    return 0.5 * (vx**0.5 + vy**0.5)


def wrist_motion(history: Sequence[FrameObservation], seconds: float = WINDOW_SECONDS) -> float | None:
    """Mean standard deviation of the wrist positions relative to the box (box heights)."""
    if not history:
        return None
    t_end = history[-1].t
    left: list[tuple[float, float]] = []
    right: list[tuple[float, float]] = []
    for o in history:
        if o.t < t_end - seconds:
            continue
        lw, rw = _wrists_rel(o)
        if lw is not None:
            left.append(lw)
        if rw is not None:
            right.append(rw)
    if len(left) + len(right) < 4:
        return None
    spreads = [sp for sp in (_spread(left), _spread(right)) if sp is not None]
    return sum(spreads) / len(spreads) if spreads else None


def is_sitting(obs: FrameObservation) -> bool:
    kl, kr = knee_angles(obs.keypoints, obs.frame_aspect)
    angles = [a for a in (kl, kr) if a is not None]
    if angles:
        return min(angles) < SIT_KNEE_ANGLE
    # No usable legs (no pose, or legs hidden): a wide box inside a seating zone.
    x1, y1, x2, y2 = obs.box
    aspect = (x2 - x1) * obs.frame_aspect / max(y2 - y1, 1e-6)
    return aspect > 0.55 and ZoneType.SEATING in obs.zone_types


class HeuristicActivityClassifier:
    name = "heuristic"

    def classify(self, history: Sequence[FrameObservation], ctx: ActivityContext) -> Candidates:
        if not history:
            return {}
        cur = history[-1]
        cands: Candidates = {}
        mps, hps = recent_speed(history)
        if mps is not None:
            walking = mps > ctx.walking_speed_mps
            still = mps < STILL_MPS
        else:
            walking = hps > UNCALIBRATED_WALK_HPS
            still = hps < STILL_HPS
        sitting = (not walking) and is_sitting(cur)
        if walking:
            cands[A.WALKING] = 0.8
        elif sitting:
            cands[A.SITTING] = 0.8
        else:
            cands[A.STANDING] = 0.7
        if ctx.phone_active:
            cands[A.USING_PHONE] = 0.85
        if ctx.role is not PersonRole.EMPLOYEE and ZoneType.QUEUE in cur.zone_types and not walking:
            cands[A.QUEUEING] = 0.8
        if not ctx.p1_enabled:
            return cands  # P1 states would be mapped to the P0 states above anyway
        # ---- P1 candidates
        span = history[-1].t - history[0].t
        motion = wrist_motion(history)
        drink = cur.object_dist.get("drink", 2.0)
        food = cur.object_dist.get("food", 2.0)
        if ctx.role is PersonRole.EMPLOYEE:
            in_work = ctx.in_assigned_zone is True or (
                ctx.in_assigned_zone is None and bool(cur.zone_types & {ZoneType.WORK, ZoneType.COUNTER})
            )
            active_hands = motion is not None and motion >= WRIST_ACTIVE_STD
            if in_work and not walking and (active_hands or min(drink, food) < REACH):
                cands[A.WORKING] = 0.7
            elif still and span >= 2.0 and motion is not None and motion < WRIST_ACTIVE_STD:
                cands[A.IDLE] = 0.6
        wl, wr = wrist_nose_distances(cur.keypoints, max(cur.box[3] - cur.box[1], 1e-6), cur.frame_aspect)
        mouth_now = any(d is not None and d < HAND_TO_MOUTH for d in (wl, wr))
        if food < REACH and (ctx.hand_to_mouth_recent >= 2 or (mouth_now and ctx.hand_to_mouth_recent >= 1)):
            cands[A.EATING] = 0.65
        elif drink < REACH and (mouth_now or ctx.hand_to_mouth_recent >= 1):
            cands[A.DRINKING] = 0.65
        if walking:
            if food < AT_WRIST:
                cands[A.CARRYING_FOOD] = 0.6
            elif drink < AT_WRIST:
                cands[A.CARRYING_DRINK] = 0.6
        return cands


class ActivityModelError(ValueError):
    """The activity model or its sidecar does not match this edge build."""


def load_activity_sidecar(model_path: Path) -> dict:
    """Read and validate ``<model>.json`` written by ``ml/activity/export_onnx.py``.

    Keys: ``states`` (logit order), ``feature_names`` (must equal :data:`FEATURE_NAMES`),
    ``window`` (time steps, must equal ``T``) and ``deployable_states`` (states the model may
    decide; all others stay with the heuristics).
    """
    side = model_path.with_suffix(".json")
    if not side.exists():
        raise ActivityModelError(f"sidecar {side.name} is missing")
    meta = json.loads(side.read_text(encoding="utf-8"))
    names = [str(n) for n in meta.get("feature_names", [])]
    if names != list(FEATURE_NAMES):
        raise ActivityModelError("feature_names in the sidecar differ from this edge build (retrain with the current activity_features.py)")
    window = meta.get("window")
    if window is not None and int(window) != T:
        raise ActivityModelError(f"model window {window} != {T} steps")
    states = [str(x) for x in meta.get("states", [])]
    if not states:
        raise ActivityModelError("sidecar lists no states")
    known = {s.value for s in ActivityState}
    deployable = [str(x) for x in meta.get("deployable_states", []) if str(x) in known and str(x) in states]
    meta["states"] = states
    meta["deployable_states"] = deployable
    return meta


class OnnxActivityClassifier:
    """Temporal model over ``(B, T, F)`` windows (input ``features``, output ``logits``).

    The model only decides its *deployable* states (sidecar ``deployable_states``): a deployable
    state is a candidate when its probability reaches ``min_prob`` and the heuristic candidate
    for it is dropped otherwise; every other state stays with
    :class:`HeuristicActivityClassifier`. Phone use always comes from the phone module.
    """

    name = "onnx"

    def __init__(self, model_path: Path, min_prob: float = 0.35) -> None:
        import onnxruntime as ort

        from .detector import select_providers

        if not model_path.exists():
            raise FileNotFoundError(f"activity model not found: {model_path}")
        meta = load_activity_sidecar(model_path)
        self.session = ort.InferenceSession(str(model_path), providers=select_providers(ort.get_available_providers()))
        names = [i.name for i in self.session.get_inputs()]
        self.input_name = "features" if "features" in names else names[0]
        outs = [o.name for o in self.session.get_outputs()]
        self.output_name = "logits" if "logits" in outs else outs[0]
        self.states = [ActivityState(x) if x in {s.value for s in ActivityState} else None for x in meta["states"]]
        self.deployable = frozenset(ActivityState(x) for x in meta["deployable_states"]) - {A.USING_PHONE}
        self.min_prob = min_prob
        self._heuristic = HeuristicActivityClassifier()
        log.info("activity model loaded", extra={"model": str(model_path), "deployable_states": sorted(s.value for s in self.deployable)})

    def classify_batch(self, histories: Sequence[Sequence[FrameObservation]], ctxs: Sequence[ActivityContext]) -> list[Candidates]:
        if not histories:
            return []
        out = [self._heuristic.classify(h, c) for h, c in zip(histories, ctxs, strict=True)]
        if not self.deployable:
            return out
        batch = np.stack([build_window(h) for h in histories]).astype(np.float32)
        logits = np.asarray(self.session.run([self.output_name], {self.input_name: batch})[0], dtype=np.float64)
        for k, row in enumerate(logits):
            e = np.exp(row - np.max(row))
            p = e / e.sum()
            cands = out[k]
            for i, st in enumerate(self.states):
                if st is None or st not in self.deployable or i >= len(p):
                    continue
                if p[i] >= self.min_prob:
                    cands[st] = max(cands.get(st, 0.0), float(p[i]))
                else:
                    cands.pop(st, None)
            if not any(s in (A.WALKING, A.STANDING, A.SITTING) for s in cands) and histories[k]:
                cands[A.STANDING] = 0.5  # keep a posture fallback when the model vetoed it
        return out

    def classify(self, history: Sequence[FrameObservation], ctx: ActivityContext) -> Candidates:
        return self.classify_batch([history], [ctx])[0]


def _p0_equivalent(state: ActivityState, cands: Candidates) -> ActivityState:
    if state in (A.CARRYING_FOOD, A.CARRYING_DRINK):
        return A.WALKING
    if state in (A.EATING, A.DRINKING):
        return A.SITTING if A.SITTING in cands else A.STANDING
    return A.STANDING  # working / idle


def select_primary(
    cands: Candidates, role: PersonRole, outside_assigned_zone: bool | None, p1_enabled: bool
) -> tuple[ActivityState, float]:
    """Pick the single primary state for this frame (see module docstring)."""
    if not cands:
        return A.UNKNOWN, 0.0
    gated: Candidates = {}
    for s, c in cands.items():
        if role is PersonRole.EMPLOYEE and s in CUSTOMER_ONLY:
            s = A.WALKING if s in (A.CARRYING_FOOD, A.CARRYING_DRINK) else A.STANDING
        if role is not PersonRole.EMPLOYEE and s in EMPLOYEE_ONLY:
            s = A.STANDING
        if s in P1_STATES and not p1_enabled:
            s = _p0_equivalent(s, cands)
        gated[s] = max(gated.get(s, 0.0), c)
    state = min(gated, key=lambda s: _RANK.get(s, len(PRIORITY)))
    conf = gated[state]
    if role is PersonRole.EMPLOYEE and outside_assigned_zone is True and state in OUTSIDE_REPLACES:
        return A.OUTSIDE_ZONE, max(conf, 0.7)
    return state, conf


class ActivitySmoother:
    """A state must persist ``persist_seconds`` before it replaces the current one."""

    __slots__ = ("_cand", "_cand_conf", "_cand_since", "confidence", "state")

    def __init__(self) -> None:
        self.state = A.UNKNOWN
        self.confidence = 0.0
        self._cand: ActivityState | None = None
        self._cand_since = 0.0
        self._cand_conf = 0.0

    def update(self, t: float, state: ActivityState, conf: float, persist_seconds: float) -> ActivityState:
        if state is A.UNKNOWN:
            return self.state
        if state is self.state:
            self._cand = None
            self.confidence = 0.8 * self.confidence + 0.2 * conf if self.confidence else conf
            return self.state
        if state is not self._cand:
            self._cand = state
            self._cand_since = t
            self._cand_conf = conf
        else:
            self._cand_conf = 0.7 * self._cand_conf + 0.3 * conf
        if t - self._cand_since >= persist_seconds - 1e-9:
            self.state = state
            self.confidence = self._cand_conf
            self._cand = None
        return self.state


class ActivityTracker:
    """Per-track history window + hand-to-mouth counter + smoother."""

    HISTORY_SECONDS = max(WINDOW_SECONDS, 4.0)

    __slots__ = ("_mouth_active", "_mouth_events", "history", "raw_conf", "raw_state", "smoother")

    def __init__(self) -> None:
        self.history: deque[FrameObservation] = deque()
        self.smoother = ActivitySmoother()
        self._mouth_events: deque[float] = deque()
        self._mouth_active = False
        self.raw_state = A.UNKNOWN
        self.raw_conf = 0.0

    def add(self, obs: FrameObservation) -> None:
        self.history.append(obs)
        while self.history and self.history[0].t < obs.t - self.HISTORY_SECONDS:
            self.history.popleft()
        wl, wr = wrist_nose_distances(obs.keypoints, max(obs.box[3] - obs.box[1], 1e-6), obs.frame_aspect)
        near = any(d is not None and d < HAND_TO_MOUTH for d in (wl, wr))
        if near and not self._mouth_active:
            self._mouth_events.append(obs.t)
        self._mouth_active = near
        while self._mouth_events and self._mouth_events[0] < obs.t - 60.0:
            self._mouth_events.popleft()

    @property
    def hand_to_mouth_recent(self) -> int:
        return len(self._mouth_events)

    @property
    def state(self) -> ActivityState:
        return self.smoother.state

    @property
    def confidence(self) -> float:
        return self.smoother.confidence


def create_activity_classifier(settings: object) -> HeuristicActivityClassifier | OnnxActivityClassifier:
    path_setting = getattr(settings, "activity_model", None)
    path = settings.model_path(path_setting, "activity.onnx")  # type: ignore[attr-defined]
    if path.exists():
        try:
            return OnnxActivityClassifier(path)
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            log.warning("activity model %s unusable (%s); using heuristics", path, exc)
    elif path_setting:
        log.warning("activity model %s not found; using heuristics", path)
    return HeuristicActivityClassifier()


__all__ = [
    "PRIORITY",
    "ActivityContext",
    "ActivitySmoother",
    "ActivityTracker",
    "HeuristicActivityClassifier",
    "OnnxActivityClassifier",
    "create_activity_classifier",
    "select_primary",
]
