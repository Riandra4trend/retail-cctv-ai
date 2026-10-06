"""Object detection backends.

All backends return :class:`~edge_agent.perception.types.Detection` objects with *canonical*
class names (:data:`~edge_agent.perception.types.CANONICAL_CLASSES`): ``person, phone, cup,
glass, plate, food, tray, bag, laptop, packaging, tablet``. Pretrained COCO models are mapped
with :data:`COCO_TO_CANONICAL`; fine-tuned models should simply use the canonical names.

Backends
--------
* :class:`OnnxDetrBackend` – an RF-DETR ONNX export run with ONNX Runtime. Input ``B x 3 x H x W``
  (RGB, ImageNet-normalized, plain square resize), outputs boxes ``(B, Q, 4)`` as normalized
  ``cx, cy, w, h`` and class logits ``(B, Q, C)`` (sigmoid, top-k over ``Q * C``, threshold).
  Execution providers are TensorRT -> CUDA -> CPU, filtered by what the installed runtime
  offers. Models exported with a fixed batch of 1 are run in a loop. Class names come from
  ``<model>.classes.json`` (a list, or a ``{"index": "name"}`` object).
* :class:`RFDETRBackend` – the ``rfdetr`` PyTorch package (optional dependency).
* :class:`SimDetector` – simulator ground truth with realistic noise (box jitter, ~3 % misses,
  rare single-frame false positives, the POS tablet occasionally mistaken for a phone).

Thresholding (:func:`split_detections`) keeps persons down to a low score for the tracker's
second association stage; ``EdgeSettings.detection_confidence`` / ``phone_confidence`` are the
per-class confidence thresholds and ``min_person_height`` drops tiny person boxes.
"""

from __future__ import annotations

import json
import logging
import time
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np
from cctv_contracts.config import EdgeSettings

from .types import CANONICAL_CLASSES, Detection, Frame, clip_box

log = logging.getLogger(__name__)

# Lowest score passed to the tracker (ByteTrack second stage uses 0.1 .. high threshold).
TRACKER_LOW_SCORE = 0.1

COCO_TO_CANONICAL: dict[str, str] = {
    "person": "person",
    "cell phone": "phone",
    "mobile phone": "phone",
    "phone": "phone",
    "cup": "cup",
    "wine glass": "glass",
    "bottle": "cup",  # a drink container; treated like a cup for drinking / outside food
    "bowl": "plate",
    "plate": "plate",
    "sandwich": "food",
    "pizza": "food",
    "donut": "food",
    "cake": "food",
    "hot dog": "food",
    "banana": "food",
    "apple": "food",
    "orange": "food",
    "broccoli": "food",
    "carrot": "food",
    "handbag": "bag",
    "backpack": "bag",
    "suitcase": "bag",
    "laptop": "laptop",
}

# COCO category names indexed by the 91-entry id space used by DETR-family models.
COCO91: tuple[str | None, ...] = (
    None, "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat",
    "traffic light", "fire hydrant", None, "stop sign", "parking meter", "bench", "bird", "cat", "dog",
    "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", None, "backpack", "umbrella", None,
    None, "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite",
    "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle", None,
    "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed",
    None, "dining table", None, None, "toilet", None, "tv", "laptop", "mouse", "remote", "keyboard",
    "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", None, "book", "clock", "vase",
    "scissors", "teddy bear", "hair drier", "toothbrush",
)

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def canonical_name(name: str | None) -> str | None:
    """Map a model class name to a canonical class (``None`` = not used by the product)."""
    if not name:
        return None
    n = " ".join(name.strip().lower().replace("_", " ").split())
    if n in CANONICAL_CLASSES:
        return n
    if n in ("store packaging", "store_packaging", "takeaway packaging"):
        return "packaging"
    return COCO_TO_CANONICAL.get(n)


class Detector(Protocol):
    name: str

    def detect(self, frames: Sequence[Frame]) -> list[list[Detection]]:
        """Detect objects in each frame (``frame.image`` is already privacy-masked)."""
        ...


@dataclass(slots=True)
class SplitDetections:
    persons: np.ndarray  # (N, 5) [x1, y1, x2, y2, score] for the tracker
    person_dets: list[Detection]
    objects: list[Detection]


def split_detections(dets: Sequence[Detection], settings: EdgeSettings) -> SplitDetections:
    """Apply per-class thresholds; persons are kept down to the tracker's low score."""
    persons: list[Detection] = []
    objects: list[Detection] = []
    for d in dets:
        if d.cls == "person":
            if d.score >= TRACKER_LOW_SCORE and d.height >= settings.min_person_height and d.width > 0:
                persons.append(d)
        elif d.cls == "phone":
            if d.score >= settings.phone_confidence:
                objects.append(d)
        elif d.score >= settings.detection_confidence:
            objects.append(d)
    arr = np.array([[*p.box, p.score] for p in persons], dtype=float).reshape(-1, 5)
    return SplitDetections(persons=arr, person_dets=persons, objects=objects)


# ---------------------------------------------------------------------------------------------
# ONNX Runtime (RF-DETR export)
# ---------------------------------------------------------------------------------------------


def select_providers(available: Sequence[str], cache_dir: Path | None = None) -> list[Any]:
    """TensorRT -> CUDA -> CPU, keeping only what the installed onnxruntime offers."""
    out: list[Any] = []
    if "TensorrtExecutionProvider" in available:
        opts: dict[str, Any] = {"trt_fp16_enable": True}
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)
            opts.update({"trt_engine_cache_enable": True, "trt_engine_cache_path": str(cache_dir)})
        out.append(("TensorrtExecutionProvider", opts))
    if "CUDAExecutionProvider" in available:
        out.append("CUDAExecutionProvider")
    out.append("CPUExecutionProvider")
    return out


def load_class_names(model_path: Path) -> list[str | None]:
    """``<model>.classes.json`` (list or ``{"0": "person"}``); COCO-91 when missing."""
    candidates = [model_path.with_suffix(".classes.json"), model_path.parent / (model_path.name + ".classes.json")]
    for path in candidates:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) if x is not None else None for x in data]
            if isinstance(data, dict):
                size = max(int(k) for k in data) + 1 if data else 0
                names: list[str | None] = [None] * size
                for k, v in data.items():
                    names[int(k)] = str(v)
                return names
            raise ValueError(f"{path}: expected a list or an object of class names")
    log.warning("no class names file next to %s; assuming COCO-91 class ids", model_path)
    return list(COCO91)


def decode_detr(
    boxes: np.ndarray,
    logits: np.ndarray,
    class_names: Sequence[str | None],
    *,
    min_score: float = TRACKER_LOW_SCORE,
    num_select: int = 300,
) -> list[Detection]:
    """Decode one image of DETR outputs (``boxes (Q,4)`` cxcywh normalized, ``logits (Q,C)``).

    Mirrors RF-DETR's post-processing: sigmoid scores, top-``num_select`` over all
    query/class pairs, then a score threshold. Unknown / unmapped classes are dropped.
    """
    boxes = np.asarray(boxes, dtype=np.float32).reshape(-1, 4)
    logits = np.asarray(logits, dtype=np.float32)
    _q, c = logits.shape
    prob = 1.0 / (1.0 + np.exp(-np.clip(logits, -50, 50)))
    flat = prob.reshape(-1)
    k = min(num_select, flat.size)
    if k <= 0:
        return []
    top = np.argpartition(-flat, k - 1)[:k]
    top = top[np.argsort(-flat[top])]
    out: list[Detection] = []
    for idx in top:
        score = float(flat[idx])
        if score < min_score:
            break
        qi, ci = divmod(int(idx), c)
        name = canonical_name(class_names[ci] if ci < len(class_names) else None)
        if name is None:
            continue
        cx, cy, w, h = (float(v) for v in boxes[qi])
        box = clip_box((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        if box[2] - box[0] <= 0 or box[3] - box[1] <= 0:
            continue
        out.append(Detection(name, score, box))
    return out


class OnnxDetrBackend:
    name = "onnx"

    def __init__(
        self,
        model_path: Path,
        *,
        size: int = 560,
        min_score: float = TRACKER_LOW_SCORE,
        cache_dir: Path | None = None,
    ) -> None:
        import onnxruntime as ort  # optional at import time of this module

        if not model_path.exists():
            raise FileNotFoundError(f"detector model not found: {model_path}")
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers = select_providers(ort.get_available_providers(), cache_dir)
        self.session = ort.InferenceSession(str(model_path), sess_options=so, providers=providers)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = list(inp.shape)
        self.fixed_batch = shape[0] if isinstance(shape[0], int) and shape[0] > 0 else None
        hw = [s for s in shape[2:4] if isinstance(s, int) and s > 0]
        self.size = (hw[0], hw[1]) if len(hw) == 2 else (size, size)
        outs = self.session.get_outputs()
        self._boxes_idx, self._logits_idx = self._find_outputs(outs)
        self.class_names = load_class_names(model_path)
        self.min_score = min_score
        log.info(
            "ONNX detector loaded",
            extra={"model": str(model_path), "providers": self.session.get_providers(), "input": shape},
        )

    @staticmethod
    def _find_outputs(outs: Sequence[Any]) -> tuple[int, int]:
        boxes_idx = logits_idx = -1
        for i, o in enumerate(outs):
            last = o.shape[-1] if o.shape else None
            lname = o.name.lower()
            if (last == 4 or "box" in lname or "det" in lname) and boxes_idx < 0:
                boxes_idx = i
                continue
            if logits_idx < 0:
                logits_idx = i
        if boxes_idx < 0 or logits_idx < 0:
            raise ValueError("could not identify boxes/logits outputs of the ONNX detector")
        return boxes_idx, logits_idx

    def _preprocess(self, image: np.ndarray) -> np.ndarray:
        h, w = self.size
        rgb = cv2.cvtColor(cv2.resize(image, (w, h), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        x = rgb.astype(np.float32) / 255.0
        x = (x - IMAGENET_MEAN) / IMAGENET_STD
        return np.ascontiguousarray(x.transpose(2, 0, 1))

    def _run(self, batch: np.ndarray) -> list[list[Detection]]:
        outs = self.session.run(None, {self.input_name: batch})
        boxes = outs[self._boxes_idx]
        logits = outs[self._logits_idx]
        return [decode_detr(boxes[i], logits[i], self.class_names, min_score=self.min_score) for i in range(batch.shape[0])]

    def detect(self, frames: Sequence[Frame]) -> list[list[Detection]]:
        if not frames:
            return []
        tensors = np.stack([self._preprocess(f.image) for f in frames])
        if self.fixed_batch == 1 or (self.fixed_batch is not None and self.fixed_batch != len(frames)):
            results: list[list[Detection]] = []
            for i in range(len(frames)):
                results.extend(self._run(tensors[i : i + 1]))
            return results
        return self._run(tensors)


# ---------------------------------------------------------------------------------------------
# rfdetr (PyTorch)
# ---------------------------------------------------------------------------------------------


class RFDETRBackend:
    name = "rfdetr"

    def __init__(self, model_path: Path | None, *, size: int = 560, min_score: float = TRACKER_LOW_SCORE) -> None:
        import rfdetr  # optional dependency

        variant = "RFDETRBase"
        if model_path is not None:
            stem = model_path.stem.lower()
            for key, cls_name in (("nano", "RFDETRNano"), ("small", "RFDETRSmall"), ("medium", "RFDETRMedium"), ("large", "RFDETRLarge")):
                if key in stem and hasattr(rfdetr, cls_name):
                    variant = cls_name
        cls = getattr(rfdetr, variant)
        kwargs: dict[str, Any] = {"resolution": size}
        if model_path is not None and model_path.exists():
            kwargs["pretrain_weights"] = str(model_path)
        self.model = cls(**kwargs)
        try:
            self.model.optimize_for_inference()
        except Exception as exc:  # older versions / CPU-only torch builds
            log.info("rfdetr optimize_for_inference unavailable: %s", exc)
        names = getattr(self.model, "class_names", None) or {}
        if isinstance(names, dict):
            size_n = max(int(k) for k in names) + 1 if names else 0
            self.class_names: list[str | None] = [None] * size_n
            for k, v in names.items():
                self.class_names[int(k)] = v
        else:
            self.class_names = list(names) or list(COCO91)
        self.min_score = min_score

    def detect(self, frames: Sequence[Frame]) -> list[list[Detection]]:
        if not frames:
            return []
        images = [cv2.cvtColor(f.image, cv2.COLOR_BGR2RGB) for f in frames]
        preds = self.model.predict(images, threshold=self.min_score)
        if not isinstance(preds, list):
            preds = [preds]
        out: list[list[Detection]] = []
        for f, det in zip(frames, preds, strict=True):
            res: list[Detection] = []
            xyxy = np.asarray(det.xyxy, dtype=float).reshape(-1, 4)
            conf = np.asarray(det.confidence, dtype=float).reshape(-1)
            cls_ids = np.asarray(det.class_id, dtype=int).reshape(-1)
            for b, s, c in zip(xyxy, conf, cls_ids, strict=True):
                name = canonical_name(self.class_names[c] if 0 <= c < len(self.class_names) else None)
                if name is None:
                    continue
                box = clip_box((b[0] / f.width, b[1] / f.height, b[2] / f.width, b[3] / f.height))
                res.append(Detection(name, float(s), box))
            out.append(res)
        return out


# ---------------------------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------------------------


class SimDetector:
    """Ground truth from ``frame.meta["gt"]`` (see :mod:`edge_agent.sim.render`) plus noise."""

    name = "sim"

    def __init__(
        self,
        seed: int = 42,
        *,
        miss_rate: float = 0.03,
        fp_rate: float = 0.01,
        jitter: float = 0.02,
        tablet_as_phone_rate: float = 0.3,
    ) -> None:
        self.seed = seed
        self.miss_rate = miss_rate
        self.fp_rate = fp_rate
        self.jitter = jitter
        self.tablet_as_phone_rate = tablet_as_phone_rate
        self._rngs: dict[str, np.random.Generator] = {}

    def _rng(self, key: str) -> np.random.Generator:
        rng = self._rngs.get(key)
        if rng is None:
            rng = np.random.default_rng((self.seed * 1_000_003) ^ zlib.crc32(key.encode()))
            self._rngs[key] = rng
        return rng

    def _jitter_all(self, rng: np.random.Generator, boxes: np.ndarray) -> list[tuple[float, float, float, float]]:
        if len(boxes) == 0:
            return []
        wh = np.repeat(boxes[:, 2:4] - boxes[:, 0:2], 2, axis=1)[:, [0, 2, 1, 3]]
        jit = boxes + rng.normal(0.0, self.jitter, boxes.shape) * wh
        x1 = np.clip(np.minimum(jit[:, 0], jit[:, 2]), 0.0, 1.0)
        x2 = np.clip(np.maximum(jit[:, 0], jit[:, 2]), 0.0, 1.0)
        y1 = np.clip(np.minimum(jit[:, 1], jit[:, 3]), 0.0, 1.0)
        y2 = np.clip(np.maximum(jit[:, 1], jit[:, 3]), 0.0, 1.0)
        return [tuple(r) for r in np.stack([x1, y1, x2, y2], axis=1).tolist()]  # type: ignore[misc]

    def detect(self, frames: Sequence[Frame]) -> list[list[Detection]]:
        out: list[list[Detection]] = []
        for f in frames:
            gt = f.meta.get("gt") if f.meta else None
            if not gt:
                out.append([])
                continue
            rng = self._rng(str(f.camera_id))
            dets: list[Detection] = []
            persons = gt.get("persons", [])
            if persons:
                boxes = np.array([p["box"] for p in persons], dtype=float)
                keep = rng.random(len(persons)) >= self.miss_rate
                vis = np.array([float(p.get("visible", 1.0)) for p in persons])
                scores = np.clip(0.6 + 0.35 * vis + rng.normal(0.0, 0.04, len(persons)), 0.3, 0.98).tolist()
                jittered = self._jitter_all(rng, boxes)
                for k in range(len(persons)):
                    if keep[k]:
                        dets.append(Detection("person", scores[k], jittered[k]))
            objects = gt.get("objects", [])
            if objects:
                boxes = np.array([o["box"] for o in objects], dtype=float)
                draws = rng.random((len(objects), 3)).tolist()
                jittered = self._jitter_all(rng, boxes)
                for k, o in enumerate(objects):
                    cls = o["cls"]
                    u_keep, u_score, u_extra = draws[k]
                    if cls == "tablet":
                        dets.append(Detection("tablet", 0.6 + 0.3 * u_score, jittered[k]))
                        if u_extra < self.tablet_as_phone_rate:
                            dets.append(Detection("phone", 0.35 + 0.25 * u_keep, jittered[k]))
                        continue
                    if u_keep < 2 * self.miss_rate:
                        continue
                    dets.append(Detection(cls, 0.5 + 0.42 * u_score, jittered[k]))
            if rng.random() < self.fp_rate:
                cx, cy = rng.uniform(0.1, 0.9), rng.uniform(0.3, 0.9)
                h = rng.uniform(0.08, 0.25)
                dets.append(Detection("person", float(rng.uniform(0.36, 0.5)), clip_box((cx - h * 0.2, cy - h, cx + h * 0.2, cy))))
            if rng.random() < self.fp_rate:
                cx, cy = rng.uniform(0.05, 0.95), rng.uniform(0.2, 0.95)
                dets.append(Detection("phone", float(rng.uniform(0.32, 0.5)), clip_box((cx - 0.01, cy - 0.015, cx + 0.01, cy + 0.015))))
            out.append(dets)
        return out


# ---------------------------------------------------------------------------------------------
# Factory & timing
# ---------------------------------------------------------------------------------------------


class TimedDetector:
    """Wraps a detector and records per-call latency (ms) for p50/p95 reporting."""

    def __init__(self, inner: Detector, window: int = 512) -> None:
        self.inner = inner
        self.name = inner.name
        self._lat: list[float] = []
        self._window = window

    def detect(self, frames: Sequence[Frame]) -> list[list[Detection]]:
        t0 = time.perf_counter()
        try:
            return self.inner.detect(frames)
        finally:
            if frames:
                self._lat.append((time.perf_counter() - t0) * 1000.0)
                if len(self._lat) > self._window:
                    del self._lat[: len(self._lat) - self._window]

    def percentiles(self) -> tuple[float | None, float | None]:
        if not self._lat:
            return None, None
        arr = np.asarray(self._lat)
        return float(np.percentile(arr, 50)), float(np.percentile(arr, 95))


def create_detector(settings: Any, *, seed: int | None = None) -> Detector:
    """Build the configured detector (``EDGE_DETECTOR``) with explicit, logged fallbacks.

    ``rfdetr`` falls back to the ONNX backend when the PyTorch package is missing; a missing
    ONNX model is a hard error (there is no meaningful detector to fall back to on real video).
    """
    kind = settings.detector
    if kind == "sim":
        return SimDetector(seed if seed is not None else settings.sim_seed)
    model = settings.model_path(settings.detector_model, "rfdetr-medium-store.onnx")
    cache_dir = settings.models_dir / "trt_cache"
    if kind == "rfdetr":
        try:
            pth = Path(settings.detector_model) if settings.detector_model and not str(settings.detector_model).endswith(".onnx") else None
            return RFDETRBackend(pth, size=settings.detector_size)
        except ImportError:
            log.warning("rfdetr/torch not installed; falling back to the ONNX detector backend")
    return OnnxDetrBackend(model, size=settings.detector_size, cache_dir=cache_dir)
