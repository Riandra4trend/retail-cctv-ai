"""Camera health (CV-FR-01 status, CV-FR-05 health alerts).

Image statistics are computed at most every :data:`STATS_INTERVAL` seconds on a downscaled,
privacy-masked grayscale frame:

* **offline** – no new frame for :data:`OFFLINE_SECONDS` (10 s).
* **blocked** – variance of the Laplacian below :data:`BLOCKED_LAPLACIAN` *and* grey-level standard
  deviation below :data:`BLOCKED_STDDEV` for more than 10 s (covered or sprayed lens, camera
  facing a wall).
* **low_light** – mean luma below :data:`LOW_LIGHT_LUMA` (40) for more than 30 s.
* **moved** – ORB features of the static background (person boxes masked out) matched against
  the reference frame; a RANSAC partial affine shows a mean frame-corner shift above 6 % of the
  diagonal (or the visible background no longer matches at all) for more than 20 s. Checks
  where people cover most of the view are inconclusive; skipped while dark or blocked. The reference is captured once the view has been good for
  :data:`REFERENCE_STABLE_SECONDS`, persisted to ``DATA_DIR/references/<camera_id>.jpg`` (with
  every person box blurred – the reference only needs the static scene) and replaced by the
  ``reset_camera_reference`` command.
* **low_fps** – achieved analysis fps below 60 % of the configured ``analysis_fps``.

The camera status is ``offline``, ``degraded`` (any flag), ``online`` or ``disabled``.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import cv2
import numpy as np
from cctv_contracts.enums import CameraHealthFlag, CameraStatus
from cctv_contracts.messages import CameraHealth

from ..clock import to_datetime
from ..media.blur import blur_boxes
from ..perception.types import Box

log = logging.getLogger(__name__)

STATS_INTERVAL = 2.0
MOVED_CHECK_INTERVAL = 5.0
OFFLINE_SECONDS = 10.0
BLOCKED_SECONDS = 10.0
LOW_LIGHT_SECONDS = 30.0
MOVED_SECONDS = 20.0
REFERENCE_STABLE_SECONDS = 10.0
BLOCKED_LAPLACIAN = 12.0
BLOCKED_STDDEV = 12.0
LOW_LIGHT_LUMA = 40.0
LOW_FPS_RATIO = 0.6
LOW_FPS_WARMUP = 15.0
MOVED_SHIFT = 0.06  # fraction of the frame diagonal
WORK_WIDTH = 320


@dataclass(slots=True)
class SourceInfo:
    connected: bool = False
    last_frame_at: float | None = None
    input_fps: float | None = None
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    reconnects: int = 0
    error: str | None = None


def _gray_small(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    if w > WORK_WIDTH:
        image = cv2.resize(image, (WORK_WIDTH, max(1, int(round(h * WORK_WIDTH / w)))), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def static_mask(shape: tuple[int, ...], person_boxes: Sequence[Box], pad: float = 0.03) -> tuple[np.ndarray, float]:
    """Mask (255 = static background) without the (padded) person boxes, and the masked fraction."""
    h, w = shape[:2]
    mask = np.full((h, w), 255, dtype=np.uint8)
    for b in person_boxes:
        x1 = int(max(0, (b[0] - pad) * w))
        y1 = int(max(0, (b[1] - pad) * h))
        x2 = int(min(w, math.ceil((b[2] + pad) * w)))
        y2 = int(min(h, math.ceil((b[3] + pad) * h)))
        if x2 > x1 and y2 > y1:
            mask[y1:y2, x1:x2] = 0
    covered = 1.0 - float(np.count_nonzero(mask)) / mask.size
    return mask, covered


class _Reference:
    """ORB features of the static scene (people masked out)."""

    def __init__(self, gray: np.ndarray, orb: cv2.ORB, person_boxes: Sequence[Box] = ()) -> None:
        self.gray = gray
        self.boxes = [tuple(float(v) for v in b) for b in person_boxes]
        mask, _cov = static_mask(gray.shape, self.boxes)
        self.kp, self.des = orb.detectAndCompute(gray, mask)

    @property
    def usable(self) -> bool:
        return self.des is not None and len(self.kp) >= 20


class CameraHealthMonitor:
    def __init__(self, camera_id: UUID, references_dir: Path | None, analysis_fps: float) -> None:
        self.camera_id = camera_id
        self.references_dir = references_dir
        self.analysis_fps = analysis_fps
        self._orb = cv2.ORB_create(nfeatures=400)
        self._matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        self._last_stats_t = -math.inf
        self._last_moved_t = -math.inf
        self.brightness: float | None = None
        self.sharpness: float | None = None
        self.stddev: float | None = None
        self.drift_score: float | None = None
        self._dark_since: float | None = None
        self._blocked_since: float | None = None
        self._moved_since: float | None = None
        self._good_since: float | None = None
        self._ref: _Reference | None = None
        self._ref_loaded = False
        self.flags: set[CameraHealthFlag] = set()
        self.status = CameraStatus.UNKNOWN
        self._started: float | None = None

    # ------------------------------------------------------------------ reference

    @property
    def reference_path(self) -> Path | None:
        return self.references_dir / f"{self.camera_id}.jpg" if self.references_dir else None

    def _load_reference(self) -> None:
        self._ref_loaded = True
        p = self.reference_path
        if p is None or not p.exists():
            return
        img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            boxes: list[Box] = []
            meta = p.with_suffix(".json")
            if meta.exists():
                try:
                    boxes = [tuple(b) for b in json.loads(meta.read_text(encoding="utf-8")).get("person_boxes", [])]  # type: ignore[misc]
                except (OSError, ValueError):
                    boxes = []
            ref = _Reference(img, self._orb, boxes)
            if ref.usable:
                self._ref = ref

    def reset_reference(self) -> None:
        """Accept the next stable view as the new reference (after a "moved" alert)."""
        self._ref = None
        self._ref_loaded = True
        self._good_since = None
        self._moved_since = None
        self.drift_score = None
        self.flags.discard(CameraHealthFlag.MOVED)
        p = self.reference_path
        if p is not None:
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)

    def _save_reference(self, image: np.ndarray, person_boxes: Sequence[Box]) -> None:
        img = image.copy()
        # Expand person boxes and blur them entirely: no person ever lands on disk unblurred.
        boxes = [(b[0] - 0.02, b[1] - 0.02, b[2] + 0.02, b[3] + 0.02) for b in person_boxes]
        blur_boxes(img, boxes)
        gray = _gray_small(img)
        ref = _Reference(gray, self._orb, person_boxes)
        if not ref.usable:
            return
        self._ref = ref
        p = self.reference_path
        if p is not None:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_name(p.name + ".tmp.jpg")
                cv2.imwrite(str(tmp), gray, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
                tmp.replace(p)
                p.with_suffix(".json").write_text(json.dumps({"person_boxes": ref.boxes}), encoding="utf-8")
            except OSError as exc:
                log.warning("could not persist camera reference: %s", exc)

    # ------------------------------------------------------------------ observation

    def observe(self, t: float, image: np.ndarray, person_boxes: Sequence[Box] = ()) -> None:
        """Feed a (masked) frame; statistics are computed at most once per second."""
        if self._started is None:
            self._started = t
        if t - self._last_stats_t < STATS_INTERVAL:
            return
        self._last_stats_t = t
        if not self._ref_loaded:
            self._load_reference()
        gray = _gray_small(image)
        mean, std = cv2.meanStdDev(gray)
        self.brightness = float(mean[0][0])
        self.stddev = float(std[0][0])
        self.sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        dark = self.brightness < LOW_LIGHT_LUMA
        blocked = self.sharpness < BLOCKED_LAPLACIAN and self.stddev < BLOCKED_STDDEV
        self._dark_since = (self._dark_since if self._dark_since is not None else t) if dark else None
        self._blocked_since = (self._blocked_since if self._blocked_since is not None else t) if blocked else None
        if dark or blocked:
            self._good_since = None
            self._moved_since = None  # moved check is meaningless on a dark / blocked view
            return
        if self._ref is None:
            self._good_since = self._good_since if self._good_since is not None else t
            # Capture the reference once the view has been good for a while, preferably with
            # few people in it (their boxes are masked out of the reference features anyway).
            _m, covered = static_mask(gray.shape, person_boxes)
            if t - self._good_since >= REFERENCE_STABLE_SECONDS and (covered < 0.5 or t - self._good_since >= 6 * REFERENCE_STABLE_SECONDS):
                self._save_reference(image, person_boxes)
            return
        if t - self._last_moved_t >= MOVED_CHECK_INTERVAL:
            self._last_moved_t = t
            verdict, score = self._compare(gray, person_boxes)
            if verdict is None:
                return  # inconclusive (view covered by people): keep the current state
            self.drift_score = score
            self._moved_since = (self._moved_since if self._moved_since is not None else t) if verdict else None

    def _compare(self, gray: np.ndarray, person_boxes: Sequence[Box] = ()) -> tuple[bool | None, float]:
        """Match the static background against the reference.

        Returns ``(moved, drift_score)``; ``moved`` is ``None`` when the evidence is
        inconclusive (most of the view covered by people / too few features). The decision is
        geometric: the reference corners are mapped through a RANSAC partial affine fitted on
        the matches; a mean corner displacement above :data:`MOVED_SHIFT` of the diagonal means
        the camera moved. A view whose visible background no longer matches at all (pointed
        elsewhere) is also "moved".
        """
        ref = self._ref
        assert ref is not None
        if gray.shape != ref.gray.shape:
            gray = cv2.resize(gray, (ref.gray.shape[1], ref.gray.shape[0]), interpolation=cv2.INTER_AREA)
        mask, covered = static_mask(gray.shape, person_boxes)
        kp, des = self._orb.detectAndCompute(gray, mask)
        if des is None or ref.des is None or len(kp) < 10:
            return (None if covered > 0.4 else True), 1.0
        matches = [m for m in self._matcher.match(ref.des, des) if m.distance < 64]
        if len(matches) < 8:
            if covered > 0.4 or len(kp) < 30:
                return None, 1.0
            return True, 1.0  # plenty of background features, none of them match: scene changed
        src = np.float32([ref.kp[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
        dst = np.float32([kp[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
        aff, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
        inliers = int(inl.sum()) if inl is not None else 0
        if aff is None or inliers < 6:
            return (None if covered > 0.4 or len(matches) < 15 else True), 1.0
        h, w = gray.shape[:2]
        corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        moved_corners = corners @ aff[:, :2].T + aff[:, 2]
        shift = float(np.mean(np.linalg.norm(moved_corners - corners, axis=1))) / math.hypot(w, h)
        if not math.isfinite(shift):
            shift = 1.0
        score = float(np.clip(shift / (2 * MOVED_SHIFT), 0.0, 1.0))
        return shift > MOVED_SHIFT, score

    # ------------------------------------------------------------------ evaluation

    def evaluate(self, t: float, src: SourceInfo, achieved_fps: float | None, *, enabled: bool = True) -> CameraHealth:
        flags: set[CameraHealthFlag] = set()
        if not enabled:
            status = CameraStatus.DISABLED
        elif src.last_frame_at is None or t - src.last_frame_at > OFFLINE_SECONDS:
            status = CameraStatus.OFFLINE
        else:
            if self._blocked_since is not None and t - self._blocked_since > BLOCKED_SECONDS:
                flags.add(CameraHealthFlag.BLOCKED)
            if self._dark_since is not None and t - self._dark_since > LOW_LIGHT_SECONDS:
                flags.add(CameraHealthFlag.LOW_LIGHT)
            if self._moved_since is not None and t - self._moved_since > MOVED_SECONDS:
                flags.add(CameraHealthFlag.MOVED)
            warm = self._started is not None and t - self._started >= LOW_FPS_WARMUP
            if warm and achieved_fps is not None and self.analysis_fps > 0 and achieved_fps < LOW_FPS_RATIO * self.analysis_fps:
                flags.add(CameraHealthFlag.LOW_FPS)
            status = CameraStatus.DEGRADED if flags else CameraStatus.ONLINE
        self.flags = flags
        self.status = status
        return CameraHealth(
            camera_id=self.camera_id,
            status=status,
            input_fps=round(src.input_fps, 2) if src.input_fps is not None else None,
            analysis_fps=round(achieved_fps, 2) if achieved_fps is not None else None,
            width=src.width,
            height=src.height,
            codec=src.codec,
            last_frame_at=to_datetime(src.last_frame_at) if src.last_frame_at is not None else None,
            flags=sorted(flags, key=lambda f: f.value),
            brightness=round(self.brightness, 1) if self.brightness is not None else None,
            sharpness=round(self.sharpness, 1) if self.sharpness is not None else None,
            drift_score=round(self.drift_score, 3) if self.drift_score is not None else None,
            reconnects=src.reconnects,
            error=src.error[:500] if src.error else None,
        )
