from __future__ import annotations

import cv2
import numpy as np

from edge_agent.perception.tracker import ByteTracker, CameraMotionCompensator, KalmanFilterXYAH


def _step(tr: ByteTracker, dets: list[list[float]], t: float):
    return tr.update(np.array(dets, dtype=float).reshape(-1, 5), t)


def _ids_by_x(res) -> dict[str, float]:
    return {o.track_id: (o.box[0] + o.box[2]) / 2 for o in res.tracks if o.updated}


def test_track_ids_are_camera_scoped_and_need_two_frames():
    tr = ByteTracker("abcdef12-3456-7890")
    r0 = _step(tr, [[0.4, 0.3, 0.5, 0.7, 0.9]], 0.0)
    assert r0.tracks == []  # tentative: no id yet
    r1 = _step(tr, [[0.41, 0.3, 0.51, 0.7, 0.9]], 0.2)
    assert [o.track_id for o in r1.tracks] == ["abcdef12:1"]


def test_crossing_persons_keep_ids():
    tr = ByteTracker("cam")
    fps = 5.0
    first: dict[str, float] = {}
    last: dict[str, float] = {}
    for i in range(40):
        t = i / fps
        ax = 0.1 + 0.02 * i
        bx = 0.86 - 0.02 * i
        res = _step(tr, [[ax, 0.30, ax + 0.08, 0.62, 0.9], [bx, 0.36, bx + 0.09, 0.72, 0.85]], t)
        for tid, x in _ids_by_x(res).items():
            first.setdefault(tid, x)
            last[tid] = x
    assert len(first) == 2, first
    moves = sorted(last[tid] - first[tid] for tid in first)
    # One id moved right the whole time and the other left: no identity swap at the crossing.
    assert moves[0] < -0.5 and moves[1] > 0.5


def test_occlusion_within_buffer_keeps_id():
    tr = ByteTracker("cam", track_buffer_seconds=3.0)
    ids = set()
    t = 0.0
    for i in range(10):
        x = 0.2 + 0.01 * i
        res = _step(tr, [[x, 0.3, x + 0.08, 0.6, 0.9]], t)
        ids |= set(_ids_by_x(res))
        t += 0.2
    for _ in range(7):  # 1.4 s without detections
        res = _step(tr, [], t)
        assert res.removed == []
        t += 0.2
    for i in range(5):
        x = 0.37 + 0.01 * i
        res = _step(tr, [[x, 0.3, x + 0.08, 0.6, 0.9]], t)
        ids |= set(_ids_by_x(res))
        t += 0.2
    assert len(ids) == 1


def test_lost_beyond_buffer_reports_removed_and_new_id():
    tr = ByteTracker("cam", track_buffer_seconds=3.0)
    t = 0.0
    for _ in range(5):
        _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.9]], t)
        t += 0.2
    removed: list[str] = []
    for _ in range(20):  # 4 s gap
        removed += _step(tr, [], t).removed
        t += 0.2
    assert removed == ["cam:1"]
    for _ in range(3):
        res = _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.9]], t)
        t += 0.2
    assert [o.track_id for o in res.tracks] == ["cam:2"]


def test_new_person_gets_new_id():
    tr = ByteTracker("cam")
    for i in range(4):
        _step(tr, [[0.1, 0.3, 0.2, 0.6, 0.9]], i * 0.2)
    ids = set()
    for i in range(4, 8):
        res = _step(tr, [[0.1, 0.3, 0.2, 0.6, 0.9], [0.7, 0.3, 0.8, 0.6, 0.9]], i * 0.2)
        ids |= set(_ids_by_x(res))
    assert ids == {"cam:1", "cam:2"}


def test_low_score_detections_keep_track_alive():
    tr = ByteTracker("cam", high_thresh=0.35)
    t = 0.0
    for _ in range(5):
        _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.9]], t)
        t += 0.2
    for _ in range(6):  # partially occluded: low score, second association stage
        res = _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.2]], t)
        assert [o.track_id for o in res.tracks if o.updated] == ["cam:1"]
        t += 0.2
    res = _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.9]], t)
    assert [o.track_id for o in res.tracks] == ["cam:1"]


def test_low_score_detection_never_starts_a_track():
    tr = ByteTracker("cam", high_thresh=0.35)
    for i in range(5):
        res = _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.2]], i * 0.2)
    assert res.tracks == []


def test_single_frame_false_positive_gets_no_id():
    tr = ByteTracker("cam")
    _step(tr, [[0.5, 0.5, 0.6, 0.8, 0.9]], 0.0)
    res = _step(tr, [], 0.2)
    assert res.tracks == [] and res.removed == []
    for i in range(2, 5):
        res = _step(tr, [[0.1, 0.1, 0.2, 0.4, 0.9]], i * 0.2)
    assert [o.track_id for o in res.tracks] == ["cam:1"]  # numbering not consumed by the FP


def test_empty_frames_are_harmless():
    tr = ByteTracker("cam")
    for i in range(10):
        res = _step(tr, [], i * 0.2)
        assert res.tracks == [] and res.removed == []


def test_low_fps_walking_person_is_one_track():
    tr = ByteTracker("cam")
    ids = set()
    for i in range(12):  # 2 fps, ~0.68 box heights per frame: consecutive boxes never overlap
        x = 0.05 + 0.065 * i
        res = _step(tr, [[x, 0.3, x + 0.06, 0.47, 0.9]], i * 0.5)
        ids |= set(_ids_by_x(res))
    assert len(ids) == 1


def test_clock_going_backwards_does_not_extrapolate():
    tr = ByteTracker("cam")
    for i in range(4):
        _step(tr, [[0.2 + 0.01 * i, 0.3, 0.3 + 0.01 * i, 0.6, 0.9]], 10.0 + i * 0.2)
    res = _step(tr, [[0.24, 0.3, 0.34, 0.6, 0.9]], 5.0)  # clock jumped back
    assert [o.track_id for o in res.tracks if o.updated] == ["cam:1"]


def test_kalman_matches_constant_velocity():
    kf = KalmanFilterXYAH()
    mean, cov = kf.initiate((0.5, 0.5, 0.4, 0.3))
    for i in range(1, 30):
        mean, cov = kf.predict(mean, cov, 0.2)
        mean, cov = kf.update(mean, cov, (0.5 + 0.05 * i * 0.2, 0.5, 0.4, 0.3))
    assert abs(mean[4] - 0.05) < 0.01  # learned the velocity (units per second)
    assert all(c[0] > 0 and c[2] > 0 for c in cov)


def test_affine_compensation_moves_tracks():
    tr = ByteTracker("cam")
    for i in range(3):
        _step(tr, [[0.2, 0.3, 0.3, 0.6, 0.9]], i * 0.2)
    tr.apply_affine(np.array([[1.0, 0.0, 0.1], [0.0, 1.0, 0.0]]))
    res = _step(tr, [[0.3, 0.3, 0.4, 0.6, 0.9]], 0.6)
    assert [o.track_id for o in res.tracks if o.updated] == ["cam:1"]


def test_camera_motion_estimate_recovers_translation():
    rng = np.random.default_rng(0)
    img = np.zeros((240, 320, 3), np.uint8)
    for _ in range(80):
        x, y = rng.integers(0, 300), rng.integers(0, 220)
        cv2.rectangle(img, (int(x), int(y)), (int(x) + 15, int(y) + 12), tuple(int(c) for c in rng.integers(40, 255, 3)), -1)
    cmc = CameraMotionCompensator(width=320)
    assert cmc.estimate(img) is None
    shifted = np.roll(img, 8, axis=1)
    m = cmc.estimate(shifted)
    assert m is not None
    assert abs(m[0, 2] - 8 / 320) < 0.01 and abs(m[1, 2]) < 0.01
