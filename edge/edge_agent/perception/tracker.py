"""ByteTrack multi-object tracker (numpy + scipy), one instance per camera (CV-FR-20).

Differences from the reference implementation, all deliberate:

* **Time-based Kalman filter.** Cameras are sampled at 5-10 fps and frames can be skipped
  under load, so prediction uses the real elapsed time ``dt`` (velocities are per second) and
  the process noise grows with ``dt``. Noise weights match ByteTrack's 30 fps tuning.
* **Track buffer in seconds** (default 3 s) instead of frames.
* **Activation after 2 matched frames** for every track (the reference activates first-frame
  detections immediately); single-frame false positives never produce an ID.
* **Low-fps recovery stage.** After the two IoU stages, still-unmatched high detections are
  matched to remaining tracks by centre distance relative to the person height (gated, with a
  size-ratio check). At 2-5 fps a walking person's consecutive boxes may not overlap at all,
  which would otherwise fragment tracks.
* **Appearance gate.** With an appearance provider (clothing colour histograms), IoU and
  distance matches require the detection to look like the track, so an occluded person's id does
  not jump onto the person walking past or standing in front of them.
* **Camera-motion compensation** for PTZ cameras (BoT-SORT style): :class:`CameraMotionCompensator`
  estimates a partial affine between downscaled consecutive frames (sparse LK flow on ORB/GFTT
  corners + RANSAC) and the tracker warps all track states before association.

Track ids are ``"<camera_id[:8]>:<n>"`` – anonymous, camera scoped, never reused.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

from .types import Box, iou_matrix

APPEARANCE_GATE = 0.45  # min cosine similarity to re-activate a lost track / match by distance
APPEARANCE_INTERVAL = 1.0  # seconds between appearance updates of a track
APPEARANCE_EMA = 0.2

# ---------------------------------------------------------------------------------------------
# Kalman filter
# ---------------------------------------------------------------------------------------------


class KalmanFilterXYAH:
    """Constant-velocity Kalman filter on ``(cx, cy, a, h)`` with per-second velocities.

    With ``H = [I 0]``, diagonal process / measurement noise and a diagonal initial covariance
    (exactly ByteTrack's model), the 8-state filter decouples into four independent
    ``(position, velocity)`` filters. Each is kept as a symmetric 2x2 covariance
    ``(p_xx, p_xv, p_vv)`` in plain Python floats – numerically identical to the 8x8 matrix form
    and an order of magnitude faster for the handful of tracks per camera.

    Process noise is expressed per *reference frame* (30 fps, the ByteTrack tuning) and scaled by
    the number of reference frames elapsed, so the filter behaves the same whatever the actual
    sampling rate is. State layout: ``mean = [cx, cy, a, h, vcx, vcy, va, vh]``.
    """

    REF_FPS = 30.0

    def __init__(self, std_weight_position: float = 1.0 / 20.0, std_weight_velocity: float = 1.0 / 160.0) -> None:
        self._wp = std_weight_position
        self._wv = std_weight_velocity

    def _pos_std(self, h: float) -> tuple[float, float, float, float]:
        return (self._wp * h, self._wp * h, 1e-2, self._wp * h)

    def _vel_std(self, h: float) -> tuple[float, float, float, float]:
        fps = self.REF_FPS
        return (self._wv * h * fps, self._wv * h * fps, 1e-5 * fps, self._wv * h * fps)

    def initiate(self, z: Sequence[float]) -> tuple[list[float], list[list[float]]]:
        mean = [float(z[0]), float(z[1]), float(z[2]), float(z[3]), 0.0, 0.0, 0.0, 0.0]
        h = max(mean[3], 1e-3)
        ps = self._pos_std(h)
        vs = self._vel_std(h)
        cov = [[(2 * ps[i]) ** 2 if i != 2 else ps[i] ** 2, 0.0, (10 * vs[i]) ** 2 if i != 2 else vs[i] ** 2] for i in range(4)]
        return mean, cov

    def predict(self, mean: list[float], cov: list[list[float]], dt: float) -> tuple[list[float], list[list[float]]]:
        dt = max(0.0, float(dt))
        if dt == 0.0:
            return mean, cov
        h = max(mean[3], 1e-3)
        k = dt * self.REF_FPS
        ps = self._pos_std(h)
        vs = self._vel_std(h)
        m = list(mean)
        c = []
        for i in range(4):
            pxx, pxv, pvv = cov[i]
            m[i] = mean[i] + dt * mean[i + 4]
            c.append([pxx + 2 * dt * pxv + dt * dt * pvv + ps[i] ** 2 * k, pxv + dt * pvv, pvv + vs[i] ** 2 * k])
        m[3] = max(m[3], 1e-3)  # keep the box height positive after long extrapolation
        return m, c

    def update(self, mean: list[float], cov: list[list[float]], z: Sequence[float]) -> tuple[list[float], list[list[float]]]:
        h = max(mean[3], 1e-3)
        r = (self._wp * h, self._wp * h, 1e-1, self._wp * h)
        m = list(mean)
        c = []
        for i in range(4):
            pxx, pxv, pvv = cov[i]
            s = pxx + r[i] ** 2
            kx = pxx / s
            kv = pxv / s
            innov = float(z[i]) - mean[i]
            m[i] = mean[i] + kx * innov
            m[i + 4] = mean[i + 4] + kv * innov
            c.append([(1.0 - kx) * pxx, (1.0 - kx) * pxv, pvv - kv * pxv])
        m[3] = max(m[3], 1e-3)
        return m, c


def xyxy_to_xyah(box: Sequence[float]) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = (float(v) for v in box)
    w = max(x2 - x1, 1e-6)
    h = max(y2 - y1, 1e-6)
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0, w / h, h)


def xyah_to_xyxy(m: Sequence[float]) -> tuple[float, float, float, float]:
    cx, cy, a, h = float(m[0]), float(m[1]), float(m[2]), float(m[3])
    w = a * h
    return (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)


# ---------------------------------------------------------------------------------------------
# Tracks
# ---------------------------------------------------------------------------------------------


class TrackStatus(IntEnum):
    TENTATIVE = 0
    CONFIRMED = 1
    LOST = 2
    REMOVED = 3


class _Track:
    __slots__ = (
        "app",
        "app_t",
        "cov",
        "det_box",
        "first_box",
        "first_t",
        "hits",
        "last_t",
        "mean",
        "number",
        "pred_t",
        "score",
        "start_t",
        "status",
        "updated",
    )

    def __init__(self, kf: KalmanFilterXYAH, box: np.ndarray, score: float, t: float) -> None:
        self.mean, self.cov = kf.initiate(xyxy_to_xyah(box))
        self.score = float(score)
        self.status = TrackStatus.TENTATIVE
        self.hits = 1
        self.number = 0
        self.start_t = t
        self.last_t = t
        self.pred_t = t
        self.first_box = tuple(float(v) for v in box)
        self.first_t = t
        self.det_box = tuple(float(v) for v in box)
        self.updated = True
        self.app: np.ndarray | None = None  # EMA appearance embedding (L2-normalized)
        self.app_t = -1e18

    def predict(self, kf: KalmanFilterXYAH, t: float) -> None:
        dt = t - self.pred_t
        if dt < 0:  # clock went backwards: never extrapolate into the past
            dt = 0.0
        self.mean, self.cov = kf.predict(self.mean, self.cov, dt)
        self.pred_t = max(self.pred_t, t)

    def update(self, kf: KalmanFilterXYAH, box: np.ndarray, score: float, t: float) -> None:
        self.mean, self.cov = kf.update(self.mean, self.cov, xyxy_to_xyah(box))
        self.score = float(score)
        self.hits += 1
        self.last_t = t
        self.det_box = tuple(float(v) for v in box)
        self.updated = True

    @property
    def box(self) -> tuple[float, float, float, float]:
        return xyah_to_xyxy(self.mean)


@dataclass(slots=True)
class TrackOutput:
    """A confirmed track as seen by the rest of the pipeline."""

    track_id: str
    box: Box  # Kalman-filtered box, normalized xyxy (clipped)
    det_box: Box  # last matched detection box
    score: float
    hits: int
    start_t: float
    last_t: float  # last time a detection was matched
    updated: bool  # matched in this frame
    first_box: Box  # first detection (tentative phase) – lets line counters see the start side
    first_t: float
    velocity: tuple[float, float]  # normalized units per second (centre)

    @property
    def foot(self) -> tuple[float, float]:
        return ((self.box[0] + self.box[2]) / 2.0, self.box[3])

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


@dataclass(slots=True)
class TrackerResult:
    tracks: list[TrackOutput]  # confirmed tracks: updated this frame or temporarily lost
    removed: list[str]  # ids of confirmed tracks that ended in this update


def _clip(b: np.ndarray) -> Box:
    x1, y1, x2, y2 = (float(v) for v in b)
    x1 = min(1.0, max(0.0, x1))
    x2 = min(1.0, max(0.0, x2))
    y1 = min(1.0, max(0.0, y1))
    y2 = min(1.0, max(0.0, y2))
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return (x1, y1, x2, y2)


def _assign(cost: np.ndarray, thresh: float) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Hungarian assignment with a cost gate; returns matches and unmatched rows/cols."""
    if cost.size == 0:
        return [], list(range(cost.shape[0])), list(range(cost.shape[1]))
    big = thresh + 1e5
    c = np.where(cost > thresh, big, cost)
    rows, cols = linear_sum_assignment(c)
    matches = [(int(r), int(k)) for r, k in zip(rows, cols, strict=True) if c[r, k] <= thresh]
    mr = {m[0] for m in matches}
    mc = {m[1] for m in matches}
    return matches, [i for i in range(cost.shape[0]) if i not in mr], [j for j in range(cost.shape[1]) if j not in mc]


class ByteTracker:
    """ByteTrack for one camera. Feed person detections every analysed frame."""

    def __init__(
        self,
        camera_key: str,
        *,
        high_thresh: float = 0.35,
        low_thresh: float = 0.1,
        new_track_thresh: float | None = None,
        match_thresh: float = 0.8,
        second_match_thresh: float = 0.5,
        unconfirmed_match_thresh: float = 0.7,
        track_buffer_seconds: float = 3.0,
        min_hits: int = 2,
        distance_gate: float = 0.75,
    ) -> None:
        self.camera_key = camera_key[:8]
        self.high_thresh = high_thresh
        self.low_thresh = low_thresh
        self.new_track_thresh = new_track_thresh if new_track_thresh is not None else min(0.95, high_thresh + 0.1)
        self.match_thresh = match_thresh
        self.second_match_thresh = second_match_thresh
        self.unconfirmed_match_thresh = unconfirmed_match_thresh
        self.track_buffer_seconds = track_buffer_seconds
        self.min_hits = max(1, min_hits)
        self.distance_gate = distance_gate
        self._kf = KalmanFilterXYAH()
        self._tracks: list[_Track] = []
        self._next = 1
        self._last_t: float | None = None
        self._appearance: Callable[[int], np.ndarray | None] | None = None
        self._app_cache: dict[int, np.ndarray | None] = {}

    # ------------------------------------------------------------------ public

    def reset(self) -> list[str]:
        """Drop all tracks (camera restarted / view changed); returns ids of confirmed tracks."""
        ended = [self._tid(t) for t in self._tracks if t.number]
        self._tracks = []
        self._last_t = None
        return ended

    def track_ids(self) -> list[str]:
        return [self._tid(t) for t in self._tracks if t.number and t.status != TrackStatus.REMOVED]

    def apply_affine(self, m: np.ndarray) -> None:
        """Warp every track by a 2x2+translation affine in normalized image coordinates.

        Positions and velocities are transformed exactly; the per-dimension covariances are
        scaled by the affine scale (the small x/y coupling of a rotation is ignored, which is
        the usual approximation for PTZ pan/tilt between consecutive frames).
        """
        a = np.asarray(m, dtype=float).reshape(2, 3)
        lin = a[:, :2]
        scale = float(np.sqrt(max(abs(np.linalg.det(lin)), 1e-12)))
        s2 = scale * scale
        for tr in self._tracks:
            mx, my, vx, vy = tr.mean[0], tr.mean[1], tr.mean[4], tr.mean[5]
            tr.mean[0] = lin[0, 0] * mx + lin[0, 1] * my + a[0, 2]
            tr.mean[1] = lin[1, 0] * mx + lin[1, 1] * my + a[1, 2]
            tr.mean[4] = lin[0, 0] * vx + lin[0, 1] * vy
            tr.mean[5] = lin[1, 0] * vx + lin[1, 1] * vy
            tr.mean[3] *= scale
            tr.mean[7] *= scale
            for i in (0, 1, 3):
                tr.cov[i] = [v * s2 for v in tr.cov[i]]

    def update(
        self,
        detections: np.ndarray,
        t: float,
        aspect: float = 16.0 / 9.0,
        appearance: Callable[[int], np.ndarray | None] | None = None,
    ) -> TrackerResult:
        """Update with ``(N, 5)`` detections ``[x1, y1, x2, y2, score]`` (normalized).

        ``aspect`` is the frame width / height, used to make centre distances isotropic.
        ``appearance(j)`` optionally returns an L2-normalized appearance embedding of detection
        ``j``; it is called lazily (only for gated comparisons and the 1 Hz appearance update).
        A track is only matched by IoU (first stage, including re-activation of lost tracks) or by
        distance (low-fps stage) to a detection that looks like it (cosine >=
        :data:`APPEARANCE_GATE`): when a person's own detection is missed or occluded, their id
        does not jump onto someone walking past or standing in front of them. Low-score
        detections (second stage, usually partially occluded) are not gated.
        """
        dets = np.asarray(detections, dtype=float).reshape(-1, 5) if len(detections) else np.zeros((0, 5))
        if self._last_t is not None and t < self._last_t:
            t = self._last_t  # clock skew: treat as no time elapsed
        self._last_t = t
        self._appearance = appearance
        self._app_cache: dict[int, np.ndarray | None] = {}

        for tr in self._tracks:
            tr.updated = False
            tr.predict(self._kf, t)

        scores = dets[:, 4]
        hi_idx = np.flatnonzero(scores >= self.high_thresh)
        lo_idx = np.flatnonzero((scores > self.low_thresh) & (scores < self.high_thresh))
        high = dets[hi_idx]
        low = dets[lo_idx]

        confirmed = [tr for tr in self._tracks if tr.status in (TrackStatus.CONFIRMED, TrackStatus.LOST)]
        tentative = [tr for tr in self._tracks if tr.status == TrackStatus.TENTATIVE]

        # Stage 1: high-score detections vs confirmed + lost tracks (IoU fused with score).
        pool_boxes = np.array([tr.box for tr in confirmed]).reshape(-1, 4)
        cost = 1.0 - iou_matrix(pool_boxes, high[:, :4]) * high[None, :, 4] if len(confirmed) and len(high) else np.zeros((len(confirmed), len(high)))
        for i, tr in enumerate(confirmed):
            if tr.app is not None:
                for j in np.flatnonzero(cost[i] <= self.match_thresh):
                    if not self._looks_like(tr, int(hi_idx[j])):
                        cost[i, j] = 1e6
        matches, um_tracks, um_high = _assign(cost, self.match_thresh)
        for ti, di in matches:
            self._match(confirmed[ti], high[di], t, int(hi_idx[di]))
        remaining = [confirmed[i] for i in um_tracks]

        # Stage 2: low-score detections vs tracks that were tracked in the previous frame.
        active_remaining = [tr for tr in remaining if tr.status == TrackStatus.CONFIRMED]
        if active_remaining and len(low):
            boxes = np.array([tr.box for tr in active_remaining]).reshape(-1, 4)
            cost2 = 1.0 - iou_matrix(boxes, low[:, :4])
            m2, _, _ = _assign(cost2, self.second_match_thresh)
            for ti, di in m2:
                self._match(active_remaining[ti], low[di], t, int(lo_idx[di]))
        remaining = [tr for tr in remaining if not tr.updated]

        # Stage 3: unconfirmed tracks vs remaining high detections.
        rem_idx = hi_idx[um_high]
        rem_high = high[um_high]
        if tentative and len(rem_high):
            boxes = np.array([tr.box for tr in tentative]).reshape(-1, 4)
            cost3 = 1.0 - iou_matrix(boxes, rem_high[:, :4]) * rem_high[None, :, 4]
            m3, _, um3 = _assign(cost3, self.unconfirmed_match_thresh)
            for ti, di in m3:
                self._match(tentative[ti], rem_high[di], t, int(rem_idx[di]))
            rem_high = rem_high[um3]
            rem_idx = rem_idx[um3]

        # Stage 4 (low-fps recovery): centre distance relative to height, gated by appearance.
        candidates = [tr for tr in remaining + tentative if not tr.updated]
        if candidates and len(rem_high):
            cost4 = self._distance_cost(candidates, rem_high, aspect)
            for i, tr in enumerate(candidates):
                if tr.app is None:
                    continue
                for j in np.flatnonzero(cost4[i] <= self.distance_gate):
                    if not self._looks_like(tr, int(rem_idx[j])):
                        cost4[i, j] = 1e6
            m4, _, um4 = _assign(cost4, self.distance_gate)
            for ti, di in m4:
                self._match(candidates[ti], rem_high[di], t, int(rem_idx[di]))
            rem_high = rem_high[um4]
            rem_idx = rem_idx[um4]

        # Unmatched bookkeeping.
        for tr in self._tracks:
            if tr.updated:
                continue
            if tr.status == TrackStatus.TENTATIVE:
                tr.status = TrackStatus.REMOVED  # must be re-detected in the very next frame
            elif tr.status == TrackStatus.CONFIRMED:
                tr.status = TrackStatus.LOST

        # New tracks.
        for det, j in zip(rem_high, rem_idx, strict=True):
            if det[4] < self.new_track_thresh:
                continue
            tr = _Track(self._kf, det[:4], det[4], t)
            self._update_appearance(tr, int(j), t, det[4])
            if self.min_hits <= 1:
                self._confirm(tr)
            self._tracks.append(tr)

        # Expire lost tracks.
        removed: list[str] = []
        for tr in self._tracks:
            if tr.status == TrackStatus.LOST and t - tr.last_t > self.track_buffer_seconds:
                tr.status = TrackStatus.REMOVED
            if tr.status == TrackStatus.REMOVED and tr.number:
                removed.append(self._tid(tr))
        self._tracks = [tr for tr in self._tracks if tr.status != TrackStatus.REMOVED]

        out = [self._output(tr) for tr in self._tracks if tr.status in (TrackStatus.CONFIRMED, TrackStatus.LOST)]
        return TrackerResult(tracks=out, removed=removed)

    # ------------------------------------------------------------------ internals

    def _det_appearance(self, j: int) -> np.ndarray | None:
        if self._appearance is None:
            return None
        if j not in self._app_cache:
            e = self._appearance(j)
            if e is not None:
                n = float(np.linalg.norm(e))
                e = e / n if n > 0 else None
            self._app_cache[j] = e
        return self._app_cache[j]

    def _looks_like(self, tr: _Track, j: int) -> bool:
        if tr.app is None:
            return True
        e = self._det_appearance(j)
        return e is None or float(tr.app @ e) >= APPEARANCE_GATE

    def _update_appearance(self, tr: _Track, j: int, t: float, score: float) -> None:
        if self._appearance is None or score < 0.5 or t - tr.app_t < APPEARANCE_INTERVAL:
            return
        e = self._det_appearance(j)
        if e is None:
            return
        tr.app_t = t
        if tr.app is None:
            tr.app = e
        else:
            a = (1.0 - APPEARANCE_EMA) * tr.app + APPEARANCE_EMA * e
            tr.app = a / max(float(np.linalg.norm(a)), 1e-12)

    def _match(self, tr: _Track, det: np.ndarray, t: float, j: int = -1) -> None:
        tr.update(self._kf, det[:4], det[4], t)
        if j >= 0:
            self._update_appearance(tr, j, t, float(det[4]))
        if tr.status == TrackStatus.LOST:
            tr.status = TrackStatus.CONFIRMED
        elif tr.status == TrackStatus.TENTATIVE and tr.hits >= self.min_hits:
            self._confirm(tr)

    def _confirm(self, tr: _Track) -> None:
        tr.status = TrackStatus.CONFIRMED
        tr.number = self._next
        self._next += 1

    def _tid(self, tr: _Track) -> str:
        return f"{self.camera_key}:{tr.number}"

    def _distance_cost(self, tracks: list[_Track], dets: np.ndarray, aspect: float) -> np.ndarray:
        cost = np.full((len(tracks), len(dets)), 1e6)
        for i, tr in enumerate(tracks):
            tb = tr.box
            th = max(tb[3] - tb[1], 1e-6)
            tcx, tcy = (tb[0] + tb[2]) / 2.0, (tb[1] + tb[3]) / 2.0
            for j, d in enumerate(dets):
                dh = max(d[3] - d[1], 1e-6)
                ratio = dh / th
                if not (0.7 <= ratio <= 1.0 / 0.7):
                    continue
                dcx, dcy = (d[0] + d[2]) / 2.0, (d[1] + d[3]) / 2.0
                # Distances in "height" units with x scaled to the same pixel metric.
                dx = (dcx - tcx) * aspect
                dy = dcy - tcy
                dist = float(np.hypot(dx, dy)) / max(th, dh)
                cost[i, j] = dist
        return cost

    def _output(self, tr: _Track) -> TrackOutput:
        return TrackOutput(
            track_id=self._tid(tr),
            box=_clip(np.asarray(tr.box)),
            det_box=_clip(np.asarray(tr.det_box)),
            score=tr.score,
            hits=tr.hits,
            start_t=tr.start_t,
            last_t=tr.last_t,
            updated=tr.updated,
            first_box=_clip(np.asarray(tr.first_box)),
            first_t=tr.first_t,
            velocity=(float(tr.mean[4]), float(tr.mean[5])),
        )


# ---------------------------------------------------------------------------------------------
# Camera motion compensation (PTZ cameras)
# ---------------------------------------------------------------------------------------------


class CameraMotionCompensator:
    """Estimates global camera motion between consecutive frames (BoT-SORT style GMC).

    Corners are detected on a downscaled grayscale frame, tracked with pyramidal Lucas-Kanade
    and a partial affine (rotation + uniform scale + translation) is fitted with RANSAC. The
    result is returned in *normalized* image coordinates so it can be applied directly to the
    tracker's state.
    """

    def __init__(self, width: int = 320, max_corners: int = 400) -> None:
        self.width = width
        self.max_corners = max_corners
        self._prev: np.ndarray | None = None
        self._prev_pts: np.ndarray | None = None
        self._size: tuple[int, int] | None = None

    def reset(self) -> None:
        self._prev = None
        self._prev_pts = None

    def estimate(self, image: np.ndarray) -> np.ndarray | None:
        """Affine (2x3, normalized coords) from the previous frame to this one, or ``None``."""
        h, w = image.shape[:2]
        scale = self.width / float(w) if w > self.width else 1.0
        small = cv2.resize(image, (max(16, int(w * scale)), max(16, int(h * scale))), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
        sh, sw = gray.shape[:2]
        result: np.ndarray | None = None
        if self._prev is not None and self._prev_pts is not None and len(self._prev_pts) >= 8 and self._size == (sw, sh):
            nxt, status, _err = cv2.calcOpticalFlowPyrLK(self._prev, gray, self._prev_pts, None)
            if nxt is not None and status is not None:
                ok = status.reshape(-1).astype(bool)
                p0 = self._prev_pts.reshape(-1, 2)[ok]
                p1 = nxt.reshape(-1, 2)[ok]
                if len(p0) >= 8:
                    m, inliers = cv2.estimateAffinePartial2D(p0, p1, method=cv2.RANSAC, ransacReprojThreshold=2.0)
                    if m is not None and inliers is not None and int(inliers.sum()) >= 6:
                        # Pixel affine -> normalized coordinates: M_n = S^-1 M_px S.
                        s = np.diag([float(sw), float(sh)])
                        s_inv = np.diag([1.0 / sw, 1.0 / sh])
                        lin = s_inv @ m[:, :2] @ s
                        tr = s_inv @ m[:, 2]
                        result = np.c_[lin, tr]
        pts = cv2.goodFeaturesToTrack(gray, maxCorners=self.max_corners, qualityLevel=0.01, minDistance=8, blockSize=3)
        self._prev = gray
        self._prev_pts = pts.astype(np.float32) if pts is not None else None
        self._size = (sw, sh)
        return result
