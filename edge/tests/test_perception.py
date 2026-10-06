from __future__ import annotations

import json
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
from cctv_contracts.config import EdgeSettings
from cctv_contracts.enums import ActivityState, LabelSource, PersonRole, ZoneType

from edge_agent.perception import activity_features as af
from edge_agent.perception.activity import (
    ActivityContext,
    ActivitySmoother,
    ActivityTracker,
    HeuristicActivityClassifier,
    select_primary,
)
from edge_agent.perception.detector import (
    SimDetector,
    canonical_name,
    decode_detr,
    load_class_names,
    split_detections,
)
from edge_agent.perception.objects import (
    OutsideFoodDetector,
    OutsideFoodTracker,
    PackagingCatalog,
    associate_objects,
)
from edge_agent.perception.phone import PhoneEpisodeTracker, PhoneObservation, polygons_for_test, score_phone
from edge_agent.perception.pose import SimPose, decode_simcc
from edge_agent.perception.reid import ColorHistogramEmbedder, ReIDGallery
from edge_agent.perception.role import RoleFusion, UniformColorRole, zone_prior
from edge_agent.perception.types import Detection, Frame
from edge_agent.settings import DEFAULT_UNIFORM_COLORS

A = ActivityState
BOX = (0.4, 0.2, 0.5, 0.8)


def standing_kps(box=BOX) -> np.ndarray:
    x1, y1, x2, y2 = box
    cx, h = (x1 + x2) / 2, y2 - y1
    pts = {
        0: (cx, y1 + 0.08 * h), 1: (cx - 0.01, y1 + 0.065 * h), 2: (cx + 0.01, y1 + 0.065 * h),
        3: (cx - 0.02, y1 + 0.075 * h), 4: (cx + 0.02, y1 + 0.075 * h),
        5: (cx - 0.025, y1 + 0.2 * h), 6: (cx + 0.025, y1 + 0.2 * h),
        7: (cx - 0.03, y1 + 0.37 * h), 8: (cx + 0.03, y1 + 0.37 * h),
        9: (cx - 0.03, y1 + 0.52 * h), 10: (cx + 0.03, y1 + 0.52 * h),
        11: (cx - 0.015, y1 + 0.5 * h), 12: (cx + 0.015, y1 + 0.5 * h),
        13: (cx - 0.015, y1 + 0.74 * h), 14: (cx + 0.015, y1 + 0.74 * h),
        15: (cx - 0.015, y1 + 0.98 * h), 16: (cx + 0.015, y1 + 0.98 * h),
    }
    return np.array([[*pts[i], 0.9] for i in range(17)])


def sitting_kps(box=BOX) -> np.ndarray:
    k = standing_kps(box)
    _x1, y1, _x2, y2 = box
    h = y2 - y1
    for hip, knee, ankle in ((11, 13, 15), (12, 14, 16)):
        k[knee, 0] = k[hip, 0] + 0.06
        k[knee, 1] = k[hip, 1] + 0.02 * h
        k[ankle, 0] = k[knee, 0]
        k[ankle, 1] = y1 + 0.98 * h
    return k


def obs(t, speed=0.0, kps=None, zones=frozenset(), box=BOX, **dist) -> af.FrameObservation:
    return af.FrameObservation(t=t, box=box, keypoints=kps, speed_mps=speed, speed_hps=speed / 1.7, object_dist=dist, zone_types=zones)


# ---------------------------------------------------------------------------------- features


def test_feature_layout_is_stable():
    assert af.T == 15 and af.WINDOW_SECONDS == 3.0 and af.FEATURE_FPS == 5
    assert len(af.FEATURE_NAMES) == af.F == len(set(af.FEATURE_NAMES))
    assert af.STATES[0] is A.STANDING and A.UNKNOWN not in af.STATES and A.OUTSIDE_ZONE not in af.STATES
    vec = af.build_frame_features(obs(0.0, 1.0, standing_kps(), frozenset({ZoneType.QUEUE}), phone=0.3))
    assert vec.shape == (af.F,) and vec.dtype == np.float32
    assert vec[af.FEATURE_NAMES.index("zone_queue")] == 1.0
    assert vec[af.FEATURE_NAMES.index("dist_phone")] == pytest.approx(0.3)
    assert vec[af.FEATURE_NAMES.index("speed_mps")] == pytest.approx(1.0)
    assert vec[af.FEATURE_NAMES.index("calibrated")] == 1.0


def test_build_window_pads_and_resamples():
    hist = [obs(10.0 + 0.5 * i, speed=float(i)) for i in range(4)]  # 1.5 s of history at 2 fps
    win = af.build_window(hist)
    assert win.shape == (af.T, af.F)
    sp = win[:, af.FEATURE_NAMES.index("speed_mps")]
    assert sp[0] == 0.0 and sp[-1] == 3.0 and np.all(np.diff(sp) >= 0)  # edge padding, in order
    assert af.build_window([]).shape == (af.T, af.F)


# ---------------------------------------------------------------------------------- activity


def test_smoother_starts_unknown_and_needs_persistence():
    sm = ActivitySmoother()
    assert sm.update(0.0, A.WALKING, 0.8, 3.0) is A.UNKNOWN
    assert sm.update(2.9, A.WALKING, 0.8, 3.0) is A.UNKNOWN
    assert sm.update(3.0, A.WALKING, 0.8, 3.0) is A.WALKING


def test_smoother_suppresses_flicker():
    sm = ActivitySmoother()
    for k in range(5):
        sm.update(float(k) * 0.2, A.STANDING, 0.8, 3.0)
    sm.update(3.0, A.STANDING, 0.8, 3.0)
    assert sm.state is A.STANDING
    t = 3.0
    for k in range(30):  # alternates every second: never persists 3 s
        t += 1.0
        sm.update(t, A.WALKING if k % 2 == 0 else A.SITTING, 0.8, 3.0)
    assert sm.state is A.STANDING
    assert ActivitySmoother().update(0.0, A.SITTING, 0.8, 0.0) is A.SITTING  # persistence 0 = immediate


def test_heuristic_walking_sitting_standing():
    clf = HeuristicActivityClassifier()
    ctx = ActivityContext(walking_speed_mps=0.5)
    walking = [obs(i * 0.2, 1.1, standing_kps()) for i in range(10)]
    assert A.WALKING in clf.classify(walking, ctx)
    sitting = [obs(i * 0.2, 0.0, sitting_kps()) for i in range(10)]
    assert A.SITTING in clf.classify(sitting, ctx)
    standing = [obs(i * 0.2, 0.05, standing_kps()) for i in range(10)]
    cands = clf.classify(standing, ctx)
    assert A.STANDING in cands and A.WALKING not in cands and A.SITTING not in cands


def test_heuristic_uncalibrated_walking_uses_image_speed():
    clf = HeuristicActivityClassifier()
    hist = [af.FrameObservation(t=i * 0.2, box=BOX, keypoints=standing_kps(), speed_mps=None, speed_hps=0.6) for i in range(8)]
    assert A.WALKING in clf.classify(hist, ActivityContext())


def test_heuristic_queueing_and_p1_states():
    clf = HeuristicActivityClassifier()
    q = [obs(i * 0.2, 0.0, standing_kps(), frozenset({ZoneType.QUEUE})) for i in range(10)]
    assert A.QUEUEING in clf.classify(q, ActivityContext(role=PersonRole.CUSTOMER))
    assert A.QUEUEING not in clf.classify(q, ActivityContext(role=PersonRole.EMPLOYEE))
    still = [obs(i * 0.2, 0.0, standing_kps()) for i in range(15)]
    emp_ctx = ActivityContext(role=PersonRole.EMPLOYEE, in_assigned_zone=False, p1_enabled=True)
    assert A.IDLE in clf.classify(still, emp_ctx)
    busy = []
    for i in range(15):
        k = standing_kps()
        k[9, 0] += 0.02 * (-1) ** i
        k[10, 1] += 0.03 * (-1) ** i
        busy.append(obs(i * 0.2, 0.0, k, frozenset({ZoneType.WORK})))
    assert A.WORKING in clf.classify(busy, ActivityContext(role=PersonRole.EMPLOYEE, in_assigned_zone=True, p1_enabled=True))
    assert A.WORKING not in clf.classify(busy, ActivityContext(role=PersonRole.EMPLOYEE, in_assigned_zone=True, p1_enabled=False))
    carrying = [obs(i * 0.2, 1.2, standing_kps(), drink=0.1) for i in range(10)]
    assert A.CARRYING_DRINK in clf.classify(carrying, ActivityContext(role=PersonRole.CUSTOMER, p1_enabled=True))


def test_priority_and_outside_zone_mapping():
    emp = PersonRole.EMPLOYEE
    assert select_primary({A.WALKING: 0.8, A.USING_PHONE: 0.85}, emp, None, True)[0] is A.USING_PHONE
    assert select_primary({A.EATING: 0.6, A.SITTING: 0.8}, PersonRole.CUSTOMER, None, True)[0] is A.EATING
    assert select_primary({A.WORKING: 0.7, A.WALKING: 0.8}, emp, None, True)[0] is A.WORKING
    assert select_primary({A.QUEUEING: 0.8, A.STANDING: 0.7}, PersonRole.CUSTOMER, None, True)[0] is A.QUEUEING
    for st in (A.WALKING, A.STANDING, A.SITTING):
        assert select_primary({st: 0.8}, emp, True, False)[0] is A.OUTSIDE_ZONE
    assert select_primary({A.USING_PHONE: 0.9, A.STANDING: 0.7}, emp, True, False)[0] is A.USING_PHONE
    assert select_primary({A.WALKING: 0.8}, emp, None, False)[0] is A.WALKING  # unassigned: never outside
    assert select_primary({}, emp, None, True)[0] is A.UNKNOWN


def test_p1_gating_maps_to_p0_equivalents():
    emp, cust = PersonRole.EMPLOYEE, PersonRole.CUSTOMER
    assert select_primary({A.WORKING: 0.7, A.STANDING: 0.7}, emp, None, False)[0] is A.STANDING
    assert select_primary({A.IDLE: 0.6, A.STANDING: 0.7}, emp, None, False)[0] is A.STANDING
    assert select_primary({A.EATING: 0.6, A.SITTING: 0.8}, cust, None, False)[0] is A.SITTING
    assert select_primary({A.CARRYING_DRINK: 0.6, A.WALKING: 0.8}, cust, None, False)[0] is A.WALKING
    # Role filters: customers are never "working", employees never "queueing".
    assert select_primary({A.WORKING: 0.7}, cust, None, True)[0] is A.STANDING
    assert select_primary({A.QUEUEING: 0.8}, emp, None, True)[0] is A.STANDING


def test_activity_tracker_counts_hand_to_mouth_events():
    tr = ActivityTracker()
    for i in range(20):
        k = standing_kps()
        if i % 5 == 0:
            k[10, 0:2] = k[0, 0:2] + 0.01  # wrist at the mouth
        tr.add(obs(i * 1.0, 0.0, k))
    assert tr.hand_to_mouth_recent == 4


# ---------------------------------------------------------------------------------- phone


def phone_det(center, conf=0.7):
    cx, cy = center
    return Detection("phone", conf, (cx - 0.008, cy - 0.012, cx + 0.008, cy + 0.012))


def test_phone_near_wrist_with_head_tilt_is_positive():
    k = standing_kps()
    k[10, 0:2] = (0.47, 0.42)
    k[0, 1] = k[3, 1] + 0.03  # nose dropped below the ears: looking down
    pos = score_phone(BOX, k, [phone_det((0.47, 0.41))])
    assert pos.positive and pos.score > 0.7
    far = score_phone(BOX, standing_kps(), [phone_det((0.47, 0.25))])
    assert far.score < pos.score
    away = score_phone(BOX, k, [phone_det((0.9, 0.9))])
    assert not away.positive and away.score == 0.0


def test_phone_without_pose_uses_upper_body_fallback():
    upper = score_phone(BOX, None, [phone_det((0.45, 0.45), 0.8)])
    lower = score_phone(BOX, None, [phone_det((0.45, 0.75), 0.8)])
    assert upper.positive and upper.score <= 0.65
    assert not lower.positive


def test_phone_device_zone_and_exempt_zone():
    k = standing_kps()
    k[10, 0:2] = (0.47, 0.42)
    det = [phone_det((0.47, 0.41))]
    device = polygons_for_test([[(0.44, 0.38), (0.5, 0.38), (0.5, 0.45), (0.44, 0.45)]])
    assert not score_phone(BOX, k, det, device_polygons=device).positive
    assert not score_phone(BOX, k, det, exempt=True).positive


def test_phone_episode_gap_tolerance_and_end():
    ep = PhoneEpisodeTracker()
    pos, neg = PhoneObservation(0.8, True), PhoneObservation(0.0, False)
    for k in range(10):
        ep.update(float(k), pos, 5.0)
    for k in range(10, 14):  # 4 s gap (< 5 s tolerance)
        assert ep.update(float(k), neg, 5.0) is None
    assert ep.active
    for k in range(14, 30):
        ep.update(float(k), pos, 5.0)
    finished = None
    for k in range(30, 40):
        finished = finished or ep.update(float(k), neg, 5.0)
    assert finished is not None and finished.started_at == 0.0 and finished.ended_at == 29.0
    assert not ep.active
    ep.update(50.0, pos, 5.0)
    lost = ep.end()  # track lost: the episode ends at its last positive
    assert lost is not None and lost.ended_at == 50.0 and not ep.active
    ep.update(60.0, pos, 5.0)
    assert ep.check_timeout(66.0, 5.0) is not None


# ---------------------------------------------------------------------------------- role


def test_uniform_colour_evidence():
    clf = UniformColorRole(DEFAULT_UNIFORM_COLORS)
    green = np.zeros((100, 60, 3), np.uint8)
    green[:] = (63, 95, 31)  # #1f5f3f
    red = np.zeros((100, 60, 3), np.uint8)
    red[:] = (40, 40, 200)
    fr = lambda img: Frame(uuid.uuid4(), 1, 0.0, img)
    ev = clf.evidence([(fr(green), [(0.0, 0.0, 1.0, 1.0)]), (fr(red), [(0.0, 0.0, 1.0, 1.0)])])
    assert ev[0][0] == pytest.approx(3.0) and ev[1][0] == pytest.approx(-2.0)


def test_role_fusion_rules():
    s = EdgeSettings()
    f = RoleFusion()
    f.observe(None, {ZoneType.WORK}, s)
    f.observe(None, {ZoneType.WORK}, s)
    assert f.role is PersonRole.UNKNOWN  # fewer than 3 observations
    f.observe(None, {ZoneType.WORK}, s)
    assert f.role is PersonRole.EMPLOYEE and f.source is LabelSource.ZONE_PRIOR
    c = RoleFusion()
    for _ in range(3):
        c.observe(-2.0, {ZoneType.QUEUE}, s)
    assert c.role is PersonRole.CUSTOMER and c.source is LabelSource.MODEL and not c.locked
    for _ in range(10):
        c.observe(-2.0, {ZoneType.QUEUE}, s)
    assert c.locked and c.confidence >= s.role_lock_confidence
    c.observe(5.0, {ZoneType.WORK}, s)
    assert c.role is PersonRole.CUSTOMER  # locked: further evidence ignored
    m = RoleFusion()
    m.set_manual(PersonRole.EMPLOYEE)
    for _ in range(20):
        m.observe(-3.0, {ZoneType.QUEUE}, s)
    assert m.role is PersonRole.EMPLOYEE and m.source is LabelSource.MANUAL and m.confidence == 1.0
    assert zone_prior({ZoneType.STAFF_ONLY}, 1.5) == 1.5 and zone_prior({ZoneType.SEATING}, 1.5) == -0.75
    assert zone_prior(set(), 1.5) == 0.0


def test_role_hysteresis_band():
    s = EdgeSettings()
    f = RoleFusion()
    for _ in range(3):
        f.observe(1.0, set(), s)  # p = 0.73 -> employee
    assert f.role is PersonRole.EMPLOYEE
    for _ in range(3):
        f.observe(-1.0, set(), s)  # mean 0 -> p = 0.5 inside the band: keep employee
    assert f.role is PersonRole.EMPLOYEE


# ---------------------------------------------------------------------------------- detector & pose


def test_canonical_names_and_class_files(tmp_path: Path):
    assert canonical_name("cell phone") == "phone" and canonical_name("wine glass") == "glass"
    assert canonical_name("person") == "person" and canonical_name("chair") is None
    model = tmp_path / "rfdetr-medium-store.onnx"
    (tmp_path / "rfdetr-medium-store.classes.json").write_text(json.dumps(["person", "phone", "cup"]))
    assert load_class_names(model) == ["person", "phone", "cup"]
    assert load_class_names(tmp_path / "other.onnx")[1] == "person"  # COCO-91 fallback


def test_decode_detr_outputs():
    boxes = np.array([[0.5, 0.5, 0.2, 0.4], [0.2, 0.2, 0.1, 0.1], [0.8, 0.8, 0.1, 0.1]])
    logits = np.full((3, 3), -10.0)
    logits[0, 0] = 3.0  # person, p=0.95
    logits[1, 1] = 0.0  # phone, p=0.5
    logits[2, 2] = -3.0  # cup, p=0.05 (below threshold)
    dets = decode_detr(boxes, logits, ["person", "cell phone", "cup"], min_score=0.1)
    assert [d.cls for d in dets] == ["person", "phone"]
    assert dets[0].box == pytest.approx((0.4, 0.3, 0.6, 0.7))


def test_split_detections_thresholds():
    s = EdgeSettings(detection_confidence=0.4, phone_confidence=0.3, min_person_height=0.05)
    dets = [
        Detection("person", 0.2, (0.1, 0.1, 0.2, 0.5)),  # low score: kept for ByteTrack stage 2
        Detection("person", 0.9, (0.1, 0.1, 0.12, 0.13)),  # too small
        Detection("phone", 0.31, (0.5, 0.5, 0.51, 0.52)),
        Detection("cup", 0.35, (0.5, 0.5, 0.51, 0.52)),  # below detection_confidence
    ]
    sp = split_detections(dets, s)
    assert sp.persons.shape == (1, 5) and [o.cls for o in sp.objects] == ["phone"]


def test_sim_detector_and_pose_read_ground_truth():
    kps = standing_kps()
    gt = {"persons": [{"aid": 1, "box": BOX, "keypoints": kps, "visible": 1.0}], "objects": [{"cls": "cup", "box": (0.45, 0.5, 0.47, 0.53)}]}
    f = Frame(uuid.uuid4(), 1, 0.0, np.zeros((36, 64, 3), np.uint8), {"gt": gt})
    det = SimDetector(seed=1, miss_rate=0.0, fp_rate=0.0)
    dets = det.detect([f])[0]
    person = next(d for d in dets if d.cls == "person")
    assert abs(person.box[0] - BOX[0]) < 0.05 and person.score > 0.6
    out = SimPose(seed=1).estimate([(f, [person.box]), (f, [(0.0, 0.0, 0.05, 0.05)])])
    assert out[0][0] is not None and np.abs(out[0][0][:, :2] - kps[:, :2]).max() < 0.05
    assert out[1][0] is None  # no matching ground truth person


def test_decode_simcc_argmax():
    sx = np.zeros((17, 384), np.float32)
    sy = np.zeros((17, 512), np.float32)
    sx[:, 100] = 0.9
    sy[:, 300] = 0.8
    coords, scores = decode_simcc(sx, sy)
    assert coords[0].tolist() == [50.0, 150.0] and scores[0] == pytest.approx(0.85)


# ---------------------------------------------------------------------------------- objects & re-ID


def test_objects_are_assigned_to_the_nearest_hands():
    k = standing_kps()
    persons = {"a": (BOX, k), "b": ((0.7, 0.2, 0.8, 0.8), None)}
    cup = Detection("cup", 0.8, (0.47, 0.5, 0.49, 0.53))
    food = Detection("food", 0.8, (0.73, 0.5, 0.76, 0.53))
    far = Detection("cup", 0.8, (0.05, 0.05, 0.06, 0.06))
    res = associate_objects(persons, [cup, food, far])
    assert "drink" in res["a"].dist and "food" in res["b"].dist
    assert all(far not in r.items for r in res.values())


def test_outside_food_needs_a_catalog_and_repeated_mismatch(tmp_path: Path):
    tracker = OutsideFoodTracker()
    for _ in range(3):
        tracker.update([0.4])
    assert tracker.flag
    assert not OutsideFoodTracker().update([])
    assert not OutsideFoodDetector(None).available
    img = np.zeros((40, 40, 3), np.uint8)
    img[:] = (255, 255, 255)
    emb = ColorHistogramEmbedder(parts=1).embed(img, (0.0, 0.0, 1.0, 1.0))
    path = tmp_path / "packaging_catalog.npz"
    np.savez(path, embeddings=np.stack([emb]), embedder=np.array("color_hist"))
    cat = PackagingCatalog.load(path)
    det = OutsideFoodDetector(cat)
    own = det.similarities(img, [Detection("cup", 0.9, (0.0, 0.0, 1.0, 1.0))])
    other = np.zeros((40, 40, 3), np.uint8)
    other[:] = (20, 20, 220)
    foreign = det.similarities(other, [Detection("cup", 0.9, (0.0, 0.0, 1.0, 1.0))])
    assert own[0] > 0.99 and foreign[0] < 0.7
    siglip_path = tmp_path / "siglip_catalog.npz"
    np.savez(siglip_path, embeddings=np.ones((2, 8), np.float32), names=np.array(["a", "b"]), model_id=np.array("google/siglip2"))
    assert not OutsideFoodDetector(PackagingCatalog.load(siglip_path)).available  # no SigLIP encoder loaded


def test_reid_gallery_same_day_matching_and_purge():
    g = ReIDGallery("Asia/Jakarta")
    from tests.conftest import jkt

    e1 = np.array([1.0, 0.0, 0.0])
    t = jkt(10)
    p1 = g.assign("c1:1", "cam1", e1, t, similarity=0.75, window_seconds=120)
    assert p1.startswith("P-20261005-")
    g.track_ended("c1:1", t + 5)
    p2 = g.assign("c2:7", "cam2", np.array([0.99, 0.1, 0.0]), t + 30, similarity=0.75, window_seconds=120)
    assert p2 == p1  # same person on another camera within the window
    p3 = g.assign("c2:8", "cam2", np.array([0.98, 0.15, 0.0]), t + 31, similarity=0.75, window_seconds=120)
    assert p3 != p1  # p1 is already a live track on cam2: not the same person twice
    p4 = g.assign("c1:9", "cam1", np.array([0.0, 1.0, 0.0]), t + 40, similarity=0.75, window_seconds=120)
    assert p4 not in (p1, p3)
    g.maybe_purge(t + 60)
    assert len(g) == 3
    assert g.maybe_purge(jkt(0, 1, day=6)) and len(g) == 0  # local midnight


def test_color_histogram_embedder_is_normalized():
    img = (np.random.default_rng(0).random((60, 30, 3)) * 255).astype(np.uint8)
    e = ColorHistogramEmbedder().embed(img, (0.0, 0.0, 1.0, 1.0))
    assert e is not None and abs(float(np.linalg.norm(e)) - 1.0) < 1e-5
    assert ColorHistogramEmbedder().embed(img, (0.0, 0.0, 0.01, 0.01)) is None
    assert cv2.__version__  # OpenCV imported fine
