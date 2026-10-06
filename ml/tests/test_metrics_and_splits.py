import numpy as np
import pytest

from common.detection_metrics import (
    ImagePrediction,
    ImageTruth,
    average_precision,
    best_threshold_for_precision,
    coco_map,
    iou_matrix,
    per_class_ap,
    prd_acceptance,
    precision_recall_at,
)
from common.splits import ensure_nonempty_splits, group_split


def test_iou_matrix_basic():
    m = iou_matrix(np.array([[0, 0, 10, 10]]), np.array([[0, 0, 10, 10], [5, 5, 15, 15], [20, 20, 30, 30]]))
    assert m[0, 0] == pytest.approx(1.0)
    assert m[0, 1] == pytest.approx(25 / 175)
    assert m[0, 2] == 0.0
    assert iou_matrix(np.zeros((0, 4)), np.zeros((2, 4))).shape == (0, 2)


def test_perfect_predictions_give_ap_one():
    gt = ImageTruth(np.array([[0, 0, 10, 10], [20, 20, 40, 40]]), ["person", "phone"])
    pred = ImagePrediction(np.array([[0, 0, 10, 10], [20, 20, 40, 40]]), np.array([0.9, 0.8]), ["person", "phone"])
    ap = per_class_ap([pred], [gt])
    assert ap["person"] == pytest.approx(1.0)
    assert ap["phone"] == pytest.approx(1.0)
    assert coco_map([pred], [gt])["__mean__"] == pytest.approx(1.0)


def test_false_positive_ranked_first_lowers_ap():
    # One TP and one higher-scored FP: precision at recall 1 is 0.5.
    assert average_precision([0.9, 0.8], [False, True], 1) == pytest.approx(0.5, abs=0.01)
    assert average_precision([], [], 3) == 0.0
    assert average_precision([0.5], [True], 0) is None


def test_duplicate_detections_count_as_false_positive():
    gt = ImageTruth(np.array([[0, 0, 10, 10]]), ["phone"])
    pred = ImagePrediction(np.array([[0, 0, 10, 10], [0, 0, 10, 10]]), np.array([0.9, 0.85]), ["phone", "phone"])
    p, r, tp, fp, fn = precision_recall_at([pred], [gt], "phone", 0.5)
    assert (tp, fp, fn) == (1, 1, 0)
    assert p == pytest.approx(0.5) and r == pytest.approx(1.0)


def test_uncounted_ground_truth_ignored_for_recall():
    gt = ImageTruth(np.array([[0, 0, 10, 10], [50, 50, 60, 60]]), ["person", "person"], counted=np.array([True, False]))
    pred = ImagePrediction(np.array([[0, 0, 10, 10]]), np.array([0.9]), ["person"])
    _, r, tp, fp, fn = precision_recall_at([pred], [gt], "person", 0.5)
    assert r == pytest.approx(1.0) and (tp, fp, fn) == (1, 0, 0)


def test_prd_acceptance_and_threshold_search():
    truths, preds = [], []
    rng = np.random.default_rng(0)
    for _ in range(40):
        truths.append(ImageTruth(np.array([[0, 0, 10, 20], [30, 30, 34, 38]]), ["person", "phone"]))
        boxes = [[0, 0, 10, 20], [30, 30, 34, 38], [60, 60, 64, 68]]
        preds.append(ImagePrediction(np.array(boxes), np.array([0.95, 0.7, rng.uniform(0.2, 0.6)]), ["person", "phone", "phone"]))
    res = prd_acceptance(preds, truths, person_conf=0.35, phone_conf=0.3)
    assert res.person_recall == pytest.approx(1.0)
    assert not res.passed and any("phone precision" in f for f in res.failures)
    thr, p, r = best_threshold_for_precision(preds, truths, "phone", 0.85)
    assert thr is not None and p >= 0.85 and r == pytest.approx(1.0)
    assert prd_acceptance(preds, truths, person_conf=0.35, phone_conf=thr).passed


def test_group_split_is_deterministic_and_leak_free():
    groups = [f"clip{i // 10}" for i in range(500)]
    s1 = group_split(groups, val=0.2, test=0.2, seed=1)
    assert s1 == group_split(groups, val=0.2, test=0.2, seed=1)
    by_group = {}
    for g, s in zip(groups, s1):
        by_group.setdefault(g, set()).add(s)
    assert all(len(v) == 1 for v in by_group.values())
    assert {"train", "valid", "test"} <= set(s1)
    with pytest.raises(ValueError):
        group_split(groups, val=0.6, test=0.5)


def test_ensure_nonempty_splits_moves_whole_groups():
    groups = ["a", "a", "b", "c", "c"]
    splits = ["train"] * 5
    out = ensure_nonempty_splits(groups, splits)
    assert {"valid", "test"} <= set(out)
    assert out[0] == out[1] and out[3] == out[4]
