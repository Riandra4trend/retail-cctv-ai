"""Detection metrics in pure NumPy (no pycocotools dependency).

* ``match_detections`` – greedy score-ordered matching at an IoU threshold.
* ``precision_recall_at`` – precision/recall at a confidence threshold (what the edge deploys).
* ``average_precision`` – COCO-style 101-point interpolated AP; ``coco_map`` averages AP@[.50:.95].
* ``prd_acceptance`` – PRD NFR checks: person recall >= 95 %, phone precision >= 85 % / recall >= 75 %.

Boxes are ``[x1, y1, x2, y2]`` in any consistent unit.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np


@dataclass
class ImagePrediction:
    boxes: np.ndarray  # (N, 4)
    scores: np.ndarray  # (N,)
    labels: Sequence[str]


@dataclass
class ImageTruth:
    boxes: np.ndarray  # (M, 4)
    labels: Sequence[str]
    # Optional per-box flag (e.g. "inside a covered zone"); boxes with False are ignored for recall.
    counted: np.ndarray | None = None


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=float).reshape(-1, 4)
    b = np.asarray(b, dtype=float).reshape(-1, 4)
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    ix1 = np.maximum(a[:, None, 0], b[None, :, 0])
    iy1 = np.maximum(a[:, None, 1], b[None, :, 1])
    ix2 = np.minimum(a[:, None, 2], b[None, :, 2])
    iy2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(ix2 - ix1, 0, None) * np.clip(iy2 - iy1, 0, None)
    area_a = np.clip(a[:, 2] - a[:, 0], 0, None) * np.clip(a[:, 3] - a[:, 1], 0, None)
    area_b = np.clip(b[:, 2] - b[:, 0], 0, None) * np.clip(b[:, 3] - b[:, 1], 0, None)
    union = area_a[:, None] + area_b[None, :] - inter
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(union > 0, inter / union, 0.0)
    return out


def match_detections(
    pred_boxes: np.ndarray, pred_scores: np.ndarray, gt_boxes: np.ndarray, iou_thr: float
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(tp_flags per prediction in score order, order indices)``; each GT matches once."""
    order = np.argsort(-np.asarray(pred_scores, dtype=float), kind="stable")
    tp = np.zeros(len(order), dtype=bool)
    if len(order) == 0 or len(gt_boxes) == 0:
        return tp, order
    ious = iou_matrix(np.asarray(pred_boxes)[order], gt_boxes)
    used = np.zeros(len(gt_boxes), dtype=bool)
    for i in range(len(order)):
        cand = np.where(~used, ious[i], -1.0)
        j = int(np.argmax(cand))
        if cand[j] >= iou_thr:
            used[j] = True
            tp[i] = True
    return tp, order


@dataclass
class ClassCurve:
    scores: list[float] = field(default_factory=list)
    tp: list[bool] = field(default_factory=list)
    n_gt: int = 0


def _curves(
    preds: Iterable[ImagePrediction], truths: Iterable[ImageTruth], iou_thr: float
) -> dict[str, ClassCurve]:
    curves: dict[str, ClassCurve] = {}
    for pred, truth in zip(preds, truths, strict=True):
        labels = sorted(set(pred.labels) | set(truth.labels))
        for label in labels:
            pm = np.array([lbl == label for lbl in pred.labels], dtype=bool)
            gm = np.array([lbl == label for lbl in truth.labels], dtype=bool)
            gt_boxes = np.asarray(truth.boxes, dtype=float).reshape(-1, 4)[gm] if gm.size else np.zeros((0, 4))
            counted = (
                np.asarray(truth.counted, dtype=bool)[gm]
                if truth.counted is not None and gm.size
                else np.ones(len(gt_boxes), dtype=bool)
            )
            p_boxes = np.asarray(pred.boxes, dtype=float).reshape(-1, 4)[pm] if pm.size else np.zeros((0, 4))
            p_scores = np.asarray(pred.scores, dtype=float)[pm] if pm.size else np.zeros(0)
            tp, order = match_detections(p_boxes, p_scores, gt_boxes, iou_thr)
            c = curves.setdefault(label, ClassCurve())
            c.scores.extend(p_scores[order].tolist())
            c.tp.extend(tp.tolist())
            c.n_gt += int(counted.sum())
    return curves


def average_precision(scores: Sequence[float], tp: Sequence[bool], n_gt: int) -> float | None:
    """COCO 101-point interpolated AP; ``None`` when there is no ground truth."""
    if n_gt == 0:
        return None
    if not scores:
        return 0.0
    order = np.argsort(-np.asarray(scores, dtype=float), kind="stable")
    tpa = np.asarray(tp, dtype=float)[order]
    ctp = np.cumsum(tpa)
    cfp = np.cumsum(1.0 - tpa)
    recall = ctp / n_gt
    precision = ctp / np.maximum(ctp + cfp, 1e-12)
    # Monotone precision envelope.
    for i in range(len(precision) - 2, -1, -1):
        precision[i] = max(precision[i], precision[i + 1])
    points = np.linspace(0, 1, 101)
    ap = 0.0
    for r in points:
        idx = np.searchsorted(recall, r, side="left")
        ap += precision[idx] if idx < len(precision) else 0.0
    return float(ap / len(points))


def per_class_ap(
    preds: Sequence[ImagePrediction], truths: Sequence[ImageTruth], iou_thr: float = 0.5
) -> dict[str, float | None]:
    return {k: average_precision(c.scores, c.tp, c.n_gt) for k, c in _curves(preds, truths, iou_thr).items()}


def coco_map(preds: Sequence[ImagePrediction], truths: Sequence[ImageTruth]) -> dict[str, float | None]:
    """AP@[.50:.95] per class plus ``__mean__``."""
    thresholds = np.arange(0.5, 0.96, 0.05)
    acc: dict[str, list[float]] = {}
    for thr in thresholds:
        for k, v in per_class_ap(preds, truths, float(thr)).items():
            if v is not None:
                acc.setdefault(k, []).append(v)
    out: dict[str, float | None] = {k: float(np.mean(v)) for k, v in acc.items()}
    vals = [v for v in out.values() if v is not None]
    out["__mean__"] = float(np.mean(vals)) if vals else None
    return out


def precision_recall_at(
    preds: Sequence[ImagePrediction],
    truths: Sequence[ImageTruth],
    label: str,
    conf: float,
    iou_thr: float = 0.5,
) -> tuple[float | None, float | None, int, int, int]:
    """Precision and recall for ``label`` keeping predictions with score >= ``conf``.

    Returns ``(precision, recall, tp, fp, fn)``; precision is ``None`` without predictions and
    recall ``None`` without (counted) ground truth.
    """
    tp_total = fp_total = n_gt_total = 0
    for pred, truth in zip(preds, truths, strict=True):
        pm = np.array([(lbl == label) for lbl in pred.labels], dtype=bool)
        sc = np.asarray(pred.scores, dtype=float)
        keep = pm & (sc >= conf) if pm.size else np.zeros(0, dtype=bool)
        p_boxes = np.asarray(pred.boxes, dtype=float).reshape(-1, 4)[keep] if keep.size else np.zeros((0, 4))
        p_scores = sc[keep] if keep.size else np.zeros(0)
        gm = np.array([(lbl == label) for lbl in truth.labels], dtype=bool)
        gt_boxes = np.asarray(truth.boxes, dtype=float).reshape(-1, 4)[gm] if gm.size else np.zeros((0, 4))
        counted = (
            np.asarray(truth.counted, dtype=bool)[gm]
            if truth.counted is not None and gm.size
            else np.ones(len(gt_boxes), dtype=bool)
        )
        order = np.argsort(-p_scores, kind="stable")
        ious = iou_matrix(p_boxes[order], gt_boxes)
        used = np.zeros(len(gt_boxes), dtype=bool)
        for i in range(len(order)):
            cand = np.where(~used, ious[i], -1.0) if len(gt_boxes) else np.array([-1.0])
            j = int(np.argmax(cand))
            if len(gt_boxes) and cand[j] >= iou_thr:
                used[j] = True
                if counted[j]:
                    tp_total += 1
                # A match on an uncounted GT box is neither TP nor FP.
            else:
                fp_total += 1
        n_gt_total += int(counted.sum())
    fn_total = n_gt_total - tp_total
    precision = tp_total / (tp_total + fp_total) if (tp_total + fp_total) else None
    recall = tp_total / n_gt_total if n_gt_total else None
    return precision, recall, tp_total, fp_total, fn_total


@dataclass
class AcceptanceResult:
    person_recall: float | None
    phone_precision: float | None
    phone_recall: float | None
    passed: bool
    failures: list[str]


def prd_acceptance(
    preds: Sequence[ImagePrediction],
    truths: Sequence[ImageTruth],
    *,
    person_conf: float,
    phone_conf: float,
    person_recall_min: float = 0.95,
    phone_precision_min: float = 0.85,
    phone_recall_min: float = 0.75,
) -> AcceptanceResult:
    """PRD non-functional accuracy targets evaluated at the deployed confidence thresholds."""
    _, person_recall, *_ = precision_recall_at(preds, truths, "person", person_conf)
    phone_precision, phone_recall, *_ = precision_recall_at(preds, truths, "phone", phone_conf)
    failures: list[str] = []
    if person_recall is None or person_recall < person_recall_min:
        failures.append(f"person recall {person_recall} < {person_recall_min}")
    if phone_precision is None or phone_precision < phone_precision_min:
        failures.append(f"phone precision {phone_precision} < {phone_precision_min}")
    if phone_recall is None or phone_recall < phone_recall_min:
        failures.append(f"phone recall {phone_recall} < {phone_recall_min}")
    return AcceptanceResult(person_recall, phone_precision, phone_recall, not failures, failures)


def best_threshold_for_precision(
    preds: Sequence[ImagePrediction], truths: Sequence[ImageTruth], label: str, min_precision: float
) -> tuple[float | None, float | None, float | None]:
    """Lowest confidence threshold reaching ``min_precision`` (maximizes recall under the constraint).

    Returns ``(threshold, precision, recall)`` or ``(None, None, None)`` if unreachable.
    """
    candidates = sorted({float(s) for p in preds for s, lbl in zip(p.scores, p.labels) if lbl == label})
    for thr in candidates:
        prec, rec, *_ = precision_recall_at(preds, truths, label, thr)
        if prec is not None and prec >= min_precision:
            return thr, prec, rec
    return None, None, None
