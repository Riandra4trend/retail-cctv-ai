"""Top-down 17-keypoint COCO pose estimation for tracked person boxes.

Backends (``EDGE_POSE``):

* ``onnx`` – :class:`OnnxTopDownPose`, an RTMPose SimCC model (``256x192`` input). Each person box
  is expanded by 1.25, fixed to the model aspect ratio and cropped with an affine warp; SimCC
  ``x``/``y`` logits are decoded with an arg-max (split ratio 2) and mapped back through the
  inverse affine. Batched across all boxes of all cameras (looped for fixed-batch exports).
* ``mediapipe`` – :class:`MediaPipePose` (optional package); the 33 BlazePose landmarks are mapped
  to the 17 COCO keypoints.
* ``sim`` – :class:`SimPose`, simulator ground-truth keypoints with noise.
* ``none`` – :class:`NullPose`; downstream features degrade gracefully (phone scoring falls back
  to box geometry, activity to box motion/aspect).

Keypoints are returned as ``(17, 3)`` arrays in normalized frame coordinates.
"""

from __future__ import annotations

import logging
import zlib
from collections.abc import Sequence
from typing import Any, Protocol

import cv2
import numpy as np

from .types import Box, Frame, iou_matrix

log = logging.getLogger(__name__)

PoseRequest = tuple[Frame, list[Box]]

RTM_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
RTM_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)

# BlazePose (33) index for each COCO keypoint.
MEDIAPIPE_TO_COCO: tuple[int, ...] = (0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)


class PoseEstimator(Protocol):
    name: str

    def estimate(self, requests: Sequence[PoseRequest]) -> list[list[np.ndarray | None]]:
        """Keypoints for every box of every request (same nesting as the input)."""
        ...


class NullPose:
    name = "none"

    def estimate(self, requests: Sequence[PoseRequest]) -> list[list[np.ndarray | None]]:
        return [[None for _ in boxes] for _f, boxes in requests]


class SimPose:
    """Matches each box with a ground-truth person (IoU >= 0.3) and returns noisy keypoints."""

    name = "sim"

    def __init__(self, seed: int = 42, noise: float = 0.012) -> None:
        self.seed = seed
        self.noise = noise
        self._rngs: dict[str, np.random.Generator] = {}

    def _rng(self, key: str) -> np.random.Generator:
        rng = self._rngs.get(key)
        if rng is None:
            rng = np.random.default_rng((self.seed * 7_919) ^ zlib.crc32(key.encode()))
            self._rngs[key] = rng
        return rng

    def estimate(self, requests: Sequence[PoseRequest]) -> list[list[np.ndarray | None]]:
        out: list[list[np.ndarray | None]] = []
        for frame, boxes in requests:
            gt = (frame.meta or {}).get("gt") or {}
            persons = gt.get("persons", [])
            if not boxes:
                out.append([])
                continue
            if not persons:
                out.append([None] * len(boxes))
                continue
            rng = self._rng(str(frame.camera_id))
            gt_boxes = np.array([p["box"] for p in persons], dtype=float)
            boxes_arr = np.asarray(boxes, dtype=float)
            ious = iou_matrix(boxes_arr, gt_boxes)
            best = ious.argmax(axis=1)
            best_iou = ious[np.arange(len(boxes)), best]
            heights = np.maximum(boxes_arr[:, 3] - boxes_arr[:, 1], 1e-3)
            noise_xy = rng.normal(0.0, self.noise, (len(boxes), 17, 2)) * heights[:, None, None]
            noise_c = rng.normal(0.0, 0.03, (len(boxes), 17))
            gt_kps = np.stack([np.asarray(p["keypoints"], dtype=float) for p in persons])
            all_kps = gt_kps[best].copy()
            all_kps[:, :, 0:2] += noise_xy
            all_kps[:, :, 2] = np.clip(all_kps[:, :, 2] + noise_c, 0.0, 1.0)
            ok = (best_iou >= 0.3).tolist()
            res: list[np.ndarray | None] = [all_kps[i] if ok[i] else None for i in range(len(boxes))]
            out.append(res)
        return out


def _box_affine(box_px: tuple[float, float, float, float], out_w: int, out_h: int, padding: float = 1.25) -> tuple[np.ndarray, np.ndarray]:
    """Affine mapping the padded, aspect-fixed box to the model input (and its inverse)."""
    x1, y1, x2, y2 = box_px
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    w = max(x2 - x1, 1.0) * padding
    h = max(y2 - y1, 1.0) * padding
    aspect = out_w / out_h
    if w > h * aspect:
        h = w / aspect
    else:
        w = h * aspect
    src = np.array([[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx - w / 2, cy + h / 2]], dtype=np.float32)
    dst = np.array([[0, 0], [out_w, 0], [0, out_h]], dtype=np.float32)
    fwd = cv2.getAffineTransform(src, dst)
    inv = cv2.getAffineTransform(dst, src)
    return fwd, inv


def decode_simcc(simcc_x: np.ndarray, simcc_y: np.ndarray, split_ratio: float = 2.0) -> tuple[np.ndarray, np.ndarray]:
    """SimCC arg-max decoding -> ``(K, 2)`` coordinates in model-input pixels and ``(K,)`` scores."""
    ix = np.argmax(simcc_x, axis=-1)
    iy = np.argmax(simcc_y, axis=-1)
    mx = np.max(simcc_x, axis=-1)
    my = np.max(simcc_y, axis=-1)
    coords = np.stack([ix, iy], axis=-1).astype(np.float32) / split_ratio
    scores = 0.5 * (mx + my)
    coords[scores <= 0] = -1.0
    return coords, np.clip(scores, 0.0, 1.0)


class OnnxTopDownPose:
    name = "onnx"

    def __init__(self, model_path: Any) -> None:
        import onnxruntime as ort

        from .detector import select_providers

        if not model_path.exists():
            raise FileNotFoundError(f"pose model not found: {model_path}")
        self.session = ort.InferenceSession(str(model_path), providers=select_providers(ort.get_available_providers()))
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = list(inp.shape)
        self.fixed_batch = shape[0] if isinstance(shape[0], int) and shape[0] > 0 else None
        self.in_h = shape[2] if isinstance(shape[2], int) else 256
        self.in_w = shape[3] if isinstance(shape[3], int) else 192

    def _run(self, batch: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        outs = self.session.run(None, {self.input_name: batch})
        # SimCC x has width * ratio bins, y has height * ratio bins.
        a, b = outs[0], outs[1]
        return (a, b) if a.shape[-1] <= b.shape[-1] else (b, a)

    def estimate(self, requests: Sequence[PoseRequest]) -> list[list[np.ndarray | None]]:
        crops: list[np.ndarray] = []
        meta: list[tuple[int, int, np.ndarray, int, int]] = []
        out: list[list[np.ndarray | None]] = [[None] * len(boxes) for _f, boxes in requests]
        for ri, (frame, boxes) in enumerate(requests):
            fh, fw = frame.image.shape[:2]
            for bi, b in enumerate(boxes):
                bpx = (b[0] * fw, b[1] * fh, b[2] * fw, b[3] * fh)
                fwd, inv = _box_affine(bpx, self.in_w, self.in_h)
                crop = cv2.warpAffine(frame.image, fwd, (self.in_w, self.in_h), flags=cv2.INTER_LINEAR)
                rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32)
                crops.append(((rgb - RTM_MEAN) / RTM_STD).transpose(2, 0, 1))
                meta.append((ri, bi, inv, fw, fh))
        if not crops:
            return out
        batch = np.ascontiguousarray(np.stack(crops))
        if self.fixed_batch is not None:
            xs, ys = [], []
            step = self.fixed_batch
            for i in range(0, len(batch), step):
                chunk = batch[i : i + step]
                if len(chunk) < step:
                    chunk = np.concatenate([chunk, np.zeros((step - len(chunk), *chunk.shape[1:]), dtype=chunk.dtype)])
                sx, sy = self._run(chunk)
                xs.append(sx)
                ys.append(sy)
            simcc_x = np.concatenate(xs)[: len(batch)]
            simcc_y = np.concatenate(ys)[: len(batch)]
        else:
            simcc_x, simcc_y = self._run(batch)
        for k, (ri, bi, inv, fw, fh) in enumerate(meta):
            coords, scores = decode_simcc(simcc_x[k], simcc_y[k])
            pts = np.c_[coords, np.ones(len(coords))] @ inv.T
            kps = np.zeros((17, 3), dtype=float)
            kps[:, 0] = pts[:17, 0] / fw
            kps[:, 1] = pts[:17, 1] / fh
            kps[:, 2] = scores[:17]
            out[ri][bi] = kps
        return out


class MediaPipePose:
    name = "mediapipe"

    def __init__(self) -> None:
        import mediapipe as mp  # optional dependency

        solutions = getattr(mp, "solutions", None)
        if solutions is None or not hasattr(solutions, "pose"):
            raise ImportError("this mediapipe build has no legacy 'solutions.pose' API")
        self._pose = solutions.pose.Pose(static_image_mode=True, model_complexity=1, enable_segmentation=False)

    def estimate(self, requests: Sequence[PoseRequest]) -> list[list[np.ndarray | None]]:
        out: list[list[np.ndarray | None]] = []
        for frame, boxes in requests:
            fh, fw = frame.image.shape[:2]
            res: list[np.ndarray | None] = []
            for b in boxes:
                x1, y1 = int(max(0, (b[0] - 0.1 * (b[2] - b[0])) * fw)), int(max(0, (b[1] - 0.05 * (b[3] - b[1])) * fh))
                x2, y2 = int(min(fw, (b[2] + 0.1 * (b[2] - b[0])) * fw)), int(min(fh, (b[3] + 0.05 * (b[3] - b[1])) * fh))
                if x2 - x1 < 8 or y2 - y1 < 16:
                    res.append(None)
                    continue
                crop = cv2.cvtColor(frame.image[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
                r = self._pose.process(crop)
                if not r.pose_landmarks:
                    res.append(None)
                    continue
                lm = r.pose_landmarks.landmark
                kps = np.zeros((17, 3), dtype=float)
                for ci, mi in enumerate(MEDIAPIPE_TO_COCO):
                    kps[ci] = ((x1 + lm[mi].x * (x2 - x1)) / fw, (y1 + lm[mi].y * (y2 - y1)) / fh, float(lm[mi].visibility))
                res.append(kps)
            out.append(res)
        return out


def create_pose(settings: Any) -> PoseEstimator:
    kind = settings.pose
    if kind == "sim":
        return SimPose(settings.sim_seed)
    if kind == "none":
        return NullPose()
    try:
        if kind == "onnx":
            return OnnxTopDownPose(settings.model_path(settings.pose_model, "rtmpose-m.onnx"))
        if kind == "mediapipe":
            return MediaPipePose()
    except (ImportError, FileNotFoundError, OSError, ValueError) as exc:
        log.warning("pose backend %r unavailable (%s); continuing without pose", kind, exc)
    return NullPose()
