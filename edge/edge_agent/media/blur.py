"""Head / face blurring for every stored clip, snapshot and (optionally) live frame.

Privacy by construction (architecture 2.5): the system *over*-blurs rather than under-blurs.
For every person box we blur

* the head box from pose keypoints (nose / eyes / ears with confidence > 0.3), expanded x1.8
  around their centre with a minimum size relative to the person box; or, without usable head
  keypoints, the top :data:`HEAD_FRACTION` of the person box (full width), and
* any face found by OpenCV's YuNet detector (``cv2.FaceDetectorYN``) when ``EDGE_FACE_MODEL``
  points to the ONNX model (``face_detection_yunet_2023mar.onnx``).

The blur is a strong pixelate (down to a few blocks) followed by a Gaussian blur, which leaves
no recognizable facial detail even at full resolution.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Sequence
from pathlib import Path

import cv2
import numpy as np

from ..perception.types import KEYPOINT_CONF, KP, Box

log = logging.getLogger(__name__)

HEAD_FRACTION = 0.22
HEAD_EXPAND = 1.8
MIN_HEAD_REL = 0.55  # head box side >= 55 % of the person box width
MIN_HEAD_PX = 10


def head_box(person_box: Box, keypoints: np.ndarray | None = None, aspect: float = 16.0 / 9.0) -> Box:
    """Normalized head box for one person (see the module docstring)."""
    x1, y1, x2, y2 = person_box
    bw, bh = max(x2 - x1, 1e-6), max(y2 - y1, 1e-6)
    if keypoints is not None:
        rows = keypoints[: max(KP.HEAD) + 1].tolist()
        pts = [(r[0], r[1]) for r in rows if r[2] > KEYPOINT_CONF and math.isfinite(r[0]) and math.isfinite(r[1])]
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            # Side length in "height units" (x scaled by the aspect ratio to be isotropic).
            side_h = max((max(xs) - min(xs)) * aspect, max(ys) - min(ys)) * HEAD_EXPAND
            side_h = max(side_h, MIN_HEAD_REL * bw * aspect, 0.12 * bh)
            hw = side_h / aspect / 2.0
            hh = side_h / 2.0
            # Bias upwards: keypoints sit on the face, the skull extends above them.
            return (cx - hw, cy - hh * 1.2, cx + hw, cy + hh * 0.9)
    pad = 0.08 * bw
    return (x1 - pad, y1 - 0.03 * bh, x2 + pad, y1 + HEAD_FRACTION * bh)


def _px(box: Box, w: int, h: int, min_px: int = MIN_HEAD_PX) -> tuple[int, int, int, int] | None:
    x1 = int(np.floor(box[0] * w))
    y1 = int(np.floor(box[1] * h))
    x2 = int(np.ceil(box[2] * w))
    y2 = int(np.ceil(box[3] * h))
    # Enforce a minimum size around the centre, then clip.
    if x2 - x1 < min_px:
        c = (x1 + x2) // 2
        x1, x2 = c - min_px // 2, c + (min_px - min_px // 2)
    if y2 - y1 < min_px:
        c = (y1 + y2) // 2
        y1, y2 = c - min_px // 2, c + (min_px - min_px // 2)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def blur_region(image: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> None:
    """Irreversibly anonymize ``image[y1:y2, x1:x2]`` in place."""
    roi = image[y1:y2, x1:x2]
    rh, rw = roi.shape[:2]
    if rh == 0 or rw == 0:
        return
    blocks = 4
    small = cv2.resize(roi, (max(1, min(blocks, rw)), max(1, min(blocks, rh))), interpolation=cv2.INTER_AREA)
    pix = cv2.resize(small, (rw, rh), interpolation=cv2.INTER_LINEAR)
    k = max(3, (min(rw, rh) // 2) | 1)
    image[y1:y2, x1:x2] = cv2.GaussianBlur(pix, (k, k), 0)


def blur_boxes(image: np.ndarray, boxes: Iterable[Box]) -> np.ndarray:
    """Blur normalized boxes in place (returns the image)."""
    h, w = image.shape[:2]
    for b in boxes:
        px = _px(b, w, h)
        if px is not None:
            blur_region(image, *px)
    return image


class FaceDetector:
    """Optional YuNet face detector (adds face boxes to the head boxes)."""

    def __init__(self, model_path: Path, score_threshold: float = 0.5) -> None:
        if not model_path.exists():
            raise FileNotFoundError(f"face model not found: {model_path}")
        if not hasattr(cv2, "FaceDetectorYN"):
            raise ImportError("this OpenCV build has no FaceDetectorYN")
        self._det = cv2.FaceDetectorYN.create(str(model_path), "", (320, 320), score_threshold, 0.3, 5000)
        self._size: tuple[int, int] | None = None

    def detect(self, image: np.ndarray) -> list[Box]:
        h, w = image.shape[:2]
        if self._size != (w, h):
            self._det.setInputSize((w, h))
            self._size = (w, h)
        _ok, faces = self._det.detect(image)
        out: list[Box] = []
        if faces is None:
            return out
        for f in faces:
            x, y, fw, fh = (float(v) for v in f[:4])
            # Expand generously (over-blur).
            cx, cy = x + fw / 2, y + fh / 2
            s = max(fw, fh) * 1.6
            out.append(((cx - s / 2) / w, (cy - s / 2) / h, (cx + s / 2) / w, (cy + s / 2) / h))
        return out


def create_face_detector(settings: object) -> FaceDetector | None:
    explicit = getattr(settings, "face_model", None)
    path = settings.model_path(explicit, "face_detection_yunet_2023mar.onnx")  # type: ignore[attr-defined]
    if not path.exists():
        if explicit:
            log.warning("face model %s not found; blurring uses head keypoints and boxes only", path)
        return None
    try:
        return FaceDetector(path)
    except (ImportError, OSError, cv2.error) as exc:
        log.warning("face detector unavailable (%s); blurring uses head keypoints and boxes only", exc)
        return None


def anonymize(
    image: np.ndarray,
    head_boxes: Sequence[Box],
    face_detector: FaceDetector | None = None,
) -> np.ndarray:
    """Blur every head box (plus detected faces) in place."""
    boxes = list(head_boxes)
    if face_detector is not None:
        try:
            boxes.extend(face_detector.detect(image))
        except cv2.error as exc:  # never let the optional detector break anonymization
            log.debug("face detection failed: %s", exc)
    return blur_boxes(image, boxes)
