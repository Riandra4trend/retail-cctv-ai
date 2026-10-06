"""ONNX backends against tiny generated models in the exact formats produced by ``ml/``."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import numpy as np
import pytest

from edge_agent.perception import activity_features as af
from edge_agent.perception.activity import (
    ActivityContext,
    ActivityModelError,
    OnnxActivityClassifier,
    load_activity_sidecar,
)
from edge_agent.perception.detector import OnnxDetrBackend, select_providers
from edge_agent.perception.pose import OnnxTopDownPose
from edge_agent.perception.reid import OnnxOSNet
from edge_agent.perception.role import OnnxEmbeddingRoleHead, _LogisticHead
from edge_agent.perception.types import Frame

onnx = pytest.importorskip("onnx")
from onnx import TensorProto, helper, numpy_helper

pytest.importorskip("onnxruntime")


def _save(nodes, inputs, outputs, inits, path: Path) -> Path:
    graph = helper.make_graph(nodes, "g", inputs, outputs, [numpy_helper.from_array(np.asarray(v), k) for k, v in inits.items()])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, str(path))
    return path


def _frame(img: np.ndarray) -> Frame:
    return Frame(uuid.uuid4(), 1, 0.0, img)


def test_provider_selection_order():
    assert select_providers(["CPUExecutionProvider"]) == ["CPUExecutionProvider"]
    prov = select_providers(["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"])
    assert prov[0][0] == "TensorrtExecutionProvider" and prov[1] == "CUDAExecutionProvider" and prov[2] == "CPUExecutionProvider"


def test_rfdetr_onnx_export_format(tmp_path: Path):
    boxes = np.array([[[0.5, 0.5, 0.2, 0.6], [0.2, 0.3, 0.02, 0.03], [0.8, 0.8, 0.1, 0.1]]], np.float32)
    logits = np.full((1, 3, 2), -9.0, np.float32)
    logits[0, 0, 0] = 4.0  # person
    logits[0, 1, 1] = 2.0  # cell phone
    nodes = [
        helper.make_node("ReduceMean", ["input"], ["m"], axes=[1, 2, 3], keepdims=1),
        helper.make_node("Reshape", ["m", "shape3"], ["m3"]),
        helper.make_node("Mul", ["m3", "zero"], ["z"]),
        helper.make_node("Add", ["z", "boxes"], ["dets"]),
        helper.make_node("Add", ["z", "logits"], ["labels"]),
    ]
    path = _save(
        nodes,
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, 64, 64])],
        [helper.make_tensor_value_info("dets", TensorProto.FLOAT, [1, 3, 4]), helper.make_tensor_value_info("labels", TensorProto.FLOAT, [1, 3, 2])],
        {"shape3": np.array([1, 1, 1], np.int64), "zero": np.array(0.0, np.float32), "boxes": boxes, "logits": logits},
        tmp_path / "rfdetr-medium-store.onnx",
    )
    (tmp_path / "rfdetr-medium-store.classes.json").write_text(json.dumps(["person", "cell phone"]))
    det = OnnxDetrBackend(path)
    assert det.fixed_batch == 1 and det.size == (64, 64)
    img = np.zeros((90, 160, 3), np.uint8)
    out = det.detect([_frame(img), _frame(img)])  # fixed batch 1: looped
    assert len(out) == 2
    classes = sorted(d.cls for d in out[0])
    assert classes == ["person", "phone"]
    person = next(d for d in out[0] if d.cls == "person")
    assert person.box == pytest.approx((0.4, 0.2, 0.6, 0.8), abs=1e-5) and person.score > 0.95


def _activity_model(tmp_path: Path, states: list[str], best: str, feature_names=None, window=af.T, deployable=None) -> Path:
    f = af.F
    w = np.zeros((f, len(states)), np.float32)
    b = np.zeros((len(states),), np.float32)
    b[states.index(best)] = 6.0
    nodes = [
        helper.make_node("ReduceMean", ["features"], ["m"], axes=[1], keepdims=0),
        helper.make_node("MatMul", ["m", "W"], ["mm"]),
        helper.make_node("Add", ["mm", "b"], ["logits"]),
    ]
    path = _save(
        nodes,
        [helper.make_tensor_value_info("features", TensorProto.FLOAT, ["B", window, f])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["B", len(states)])],
        {"W": w, "b": b},
        tmp_path / "activity.onnx",
    )
    meta = {
        "states": states,
        "feature_names": list(feature_names if feature_names is not None else af.FEATURE_NAMES),
        "num_features": f,
        "window": window,
        "deployable_states": deployable if deployable is not None else states,
    }
    path.with_suffix(".json").write_text(json.dumps(meta))
    return path


def _history(speed: float) -> list[af.FrameObservation]:
    from tests.test_perception import standing_kps

    return [af.FrameObservation(t=i * 0.2, box=(0.4, 0.2, 0.5, 0.8), keypoints=standing_kps(), speed_mps=speed, speed_hps=speed / 1.7) for i in range(15)]


def test_activity_model_decides_only_deployable_states(tmp_path: Path):
    path = _activity_model(tmp_path, ["standing", "walking", "sitting"], "sitting", deployable=["walking", "sitting"])
    clf = OnnxActivityClassifier(path)
    cands = clf.classify(_history(1.2), ActivityContext(walking_speed_mps=0.5))
    # The heuristic says walking; the model (authoritative for walking/sitting) says sitting.
    assert "sitting" in {s.value for s in cands} and "walking" not in {s.value for s in cands}
    only_sitting = _activity_model(tmp_path, ["standing", "walking", "sitting"], "sitting", deployable=["sitting"])
    clf2 = OnnxActivityClassifier(only_sitting)
    cands2 = clf2.classify(_history(1.2), ActivityContext(walking_speed_mps=0.5))
    assert {"walking", "sitting"} <= {s.value for s in cands2}  # walking stays with the heuristics
    phone = clf2.classify(_history(0.0), ActivityContext(phone_active=True))
    assert "using_phone" in {s.value for s in phone}


def test_activity_sidecar_must_match_this_build(tmp_path: Path):
    wrong = _activity_model(tmp_path, ["standing", "walking"], "walking", feature_names=[*af.FEATURE_NAMES[:-1], "other"])
    with pytest.raises(ActivityModelError, match="feature_names"):
        OnnxActivityClassifier(wrong)
    bad_window = _activity_model(tmp_path, ["standing"], "standing", window=10)
    with pytest.raises(ActivityModelError, match="window"):
        load_activity_sidecar(bad_window)
    bad_window.with_suffix(".json").unlink()
    with pytest.raises(ActivityModelError, match="sidecar"):
        load_activity_sidecar(bad_window)


def _role_head(tmp_path: Path, w: list[float], dim: int | None = None) -> Path:
    path = tmp_path / "role_head.npz"
    np.savez(
        path,
        W=np.asarray(w, np.float32),
        b=np.float32(0.0),
        embedding_dim=np.int64(dim if dim is not None else len(w)),
        model_id=np.array("google/siglip2-base-patch16-224"),
        metrics=np.array(json.dumps({"C": 1.0, "roc_auc": 0.97})),
    )
    return path


def test_siglip_onnx_encoder_and_role_head(tmp_path: Path):
    eye = np.eye(3, 4, dtype=np.float32)  # embedding = mean normalized R, G, B, 0
    nodes = [helper.make_node("ReduceMean", ["pixel_values"], ["m"], axes=[2, 3], keepdims=0), helper.make_node("MatMul", ["m", "P"], ["embeddings"])]
    path = _save(
        nodes,
        [helper.make_tensor_value_info("pixel_values", TensorProto.FLOAT, ["B", 3, 32, 32])],
        [helper.make_tensor_value_info("embeddings", TensorProto.FLOAT, ["B", 4])],
        {"P": eye},
        tmp_path / "siglip2-vision.onnx",
    )
    path.with_suffix(".json").write_text(json.dumps({"model_id": "x", "input_size": 32, "mean": [0.5, 0.5, 0.5], "std": [0.5, 0.5, 0.5], "color": "RGB", "embedding_dim": 4, "normalized": True}))
    head = _role_head(tmp_path, [-1.0, 1.0, 0.0, 0.0])  # green minus red
    enc = OnnxEmbeddingRoleHead(path, head)
    assert enc.size == 32 and enc.input_name == "pixel_values" and enc.output_name == "embeddings"
    green = np.zeros((64, 32, 3), np.uint8)
    green[:] = (40, 200, 40)
    red = np.zeros((64, 32, 3), np.uint8)
    red[:] = (40, 40, 200)
    ev = enc.evidence([(_frame(green), [(0.0, 0.0, 1.0, 1.0)]), (_frame(red), [(0.0, 0.0, 1.0, 1.0)])])
    assert ev[0][0] > 0.5 and ev[1][0] < -0.5
    emb = enc.embed_boxes(green, [(0.0, 0.0, 1.0, 1.0), (0.0, 0.0, 0.01, 0.01)])
    assert emb[1] is None and abs(float(np.linalg.norm(emb[0])) - 1.0) < 1e-5


def test_role_head_dimension_checks(tmp_path: Path):
    with pytest.raises(ValueError):
        _LogisticHead(_role_head(tmp_path, [1.0, 2.0], dim=3))
    head = _LogisticHead(_role_head(tmp_path, [1.0, 0.0]))
    assert head.model_id and head(np.array([2.0, 0.0])) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        head(np.ones(5))


def test_osnet_export_format(tmp_path: Path):
    nodes = [helper.make_node("ReduceMean", ["images"], ["features"], axes=[2, 3], keepdims=0)]
    path = _save(
        nodes,
        [helper.make_tensor_value_info("images", TensorProto.FLOAT, ["B", 3, 256, 128])],
        [helper.make_tensor_value_info("features", TensorProto.FLOAT, ["B", 3])],
        {},
        tmp_path / "osnet_x0_25.onnx",
    )
    net = OnnxOSNet(path)
    img = np.zeros((120, 200, 3), np.uint8)
    img[:, :100] = (200, 50, 50)
    img[:, 100:] = (190, 60, 50)
    a = net.embed(img, (0.0, 0.0, 0.5, 1.0))
    b = net.embed(img, (0.5, 0.0, 1.0, 1.0))
    assert a is not None and b is not None and float(a @ b) > 0.95
    assert net.embed(img, (0.0, 0.0, 0.01, 0.01)) is None


def test_rtmpose_simcc_through_the_affine(tmp_path: Path):
    sx = np.zeros((1, 17, 384), np.float32)
    sy = np.zeros((1, 17, 512), np.float32)
    sx[0, :, 192] = 1.0  # x = 96 px = centre of the 192-wide crop
    sy[0, :, 256] = 1.0  # y = 128 px = centre of the 256-high crop
    nodes = [
        helper.make_node("ReduceMean", ["input"], ["m"], axes=[1, 2, 3], keepdims=1),
        helper.make_node("Reshape", ["m", "s3"], ["m3"]),
        helper.make_node("Mul", ["m3", "zero"], ["z"]),
        helper.make_node("Add", ["z", "SX"], ["simcc_x"]),
        helper.make_node("Add", ["z", "SY"], ["simcc_y"]),
    ]
    path = _save(
        nodes,
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, 256, 192])],
        [helper.make_tensor_value_info("simcc_x", TensorProto.FLOAT, [1, 17, 384]), helper.make_tensor_value_info("simcc_y", TensorProto.FLOAT, [1, 17, 512])],
        {"s3": np.array([1, 1, 1], np.int64), "zero": np.array(0.0, np.float32), "SX": sx, "SY": sy},
        tmp_path / "rtmpose-m.onnx",
    )
    pose = OnnxTopDownPose(path)
    img = np.zeros((360, 640, 3), np.uint8)
    box = (0.4, 0.2, 0.5, 0.8)
    kps = pose.estimate([(_frame(img), [box, (0.1, 0.1, 0.2, 0.5)])])[0]
    assert kps[0] is not None and kps[0].shape == (17, 3)
    assert kps[0][:, 0] == pytest.approx(0.45, abs=0.01) and kps[0][:, 1] == pytest.approx(0.5, abs=0.01)
    assert kps[0][0, 2] == pytest.approx(1.0)
    assert kps[1][0, 0] == pytest.approx(0.15, abs=0.01)
