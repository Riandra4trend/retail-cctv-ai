"""Phone-in-hand detection and continuous phone-use episodes (CV-FR-40/41/42).

Per person and frame (:func:`score_phone`):

* Candidate phones are phone detections whose centre lies inside the person box expanded by
  15 %. Phones inside a ``device`` zone (POS / order tablets) are ignored, and nothing is scored
  while the person's foot point is inside a ``phone_exempt`` zone (break room).
* With pose, the score combines the wrist distance (normalized by torso length; 0 at
  :data:`WRIST_REACH` torso lengths), the head tilt towards the phone (nose dropped relative to
  the ears and the phone below the nose) and the detector confidence:
  ``0.55 * wrist + 0.25 * head + 0.2 * confidence``.
* Without wrist keypoints the fallback only accepts a phone in the upper 70 % of the box and
  scores it lower (``0.4 + 0.25 * confidence``, max 0.65).
* A frame is positive at ``score >= 0.5``.

:class:`PhoneEpisodeTracker` turns positive frames into episodes: gaps up to
``phone_gap_tolerance_seconds`` do not break an episode, an episode ends at its *last positive*
frame, and a lost track ends its episode immediately.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from .types import KP, Box, Detection, expand_box, keypoint, mean_keypoint, point_in_box

POSITIVE_SCORE = 0.5
WRIST_REACH = 0.8  # torso lengths at which the wrist score reaches 0
UPPER_BODY_FRACTION = 0.7


@dataclass(slots=True)
class PhoneObservation:
    score: float = 0.0
    positive: bool = False
    phone_box: Box | None = None
    confidence: float = 0.0  # detector confidence of the chosen phone


def _in_any_polygon(pt: tuple[float, float], polygons: Sequence[np.ndarray]) -> bool:
    return any(cv2.pointPolygonTest(poly, (float(pt[0]) * 1000.0, float(pt[1]) * 1000.0), False) >= 0 for poly in polygons)


def polygons_for_test(polys: Sequence[Sequence[tuple[float, float]]]) -> list[np.ndarray]:
    """Normalized polygons -> float32 contours (scaled x1000) for :func:`cv2.pointPolygonTest`."""
    return [np.asarray(p, dtype=np.float32).reshape(-1, 1, 2) * 1000.0 for p in polys]


def score_phone(
    person_box: Box,
    keypoints: np.ndarray | None,
    phones: Sequence[Detection],
    *,
    aspect: float = 16.0 / 9.0,
    device_polygons: Sequence[np.ndarray] = (),
    exempt: bool = False,
) -> PhoneObservation:
    if exempt or not phones:
        return PhoneObservation()
    region = expand_box(person_box, 1.15)
    cands = [p for p in phones if point_in_box(p.center, region) and not _in_any_polygon(p.center, device_polygons)]
    if not cands:
        return PhoneObservation()
    _x1, y1, _x2, y2 = person_box
    h = max(y2 - y1, 1e-6)
    wrists = [w for w in (keypoint(keypoints, KP.L_WRIST), keypoint(keypoints, KP.R_WRIST)) if w is not None]
    best = PhoneObservation()
    if wrists:
        sh = mean_keypoint(keypoints, KP.SHOULDERS)
        hp = mean_keypoint(keypoints, KP.HIPS)
        torso = math.hypot((sh[0] - hp[0]) * aspect, sh[1] - hp[1]) if sh and hp else 0.0
        if torso < 0.15 * h:
            torso = 0.3 * h
        nose = keypoint(keypoints, KP.NOSE)
        ears = mean_keypoint(keypoints, (KP.L_EAR, KP.R_EAR))
        eyes = mean_keypoint(keypoints, (KP.L_EYE, KP.R_EYE))
        for p in cands:
            pc = p.center
            d = min(math.hypot((pc[0] - w[0]) * aspect, pc[1] - w[1]) for w in wrists) / torso
            wrist_score = max(0.0, 1.0 - d / WRIST_REACH)
            head = 0.0
            if nose is not None:
                ref = ears or eyes
                down = 0.5
                if ref is not None:
                    # Nose dropping below the ear line = head pitched down.
                    drop = (nose[1] - ref[1]) / torso
                    down = float(np.clip(0.5 + drop / 0.2, 0.0, 1.0))
                below = pc[1] > nose[1]
                dist = math.hypot((pc[0] - nose[0]) * aspect, pc[1] - nose[1]) / torso
                toward = 1.0 if below and dist < 1.3 else 0.3 if below else 0.0
                head = 0.5 * down + 0.5 * toward
            score = 0.55 * wrist_score + 0.25 * head + 0.2 * p.score
            if score > best.score:
                best = PhoneObservation(score, score >= POSITIVE_SCORE, p.box, p.score)
        return best
    # No wrists: geometry-only fallback with a lower score.
    for p in cands:
        if p.center[1] <= y1 + UPPER_BODY_FRACTION * h:
            score = min(0.65, 0.4 + 0.25 * p.score)
        else:
            score = 0.15 * p.score
        if score > best.score:
            best = PhoneObservation(score, score >= POSITIVE_SCORE, p.box, p.score)
    return best


@dataclass(slots=True)
class PhoneEpisode:
    started_at: float
    ended_at: float
    mean_score: float

    @property
    def duration(self) -> float:
        return max(0.0, self.ended_at - self.started_at)


class PhoneEpisodeTracker:
    """Continuous phone use with gap tolerance; ends at the last positive frame."""

    __slots__ = ("_n", "_sum", "active", "last_positive", "started_at")

    def __init__(self) -> None:
        self.active = False
        self.started_at = 0.0
        self.last_positive = 0.0
        self._sum = 0.0
        self._n = 0

    @property
    def mean_score(self) -> float:
        return self._sum / self._n if self._n else 0.0

    def duration(self, t: float) -> float:
        return max(0.0, t - self.started_at) if self.active else 0.0

    def update(self, t: float, obs: PhoneObservation, gap_tolerance: float) -> PhoneEpisode | None:
        """Feed one frame; returns the finished episode when one ends."""
        if obs.positive:
            if not self.active:
                self.active = True
                self.started_at = t
                self._sum = 0.0
                self._n = 0
            self.last_positive = t
            self._sum += obs.score
            self._n += 1
            return None
        if self.active and t - self.last_positive > gap_tolerance:
            return self._finish()
        return None

    def check_timeout(self, t: float, gap_tolerance: float) -> PhoneEpisode | None:
        """Close an episode when no frames arrive at all (track temporarily lost)."""
        if self.active and t - self.last_positive > gap_tolerance:
            return self._finish()
        return None

    def end(self) -> PhoneEpisode | None:
        """Track lost: the episode ends at its last positive frame."""
        return self._finish() if self.active else None

    def _finish(self) -> PhoneEpisode:
        ep = PhoneEpisode(self.started_at, self.last_positive, self.mean_score)
        self.active = False
        return ep
