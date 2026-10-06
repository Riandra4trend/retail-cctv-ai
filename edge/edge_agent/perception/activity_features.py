"""Activity feature extraction – SHARED between the edge runtime and ``ml/`` training.

The temporal activity classifier (``ml/activity``) is trained on exactly these features, so this
module is the single source of truth for the feature layout. Do not change the order of
:data:`FEATURE_NAMES` or :data:`STATES` without retraining (and bumping
:data:`FEATURE_VERSION`).

* A window covers :data:`WINDOW_SECONDS` (3 s) resampled to :data:`FEATURE_FPS` (5 fps), i.e.
  ``T = 15`` steps. :func:`build_window` picks, for each step time, the latest observation at or
  before it (edge padding with the first observation before the track started).
* :func:`build_frame_features` turns one :class:`FrameObservation` into a ``(F,)`` float32 vector:
  keypoints relative to the box centre in box-height units, box geometry, floor speed (m/s) and
  image speed (box heights / s), wrist distances to phones / drinks / food, hand-to-mouth
  distances, knee angles, torso tilt, zone-type flags and the phone score.
* The ONNX model input is ``(B, T, F)`` float32; its output is ``(B, len(STATES))`` logits in
  :data:`STATES` order.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from cctv_contracts.enums import ActivityState, ZoneType

from .types import KEYPOINT_CONF, KP, Box

FEATURE_VERSION = 1
WINDOW_SECONDS = 3.0
FEATURE_FPS = 5
T = int(round(WINDOW_SECONDS * FEATURE_FPS))

# Output classes of the temporal model. ``outside_zone`` is not a model output (it is a zone
# rule applied afterwards) and ``unknown`` is the smoother's initial state.
STATES: tuple[ActivityState, ...] = (
    ActivityState.STANDING,
    ActivityState.WALKING,
    ActivityState.SITTING,
    ActivityState.IDLE,
    ActivityState.WORKING,
    ActivityState.EATING,
    ActivityState.DRINKING,
    ActivityState.USING_PHONE,
    ActivityState.QUEUEING,
    ActivityState.CARRYING_FOOD,
    ActivityState.CARRYING_DRINK,
)

ZONE_FLAG_TYPES: tuple[ZoneType, ...] = (
    ZoneType.WORK,
    ZoneType.COUNTER,
    ZoneType.QUEUE,
    ZoneType.SEATING,
    ZoneType.STAFF_ONLY,
    ZoneType.BREAK_ROOM,
)

OBJECT_GROUPS: tuple[str, ...] = ("phone", "drink", "food")
NO_OBJECT = 2.0  # distance value meaning "no such object nearby" (box heights)

FEATURE_NAMES: tuple[str, ...] = (
    *(f"kp{i}_x" for i in range(17)),
    *(f"kp{i}_y" for i in range(17)),
    *(f"kp{i}_c" for i in range(17)),
    "box_aspect",
    "box_height",
    "speed_mps",
    "speed_hps",
    "calibrated",
    "dist_phone",
    "dist_drink",
    "dist_food",
    "wrist_nose_l",
    "wrist_nose_r",
    "knee_angle_l",
    "knee_angle_r",
    "torso_tilt",
    *(f"zone_{z.value}" for z in ZONE_FLAG_TYPES),
    "phone_score",
)
F = len(FEATURE_NAMES)


@dataclass(slots=True)
class FrameObservation:
    """Everything the activity stage knows about one person in one analysed frame."""

    t: float
    box: Box
    keypoints: np.ndarray | None = None
    speed_mps: float | None = None  # floor speed (calibrated cameras only)
    speed_hps: float = 0.0  # image speed in person heights per second
    object_dist: dict[str, float] = field(default_factory=dict)  # group -> box heights
    zone_types: frozenset[ZoneType] = frozenset()
    phone_score: float = 0.0
    frame_aspect: float = 16.0 / 9.0  # width / height of the frame


def _rows(kps: np.ndarray | list | None) -> list | None:
    """Keypoints as a list of ``[x, y, c]`` rows (one conversion instead of 17 numpy lookups)."""
    if kps is None:
        return None
    return kps.tolist() if isinstance(kps, np.ndarray) else kps


def _kp(kps: list | None, i: int) -> tuple[float, float] | None:
    if kps is None:
        return None
    x, y, c = kps[i]
    if c < KEYPOINT_CONF or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return float(x), float(y)


def _angle(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], aspect: float) -> float:
    """Angle ABC in degrees (x scaled to pixel metric)."""
    v1 = ((a[0] - b[0]) * aspect, a[1] - b[1])
    v2 = ((c[0] - b[0]) * aspect, c[1] - b[1])
    n1 = math.hypot(*v1)
    n2 = math.hypot(*v2)
    if n1 < 1e-9 or n2 < 1e-9:
        return 180.0
    cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cos))


def knee_angles(kps: np.ndarray | list | None, aspect: float) -> tuple[float | None, float | None]:
    kps = _rows(kps)
    out: list[float | None] = []
    for hip, knee, ankle in ((KP.L_HIP, KP.L_KNEE, KP.L_ANKLE), (KP.R_HIP, KP.R_KNEE, KP.R_ANKLE)):
        a, b, c = _kp(kps, hip), _kp(kps, knee), _kp(kps, ankle)
        out.append(_angle(a, b, c, aspect) if a and b and c else None)
    return out[0], out[1]


def wrist_nose_distances(kps: np.ndarray | list | None, box_h: float, aspect: float) -> tuple[float | None, float | None]:
    kps = _rows(kps)
    nose = _kp(kps, KP.NOSE)
    out: list[float | None] = []
    for w in (KP.L_WRIST, KP.R_WRIST):
        p = _kp(kps, w)
        if nose is None or p is None or box_h <= 0:
            out.append(None)
        else:
            out.append(math.hypot((p[0] - nose[0]) * aspect, p[1] - nose[1]) / box_h)
    return out[0], out[1]


def torso_tilt(kps: np.ndarray | list | None, aspect: float) -> float | None:
    kps = _rows(kps)
    ls, rs, lh, rh = (_kp(kps, i) for i in (KP.L_SHOULDER, KP.R_SHOULDER, KP.L_HIP, KP.R_HIP))
    sh = [p for p in (ls, rs) if p]
    hp = [p for p in (lh, rh) if p]
    if not sh or not hp:
        return None
    sx = sum(p[0] for p in sh) / len(sh)
    sy = sum(p[1] for p in sh) / len(sh)
    hx = sum(p[0] for p in hp) / len(hp)
    hy = sum(p[1] for p in hp) / len(hp)
    dx = (sx - hx) * aspect
    dy = hy - sy
    return math.degrees(math.atan2(abs(dx), max(dy, 1e-9)))


def build_frame_features(obs: FrameObservation) -> np.ndarray:
    """One observation -> ``(F,)`` float32 vector in :data:`FEATURE_NAMES` order."""
    x1, y1, x2, y2 = obs.box
    h = max(y2 - y1, 1e-6)
    w = max(x2 - x1, 1e-6)
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    aspect = obs.frame_aspect
    feats = np.zeros(F, dtype=np.float32)
    kps = obs.keypoints
    if kps is not None:
        conf = np.asarray(kps[:, 2], dtype=np.float32)
        ok = conf >= KEYPOINT_CONF
        xs = np.where(ok, (kps[:, 0] - cx) * aspect / h, 0.0)
        ys = np.where(ok, (kps[:, 1] - cy) / h, 0.0)
        feats[0:17] = np.clip(xs, -2.0, 2.0)
        feats[17:34] = np.clip(ys, -2.0, 2.0)
        feats[34:51] = np.where(ok, conf, 0.0)
    i = 51
    feats[i] = min(4.0, (w * aspect) / h)
    feats[i + 1] = min(1.0, h)
    feats[i + 2] = min(3.0, obs.speed_mps) if obs.speed_mps is not None else 0.0
    feats[i + 3] = min(3.0, obs.speed_hps)
    feats[i + 4] = 1.0 if obs.speed_mps is not None else 0.0
    for k, g in enumerate(OBJECT_GROUPS):
        feats[i + 5 + k] = min(NO_OBJECT, obs.object_dist.get(g, NO_OBJECT))
    rows = _rows(kps)
    wl, wr = wrist_nose_distances(rows, h, aspect)
    feats[i + 8] = min(2.0, wl) if wl is not None else 2.0
    feats[i + 9] = min(2.0, wr) if wr is not None else 2.0
    kl, kr = knee_angles(rows, aspect)
    feats[i + 10] = (kl if kl is not None else 180.0) / 180.0
    feats[i + 11] = (kr if kr is not None else 180.0) / 180.0
    tilt = torso_tilt(rows, aspect)
    feats[i + 12] = (tilt if tilt is not None else 0.0) / 90.0
    for k, zt in enumerate(ZONE_FLAG_TYPES):
        feats[i + 13 + k] = 1.0 if zt in obs.zone_types else 0.0
    feats[i + 13 + len(ZONE_FLAG_TYPES)] = float(obs.phone_score)
    return feats


def build_window(history: Sequence[FrameObservation], t_end: float | None = None) -> np.ndarray:
    """``(T, F)`` window ending at ``t_end`` (default: the last observation)."""
    if not history:
        return np.zeros((T, F), dtype=np.float32)
    times = np.array([o.t for o in history], dtype=float)
    end = times[-1] if t_end is None else float(t_end)
    steps = end - WINDOW_SECONDS + (np.arange(1, T + 1) / FEATURE_FPS)
    idx = np.searchsorted(times, steps + 1e-9, side="right") - 1
    idx = np.clip(idx, 0, len(history) - 1)
    cache: dict[int, np.ndarray] = {}
    rows = []
    for k in idx.tolist():
        if k not in cache:
            cache[k] = build_frame_features(history[k])
        rows.append(cache[k])
    return np.stack(rows).astype(np.float32)
