import json

import numpy as np
import pytest

from common.classes import CANONICAL_CLASSES, canonical_name
from detector.prepare_dataset import clip_group, convert, flat_name


def _coco():
    return {
        "categories": [{"id": 1, "name": "person"}, {"id": 2, "name": "cell phone"}, {"id": 3, "name": "chair"}],
        "images": [
            {"id": i, "file_name": f"clip{i % 4}/frame_{i:05d}.jpg", "width": 100, "height": 80} for i in range(1, 41)
        ],
        "annotations": [
            {"id": 1, "image_id": 1, "category_id": 1, "bbox": [10, 10, 20, 50]},
            {"id": 2, "image_id": 1, "category_id": 2, "bbox": [15, 20, 4, 6]},
            {"id": 3, "image_id": 2, "category_id": 3, "bbox": [0, 0, 10, 10]},  # unknown label
            {"id": 4, "image_id": 3, "category_id": 1, "bbox": [95, 70, 20, 20]},  # clamped to 5x10
            {"id": 5, "image_id": 4, "category_id": 2, "bbox": [1, 1, 2, 2]},  # too small
        ],
    }


def test_canonical_names():
    assert canonical_name("Cell Phone") == "phone"
    assert canonical_name("ponsel") == "phone"
    assert canonical_name("chair") is None
    assert CANONICAL_CLASSES[0] == "person"


def test_clip_group_and_flat_name():
    assert clip_group("clip7/frame_00001.jpg", None) == "clip7"
    assert clip_group("store1_cam2_000123.jpg", None) == "store1_cam2"
    import re

    assert clip_group("s1-c3-f9.jpg", re.compile(r"^(s\d+-c\d+)")) == "s1-c3"
    assert flat_name("a/b/c.jpg") == "a__b__c.jpg"


def test_convert_maps_classes_splits_by_clip_and_filters():
    splits, stats = convert(_coco(), min_size=4.0, val=0.25, test=0.25, seed=3)
    assert stats["dropped_labels"] == {"chair": 1}
    assert stats["dropped_small_boxes"] == 1
    total_anns = sum(len(s["annotations"]) for s in splits.values())
    assert total_anns == 3
    # Every clip lands in exactly one split.
    seen = {}
    for name, data in splits.items():
        for img in data["images"]:
            seen.setdefault(img["source_file"].split("/")[0], set()).add(name)
    assert all(len(v) == 1 for v in seen.values())
    # Categories are the canonical list with ids 0..N-1.
    cats = splits["train"]["categories"]
    assert [c["name"] for c in cats] == CANONICAL_CLASSES and cats[0]["id"] == 0
    clamped = [a for s in splits.values() for a in s["annotations"] if a["bbox"][0] == 95]
    assert clamped and clamped[0]["bbox"][2] == pytest.approx(5)
    json.dumps(splits)  # serializable


def _require_sklearn():
    # A plain ImportError (e.g. a DLL blocked by Windows Application Control) must skip, too.
    try:
        from sklearn.linear_model import LogisticRegression  # noqa: F401
        from sklearn.metrics import roc_auc_score  # noqa: F401
        from sklearn.model_selection import GroupKFold  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"scikit-learn unavailable: {exc}")


def test_train_head_learns_separable_embeddings(tmp_path):
    _require_sklearn()
    from role_classifier import train_head

    rng = np.random.default_rng(0)
    d = 32
    center = rng.normal(size=d)
    emp = center + rng.normal(scale=0.5, size=(150, d))
    cus = -center + rng.normal(scale=0.5, size=(300, d))
    x = np.vstack([emp, cus]).astype(np.float32)
    y = np.array([1] * 150 + [0] * 300)
    groups = np.array([f"g{i // 5}" for i in range(450)])
    emb = tmp_path / "emb.npz"
    np.savez(emb, embeddings=x, labels=y, groups=groups, model_id=np.array("test-model"))
    out = tmp_path / "role_head.npz"
    assert train_head.main(["--embeddings", str(emb), "--out", str(out), "--c", "1.0", "--folds", "3"]) == 0
    head = np.load(out)
    w, b = head["W"], float(head["b"])
    xn = x / np.linalg.norm(x, axis=1, keepdims=True)
    acc = (((xn @ w + b) > 0).astype(int) == y).mean()
    assert acc > 0.95
    metrics = json.loads(str(head["metrics"]))
    assert metrics["roc_auc"] > 0.95


def test_ece_perfectly_calibrated_is_zero():
    from role_classifier.train_head import expected_calibration_error

    probs = np.array([0.0, 0.0, 1.0, 1.0])
    labels = np.array([0, 0, 1, 1])
    assert expected_calibration_error(probs, labels) == pytest.approx(0.0)


def test_benchmark_markdown_verdicts():
    from run_benchmark import to_markdown, verdict

    rows = [
        {"cameras": 12, "achieved_fps_per_camera": 5.0, "inference_ms_p50": 40, "inference_ms_p95": 90, "dropped_frames": 0},
        {"cameras": 16, "achieved_fps_per_camera": 4.1, "inference_ms_p50": 80, "inference_ms_p95": 190, "dropped_frames": 300},
        {"cameras": 20, "error": "CUDA out of memory"},
    ]
    assert verdict(rows[0], 5.0) == "PASS"
    assert verdict(rows[1], 5.0) == "FAIL"
    md = to_markdown(rows, 5.0)
    assert "Maximum passing camera count: **12**" in md
    assert "error" in md
