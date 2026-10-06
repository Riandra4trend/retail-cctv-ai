"""Core perception data types shared by every pipeline stage.

Conventions (same as :mod:`cctv_contracts.geometry`): boxes and keypoints are in normalized
image coordinates ``[0, 1]`` (``x`` right, ``y`` down) so they survive resolution changes.
Keypoints follow the 17-point COCO order and are ``(17, 3)`` arrays of ``(x, y, confidence)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import numpy as np

CANONICAL_CLASSES: tuple[str, ...] = (
    "person",
    "phone",
    "cup",
    "glass",
    "plate",
    "food",
    "tray",
    "bag",
    "laptop",
    "packaging",
    "tablet",
)

OBJECT_CLASSES: frozenset[str] = frozenset(CANONICAL_CLASSES) - {"person"}
DRINK_CLASSES: frozenset[str] = frozenset({"cup", "glass"})
FOOD_CLASSES: frozenset[str] = frozenset({"food", "plate", "tray"})
PACKAGING_CLASSES: frozenset[str] = frozenset({"cup", "glass", "packaging"})

COCO_KEYPOINTS: tuple[str, ...] = (
    "nose",
    "left_eye",
    "right_eye",
    "left_ear",
    "right_ear",
    "left_shoulder",
    "right_shoulder",
    "left_elbow",
    "right_elbow",
    "left_wrist",
    "right_wrist",
    "left_hip",
    "right_hip",
    "left_knee",
    "right_knee",
    "left_ankle",
    "right_ankle",
)


class KP:
    """COCO keypoint indices."""

    NOSE = 0
    L_EYE = 1
    R_EYE = 2
    L_EAR = 3
    R_EAR = 4
    L_SHOULDER = 5
    R_SHOULDER = 6
    L_ELBOW = 7
    R_ELBOW = 8
    L_WRIST = 9
    R_WRIST = 10
    L_HIP = 11
    R_HIP = 12
    L_KNEE = 13
    R_KNEE = 14
    L_ANKLE = 15
    R_ANKLE = 16

    HEAD = (0, 1, 2, 3, 4)
    WRISTS = (9, 10)
    SHOULDERS = (5, 6)
    HIPS = (11, 12)


KEYPOINT_CONF = 0.3  # keypoints below this confidence are treated as missing

Box = tuple[float, float, float, float]


@dataclass(slots=True)
class Detection:
    """One detector output in normalized ``xyxy`` coordinates."""

    cls: str
    score: float
    box: Box

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    @property
    def center(self) -> tuple[float, float]:
        return ((self.box[0] + self.box[2]) / 2.0, (self.box[1] + self.box[3]) / 2.0)

    @property
    def foot(self) -> tuple[float, float]:
        return ((self.box[0] + self.box[2]) / 2.0, self.box[3])


@dataclass(slots=True)
class Frame:
    """A decoded camera frame (BGR ``uint8``) plus source metadata.

    ``meta`` carries simulator ground truth (``meta["gt"]``) for the ``sim`` detector/pose
    backends; real sources leave it empty.
    """

    camera_id: UUID
    seq: int
    ts: float
    image: np.ndarray
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])


def clip_box(box: Box | np.ndarray) -> Box:
    x1, y1, x2, y2 = (float(v) for v in box)
    x1, x2 = sorted((min(1.0, max(0.0, x1)), min(1.0, max(0.0, x2))))
    y1, y2 = sorted((min(1.0, max(0.0, y1)), min(1.0, max(0.0, y2))))
    return (x1, y1, x2, y2)


def box_to_pixels(box: Box | np.ndarray, width: int, height: int) -> tuple[int, int, int, int]:
    """Normalized box -> integer pixel box clipped to the image (x2/y2 exclusive)."""
    x1 = int(max(0, min(width - 1, round(box[0] * width))))
    y1 = int(max(0, min(height - 1, round(box[1] * height))))
    x2 = int(max(x1 + 1, min(width, round(box[2] * width))))
    y2 = int(max(y1 + 1, min(height, round(box[3] * height))))
    return x1, y1, x2, y2


def expand_box(box: Box, factor: float) -> Box:
    """Scale a box around its centre (``factor`` 1.15 = +15 %)."""
    cx = (box[0] + box[2]) / 2.0
    cy = (box[1] + box[3]) / 2.0
    hw = (box[2] - box[0]) * factor / 2.0
    hh = (box[3] - box[1]) * factor / 2.0
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def point_in_box(pt: tuple[float, float], box: Box) -> bool:
    return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Pairwise IoU of ``(N, 4)`` and ``(M, 4)`` xyxy boxes -> ``(N, M)``."""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), dtype=float)
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    ix1 = np.maximum(a[:, None, 0], b[None, :, 0])
    iy1 = np.maximum(a[:, None, 1], b[None, :, 1])
    ix2 = np.minimum(a[:, None, 2], b[None, :, 2])
    iy2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(ix2 - ix1, 0, None) * np.clip(iy2 - iy1, 0, None)
    area_a = np.clip(a[:, 2] - a[:, 0], 0, None) * np.clip(a[:, 3] - a[:, 1], 0, None)
    area_b = np.clip(b[:, 2] - b[:, 0], 0, None) * np.clip(b[:, 3] - b[:, 1], 0, None)
    union = area_a[:, None] + area_b[None, :] - inter
    return np.where(union > 0, inter / np.maximum(union, 1e-12), 0.0)


def keypoint(kps: np.ndarray | None, idx: int, min_conf: float = KEYPOINT_CONF) -> tuple[float, float] | None:
    """A keypoint as ``(x, y)`` if it is confident enough."""
    if kps is None:
        return None
    x, y, c = kps[idx]
    if c < min_conf or not (np.isfinite(x) and np.isfinite(y)):
        return None
    return (float(x), float(y))


def mean_keypoint(kps: np.ndarray | None, idxs: tuple[int, ...], min_conf: float = KEYPOINT_CONF) -> tuple[float, float] | None:
    pts = [p for p in (keypoint(kps, i, min_conf) for i in idxs) if p is not None]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
