"""Employee vs customer classification (CV-FR-21).

Two layers:

1. **Per-crop evidence** – a log-odds score that the person is an employee, from one of:
   :class:`SiglipRoleHead` (SigLIP 2 image embedding + logistic head ``W, b`` from an ``.npz``,
   needs ``transformers``), :class:`OnnxEmbeddingRoleHead` (any ONNX image encoder + the same
   head), :class:`UniformColorRole` (fraction of uniform-coloured pixels in the torso, HSV ranges
   from ``EDGE_UNIFORM_COLORS``; the default is the demo's dark green uniform) or
   :class:`NullRole`.
2. **Track-level fusion** – :class:`RoleFusion` adds a zone prior in log-odds space (``+w`` in
   staff-only / work / counter / break-room zones, ``-0.5 w`` in queue / seating zones, with
   ``w = EdgeSettings.zone_prior_weight``) and keeps the running mean of the fused logits over
   the track's life. The role stays ``unknown`` until 3 observations, switches with hysteresis
   (``p >= 0.6`` employee, ``p <= 0.4`` customer) and locks once the confidence reaches
   ``role_lock_confidence`` after at least 10 observations. A manager's correction is
   ``manual`` and is never overridden. Until locked the runtime re-evaluates evidence every
   :data:`EVIDENCE_EVERY_N_FRAMES` analysed frames.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np
from cctv_contracts.config import EdgeSettings
from cctv_contracts.enums import LabelSource, PersonRole, ZoneType

from .types import Box, Frame, box_to_pixels

log = logging.getLogger(__name__)

MIN_OBSERVATIONS = 3
LOCK_MIN_OBSERVATIONS = 10
EMPLOYEE_ENTER_P = 0.6
CUSTOMER_ENTER_P = 0.4
EVIDENCE_EVERY_N_FRAMES = 3

STAFF_ZONE_TYPES = frozenset({ZoneType.STAFF_ONLY, ZoneType.WORK, ZoneType.COUNTER, ZoneType.BREAK_ROOM})
CUSTOMER_ZONE_TYPES = frozenset({ZoneType.QUEUE, ZoneType.SEATING})

RoleRequest = tuple[Frame, list[Box]]


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def zone_prior(zone_types: Iterable[ZoneType], weight: float) -> float:
    types = set(zone_types)
    if types & STAFF_ZONE_TYPES:
        return weight
    if types & CUSTOMER_ZONE_TYPES:
        return -0.5 * weight
    return 0.0


class RoleBackend(Protocol):
    name: str

    def evidence(self, requests: Sequence[RoleRequest]) -> list[list[float | None]]:
        """Employee log-odds per box (``None`` = no evidence, e.g. crop too small)."""
        ...


class NullRole:
    name = "none"

    def evidence(self, requests: Sequence[RoleRequest]) -> list[list[float | None]]:
        return [[None] * len(boxes) for _f, boxes in requests]


def torso_crop(image: np.ndarray, box: Box) -> np.ndarray | None:
    """Chest region of a person box (the box includes the head)."""
    h, w = image.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    tb = (x1 + 0.3 * bw, y1 + 0.17 * bh, x2 - 0.3 * bw, y1 + 0.45 * bh)
    px1, py1, px2, py2 = box_to_pixels(tb, w, h)
    if px2 - px1 < 2 or py2 - py1 < 2:
        return None
    return image[py1:py2, px1:px2]


class UniformColorRole:
    """Uniform colour match in the torso region (fallback when no learned head is installed)."""

    name = "color"

    def __init__(self, colors: Sequence[Any]) -> None:
        self._ranges: list[tuple[np.ndarray, np.ndarray]] = []
        for c in colors:
            lo = np.array(c.lower, dtype=np.uint8)
            hi = np.array(c.upper, dtype=np.uint8)
            if lo[0] <= hi[0]:
                self._ranges.append((lo, hi))
            else:  # hue wraps around 180 (red)
                self._ranges.append((lo, np.array([179, hi[1], hi[2]], dtype=np.uint8)))
                self._ranges.append((np.array([0, lo[1], lo[2]], dtype=np.uint8), hi))

    def fraction(self, crop: np.ndarray) -> float:
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
        for lo, hi in self._ranges:
            mask |= cv2.inRange(hsv, lo, hi)
        return float(np.count_nonzero(mask)) / float(mask.size)

    @staticmethod
    def logit_from_fraction(frac: float) -> float:
        """0.05 -> -2.0 ... 0.45 -> +3.0, clamped (linear in between)."""
        lo_f, hi_f, lo_l, hi_l = 0.05, 0.45, -2.0, 3.0
        if frac <= lo_f:
            return lo_l
        if frac >= hi_f:
            return hi_l
        return lo_l + (frac - lo_f) * (hi_l - lo_l) / (hi_f - lo_f)

    def evidence(self, requests: Sequence[RoleRequest]) -> list[list[float | None]]:
        out: list[list[float | None]] = []
        for frame, boxes in requests:
            res: list[float | None] = []
            for b in boxes:
                crop = torso_crop(frame.image, b)
                res.append(None if crop is None else self.logit_from_fraction(self.fraction(crop)))
            out.append(res)
        return out


class _LogisticHead:
    """``role_head.npz`` from ``ml/role_classifier/train_head.py``: ``W (D,)``, ``b``,
    ``embedding_dim``, ``model_id``, ``metrics`` (JSON)."""

    def __init__(self, path: Path) -> None:
        with np.load(path, allow_pickle=False) as data:
            self.w = np.asarray(data["W"], dtype=np.float32).reshape(-1)
            self.b = float(np.asarray(data["b"]).reshape(-1)[0])
            self.dim = int(np.asarray(data["embedding_dim"]).reshape(-1)[0]) if "embedding_dim" in data.files else int(self.w.shape[0])
            self.model_id = str(data["model_id"]) if "model_id" in data.files else None
        if self.dim != self.w.shape[0]:
            raise ValueError(f"role head: embedding_dim {self.dim} != len(W) {self.w.shape[0]}")

    def __call__(self, emb: np.ndarray) -> float:
        e = emb.reshape(-1).astype(np.float32)
        if e.shape[0] != self.w.shape[0]:
            raise ValueError(f"role head expects {self.w.shape[0]}-d embeddings, got {e.shape[0]}")
        n = float(np.linalg.norm(e))
        if n > 0:
            e = e / n
        return float(e @ self.w + self.b)


def _person_crop(image: np.ndarray, box: Box, size: int, min_w: int = 8, min_h: int = 16) -> np.ndarray | None:
    h, w = image.shape[:2]
    px1, py1, px2, py2 = box_to_pixels(box, w, h)
    if px2 - px1 < min_w or py2 - py1 < min_h:
        return None
    crop = image[py1:py2, px1:px2]
    # Pad to square (keep aspect) then resize.
    ch, cw = crop.shape[:2]
    side = max(ch, cw)
    canvas = np.zeros((side, side, 3), dtype=np.uint8)
    canvas[(side - ch) // 2 : (side - ch) // 2 + ch, (side - cw) // 2 : (side - cw) // 2 + cw] = crop
    return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA)


class OnnxEmbeddingRoleHead:
    """SigLIP 2 vision ONNX export (``ml/role_classifier/export_siglip_onnx.py``) + logistic head.

    Input ``pixel_values`` (B, 3, S, S), output ``embeddings`` (already L2-normalized). The sidecar
    ``<model>.json`` gives ``input_size``, ``mean``, ``std`` and ``color``; SigLIP defaults
    (224, 0.5, 0.5, RGB) are used without it.
    """

    name = "onnx"

    def __init__(self, model_path: Path, head_path: Path | None) -> None:
        import onnxruntime as ort

        from .detector import select_providers

        if not model_path.exists():
            raise FileNotFoundError(f"role encoder not found: {model_path}")
        if head_path is not None and not head_path.exists():
            raise FileNotFoundError(f"role head not found: {head_path}")
        side = model_path.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        size = meta.get("input_size", 224)
        self.size = int(size[0] if isinstance(size, (list, tuple)) else size)
        self.mean = np.asarray(meta.get("mean", [0.5, 0.5, 0.5]), dtype=np.float32)
        self.std = np.asarray(meta.get("std", [0.5, 0.5, 0.5]), dtype=np.float32)
        self.rgb = str(meta.get("color", "RGB")).upper() == "RGB"
        self.model_id = meta.get("model_id")
        self.session = ort.InferenceSession(str(model_path), providers=select_providers(ort.get_available_providers()))
        inp = self.session.get_inputs()[0]
        names = [i.name for i in self.session.get_inputs()]
        self.input_name = "pixel_values" if "pixel_values" in names else inp.name
        outs = [o.name for o in self.session.get_outputs()]
        self.output_name = "embeddings" if "embeddings" in outs else outs[0]
        self.fixed_batch = inp.shape[0] if isinstance(inp.shape[0], int) and inp.shape[0] > 0 else None
        self.head = _LogisticHead(head_path) if head_path is not None else None

    def _tensor(self, crop: np.ndarray) -> np.ndarray:
        img = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB) if self.rgb else crop
        x = img.astype(np.float32) / 255.0
        return ((x - self.mean) / self.std).transpose(2, 0, 1)

    def embed_boxes(self, image: np.ndarray, boxes: Sequence[Box]) -> list[np.ndarray | None]:
        """L2-normalized embeddings of the crops (``None`` for crops that are too small)."""
        tensors: list[np.ndarray] = []
        idx: list[int] = []
        for i, b in enumerate(boxes):
            crop = _person_crop(image, b, self.size, min_w=4, min_h=4)
            if crop is not None:
                tensors.append(self._tensor(crop))
                idx.append(i)
        out: list[np.ndarray | None] = [None] * len(boxes)
        if not tensors:
            return out
        batch = np.ascontiguousarray(np.stack(tensors))
        if self.fixed_batch == 1:
            embs = [self.session.run([self.output_name], {self.input_name: batch[i : i + 1]})[0][0] for i in range(len(batch))]
        else:
            embs = list(self.session.run([self.output_name], {self.input_name: batch})[0])
        for i, e in zip(idx, embs, strict=True):
            v = np.asarray(e, dtype=np.float32).reshape(-1)
            n = float(np.linalg.norm(v))
            out[i] = v / n if n > 0 else v
        return out

    def evidence(self, requests: Sequence[RoleRequest]) -> list[list[float | None]]:
        out: list[list[float | None]] = []
        for frame, boxes in requests:
            embs = self.embed_boxes(frame.image, boxes)
            out.append([None if (e is None or self.head is None) else self.head(e) for e in embs])
        return out


class SiglipRoleHead:
    """SigLIP 2 (``transformers``) image embeddings + logistic head."""

    name = "siglip"

    def __init__(self, model_name: str, head_path: Path) -> None:
        import torch  # optional
        from transformers import AutoModel, AutoProcessor  # optional

        if not head_path.exists():
            raise FileNotFoundError(f"role head not found: {head_path}")
        self._torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.processor = AutoProcessor.from_pretrained(model_name)
        self.model = AutoModel.from_pretrained(model_name).to(self.device).eval()
        self.head = _LogisticHead(head_path)

    def evidence(self, requests: Sequence[RoleRequest]) -> list[list[float | None]]:
        out: list[list[float | None]] = [[None] * len(b) for _f, b in requests]
        crops: list[np.ndarray] = []
        index: list[tuple[int, int]] = []
        for ri, (frame, boxes) in enumerate(requests):
            for bi, b in enumerate(boxes):
                crop = _person_crop(frame.image, b, 224)
                if crop is not None:
                    crops.append(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
                    index.append((ri, bi))
        if not crops:
            return out
        with self._torch.no_grad():
            inputs = self.processor(images=crops, return_tensors="pt").to(self.device)
            feats = self.model.get_image_features(**inputs).float().cpu().numpy()
        for (ri, bi), emb in zip(index, feats, strict=True):
            out[ri][bi] = self.head(emb)
        return out


class RoleFusion:
    """Track-level employee/customer state (see the module docstring for the rules)."""

    __slots__ = ("frames_since_eval", "locked", "logit_sum", "manual", "model_observations", "observations", "p_employee", "role")

    def __init__(self) -> None:
        self.observations = 0
        self.model_observations = 0
        self.logit_sum = 0.0
        self.role = PersonRole.UNKNOWN
        self.p_employee = 0.5
        self.locked = False
        self.manual = False
        self.frames_since_eval = EVIDENCE_EVERY_N_FRAMES  # evaluate on the first frame

    @property
    def source(self) -> LabelSource:
        if self.manual:
            return LabelSource.MANUAL
        return LabelSource.MODEL if self.model_observations > 0 else LabelSource.ZONE_PRIOR

    @property
    def confidence(self) -> float:
        if self.manual:
            return 1.0
        if self.role is PersonRole.EMPLOYEE:
            return self.p_employee
        if self.role is PersonRole.CUSTOMER:
            return 1.0 - self.p_employee
        return 0.0

    def needs_evidence(self) -> bool:
        """True when the runtime should compute crop evidence on this frame."""
        if self.manual or self.locked:
            return False
        self.frames_since_eval += 1
        if self.frames_since_eval >= EVIDENCE_EVERY_N_FRAMES:
            self.frames_since_eval = 0
            return True
        return False

    def observe(self, model_logit: float | None, zone_types: Iterable[ZoneType], settings: EdgeSettings) -> None:
        if self.manual or self.locked:
            return
        prior = zone_prior(zone_types, settings.zone_prior_weight)
        if model_logit is None and prior == 0.0:
            return  # no evidence at all
        fused = (model_logit or 0.0) + prior
        self.observations += 1
        if model_logit is not None:
            self.model_observations += 1
        self.logit_sum += fused
        self.p_employee = sigmoid(self.logit_sum / self.observations)
        if self.observations >= MIN_OBSERVATIONS:
            if self.role is not PersonRole.EMPLOYEE and self.p_employee >= EMPLOYEE_ENTER_P:
                self.role = PersonRole.EMPLOYEE
            elif self.role is not PersonRole.CUSTOMER and self.p_employee <= CUSTOMER_ENTER_P:
                self.role = PersonRole.CUSTOMER
        if (
            self.observations >= LOCK_MIN_OBSERVATIONS
            and self.role is not PersonRole.UNKNOWN
            and self.confidence >= settings.role_lock_confidence
        ):
            self.locked = True

    def set_manual(self, role: PersonRole) -> None:
        self.manual = True
        self.locked = True
        self.role = role
        self.p_employee = 1.0 if role is PersonRole.EMPLOYEE else 0.0 if role is PersonRole.CUSTOMER else 0.5


def create_role_backend(settings: Any) -> RoleBackend:
    kind = settings.role
    if kind == "none":
        return NullRole()
    head = settings.model_path(settings.role_head, "role_head.npz")
    try:
        if kind == "siglip":
            return SiglipRoleHead(settings.role_model or "google/siglip2-base-patch16-224", head)
        if kind == "onnx":
            return OnnxEmbeddingRoleHead(settings.model_path(settings.role_model, "siglip2-vision.onnx"), head)
    except (ImportError, FileNotFoundError, OSError, ValueError, KeyError) as exc:
        log.warning("role backend %r unavailable (%s); using the uniform colour classifier", kind, exc)
    return UniformColorRole(settings.uniform_colors)
