from __future__ import annotations

import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
from cctv_contracts.enums import CameraHealthFlag, CameraStatus

from edge_agent.health.camera import CameraHealthMonitor, SourceInfo
from edge_agent.media.blur import anonymize, blur_boxes, head_box
from edge_agent.media.clips import ClipEncoderChain, find_ffmpeg, timeline, write_clip, write_snapshot
from edge_agent.media.privacy import PrivacyMasker
from edge_agent.media.ring_buffer import RingBuffer
from edge_agent.perception.types import Detection


def textured(w: int = 320, h: int = 180, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 140, np.uint8)
    for _ in range(90):
        x, y = int(rng.integers(0, w - 20)), int(rng.integers(0, h - 16))
        cv2.rectangle(img, (x, y), (x + int(rng.integers(6, 20)), y + int(rng.integers(5, 16))), tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    return img


# ---------------------------------------------------------------------------------- privacy


def test_masked_pixels_are_zeroed_before_anything_else():
    m = PrivacyMasker([[(0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)]])
    img = np.full((100, 200, 3), 200, np.uint8)
    out = m.apply(img)
    assert out is img
    assert img[:45, :95].max() == 0 and img[60:, 110:].min() == 200
    assert m.mask(200, 100)[10, 10] and not m.mask(200, 100)[90, 190]
    assert PrivacyMasker([]).apply(img.copy()).sum() == img.sum()


def test_detections_inside_masks_are_dropped():
    m = PrivacyMasker([[(0.0, 0.5), (0.5, 0.5), (0.5, 1.0), (0.0, 1.0)]])
    person_in = Detection("person", 0.9, (0.1, 0.2, 0.2, 0.8))  # foot point (0.15, 0.8) masked
    person_out = Detection("person", 0.9, (0.6, 0.2, 0.7, 0.8))
    phone_in = Detection("phone", 0.9, (0.2, 0.6, 0.22, 0.62))
    kept = m.filter_detections([person_in, person_out, phone_in], 200, 100)
    assert kept == [person_out]


# ---------------------------------------------------------------------------------- blur


def test_head_box_from_keypoints_or_box_top():
    box = (0.4, 0.2, 0.5, 0.8)
    top = head_box(box)
    assert top[1] < 0.2 and top[3] == pytest.approx(0.2 + 0.22 * 0.6)
    kps = np.zeros((17, 3))
    kps[0] = (0.45, 0.25, 0.9)
    kps[3] = (0.44, 0.255, 0.9)
    kps[4] = (0.46, 0.255, 0.9)
    hb = head_box(box, kps)
    assert hb[0] < 0.44 and hb[2] > 0.46 and hb[1] < 0.25 < hb[3]
    kps[:5, 2] = 0.1  # unreliable head keypoints: fall back to the box top
    assert head_box(box, kps) == top


def test_blur_destroys_head_detail_and_leaves_the_rest():
    img = (np.random.default_rng(1).random((200, 200, 3)) * 255).astype(np.uint8)
    orig = img.copy()
    blur_boxes(img, [(0.25, 0.25, 0.5, 0.5)])
    roi_before = orig[55:95, 55:95].astype(float)
    roi_after = img[55:95, 55:95].astype(float)
    assert roi_after.var() < 0.1 * roi_before.var()
    assert np.array_equal(img[120:, 120:], orig[120:, 120:])  # untouched outside the box
    anonymize(img, [])  # no heads, no detector: no-op


# ---------------------------------------------------------------------------------- ring buffer & clips


def _ring(seconds: float = 10.0, fps: float = 5.0, n: int = 100) -> RingBuffer:
    rb = RingBuffer(seconds)
    for k in range(n):
        img = textured(seed=k % 7)
        cv2.circle(img, (60 + k, 60), 12, (255, 255, 255), -1)
        rb.append(1000.0 + k / fps, img, [("c:1", (0.1, 0.1, 0.3, 0.8))], [(0.15, 0.1, 0.25, 0.25)])
    return rb


def test_ring_buffer_keeps_pre_roll_plus_margin():
    rb = _ring(seconds=10.0, n=100)  # 20 s of frames
    frames = rb.between(0, 1e12)
    assert frames[0].ts >= frames[-1].ts - 15.0 - 1e-6  # 10 s pre-roll + 5 s margin
    assert rb.nearest(1010.0).ts == pytest.approx(1010.0)
    assert rb.latest().ts == pytest.approx(1000.0 + 99 / 5)
    rb.append(500.0, textured(), [], [])  # clock went backwards: timeline reset
    assert len(rb) == 1


def test_constant_fps_timeline_duplicates_and_drops():
    rb = RingBuffer(60.0)
    for ts in (0.0, 0.2, 1.0, 1.2):  # 0.4-0.8 s missing
        rb.append(ts, textured(), [], [])
    idx = timeline(rb.between(-1, 10), 0.0, 1.4, 5.0)
    assert len(idx) == 7 and idx[:5] == [0, 1, 1, 1, 1]


def test_snapshot_is_blurred_and_decodable(tmp_path: Path):
    rb = _ring(n=10)
    frame = rb.latest()
    media = write_snapshot(frame, tmp_path / "ev" / "snapshot.jpg", subject_box=(0.1, 0.1, 0.3, 0.8), label="phone_use")
    img = cv2.imread(str(media.path))
    assert img is not None and img.shape[1] == 320 and media.content_type == "image/jpeg"
    raw = frame.decode()
    hx1, hy1, hx2, hy2 = 0.15 * 320, 0.1 * 180, 0.25 * 320, 0.25 * 180
    sl = (slice(int(hy1) + 3, int(hy2) - 3), slice(int(hx1) + 3, int(hx2) - 3))
    assert img[sl].astype(float).var() < raw[sl].astype(float).var()
    assert not list((tmp_path / "ev").glob("*.tmp"))


def _frames_in(path: Path) -> int:
    cap = cv2.VideoCapture(str(path))
    n = 0
    while True:
        ok, _img = cap.read()
        if not ok:
            break
        n += 1
    cap.release()
    return n


def test_clip_writer_produces_a_readable_20s_clip(tmp_path: Path):
    rb = RingBuffer(30.0)
    for k in range(100):
        rb.append(1000.0 + k * 0.2, textured(seed=k % 5), [], [(0.1, 0.1, 0.2, 0.2)])
    media = write_clip(rb.between(0, 1e12), 1000.0, 1020.0, 5.0, tmp_path / "ev" / "clip")
    assert media.size > 0 and media.frames == 100
    assert media.content_type in ("video/mp4", "video/webm")
    assert 95 <= _frames_in(media.path) <= 101


def test_ffmpeg_from_imageio_produces_h264_mp4(tmp_path: Path):
    if find_ffmpeg() is None:
        pytest.skip("no ffmpeg binary (system or imageio-ffmpeg)")
    rb = _ring(n=30)
    media = write_clip(rb.between(0, 1e12), 1000.0, 1006.0, 5.0, tmp_path / "clip", chain=ClipEncoderChain())
    assert media.codec == "h264" and media.content_type == "video/mp4" and media.path.suffix == ".mp4"
    assert _frames_in(media.path) >= 25


def test_opencv_fallback_chain_without_ffmpeg(tmp_path: Path):
    rb = _ring(n=20)
    media = write_clip(rb.between(0, 1e12), 1000.0, 1004.0, 5.0, tmp_path / "clip", chain=ClipEncoderChain(ffmpeg_binary=""))
    assert media.codec in ("h264", "vp8", "mpeg4") and _frames_in(media.path) >= 15


# ---------------------------------------------------------------------------------- camera health


def _monitor(tmp_path: Path) -> CameraHealthMonitor:
    return CameraHealthMonitor(uuid.uuid4(), tmp_path / "references", analysis_fps=5.0)


def _info(t: float) -> SourceInfo:
    return SourceInfo(connected=True, last_frame_at=t, input_fps=25.0, width=320, height=180, codec="h264")


def _run(mon: CameraHealthMonitor, frames, t0: float, seconds: float, people=()):
    t = t0
    while t < t0 + seconds:
        mon.observe(t, frames(t) if callable(frames) else frames, people)
        t += 0.5
    return t


def test_normal_scene_is_clean(tmp_path: Path):
    mon = _monitor(tmp_path)
    scene = textured()
    t = _run(mon, scene, 0.0, 120.0)
    h = mon.evaluate(t, _info(t), 5.0)
    assert h.status is CameraStatus.ONLINE and h.flags == [] and mon.reference_path.exists()
    assert h.brightness and h.sharpness and h.drift_score is not None and h.drift_score < 0.2


def test_busy_static_scene_never_reports_moved(tmp_path: Path):
    mon = _monitor(tmp_path)
    scene = textured()
    rng = np.random.default_rng(3)

    def frame(_t):
        img = scene.copy()
        boxes = []
        for _ in range(6):  # people moving around, covering parts of the view
            x, y = int(rng.integers(0, 280)), int(rng.integers(0, 120))
            cv2.rectangle(img, (x, y), (x + 30, y + 60), tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
            boxes.append((x / 320, y / 180, (x + 30) / 320, (y + 60) / 180))
        frame.boxes = boxes
        return img

    t = 0.0
    while t < 400.0:
        img = frame(t)
        mon.observe(t, img, frame.boxes)
        assert CameraHealthFlag.MOVED not in mon.evaluate(t, _info(t), 5.0).flags
        t += 0.5


def test_moved_camera_detected_after_20s_and_reference_reset(tmp_path: Path):
    mon = _monitor(tmp_path)
    scene = textured(seed=5)
    t = _run(mon, scene, 0.0, 30.0)
    shifted = np.roll(np.roll(scene, 40, axis=1), 25, axis=0)
    t1 = _run(mon, shifted, t, 15.0)
    assert CameraHealthFlag.MOVED not in mon.evaluate(t1, _info(t1), 5.0).flags  # not yet 20 s
    t2 = _run(mon, shifted, t1, 30.0)
    h = mon.evaluate(t2, _info(t2), 5.0)
    assert CameraHealthFlag.MOVED in h.flags and h.status is CameraStatus.DEGRADED and h.drift_score > 0.5
    mon.reset_reference()
    t3 = _run(mon, shifted, t2, 60.0)
    assert CameraHealthFlag.MOVED not in mon.evaluate(t3, _info(t3), 5.0).flags


def test_rotated_view_is_detected(tmp_path: Path):
    mon = _monitor(tmp_path)
    scene = textured(seed=8)
    t = _run(mon, scene, 0.0, 30.0)
    rot = cv2.warpAffine(scene, cv2.getRotationMatrix2D((160, 90), 12, 1.0), (320, 180), borderValue=(140, 140, 140))
    t = _run(mon, rot, t, 45.0)
    assert CameraHealthFlag.MOVED in mon.evaluate(t, _info(t), 5.0).flags


def test_blocked_lens_and_low_light(tmp_path: Path):
    mon = _monitor(tmp_path)
    flat = np.full((180, 320, 3), 120, np.uint8)
    t = _run(mon, flat, 0.0, 9.0)
    assert CameraHealthFlag.BLOCKED not in mon.evaluate(t, _info(t), 5.0).flags
    t = _run(mon, flat, t, 5.0)
    assert CameraHealthFlag.BLOCKED in mon.evaluate(t, _info(t), 5.0).flags
    mon2 = _monitor(tmp_path)
    dark = (textured() * 0.15).astype(np.uint8)
    t = _run(mon2, dark, 0.0, 25.0)
    assert CameraHealthFlag.LOW_LIGHT not in mon2.evaluate(t, _info(t), 5.0).flags
    t = _run(mon2, dark, t, 10.0)
    h = mon2.evaluate(t, _info(t), 5.0)
    assert CameraHealthFlag.LOW_LIGHT in h.flags and CameraHealthFlag.MOVED not in h.flags


def test_offline_low_fps_and_disabled(tmp_path: Path):
    mon = _monitor(tmp_path)
    t = _run(mon, textured(), 0.0, 20.0)
    assert mon.evaluate(t + 11.0, _info(t), 5.0).status is CameraStatus.OFFLINE
    assert mon.evaluate(t, SourceInfo(), None).status is CameraStatus.OFFLINE
    h = mon.evaluate(t, _info(t), 2.0)
    assert CameraHealthFlag.LOW_FPS in h.flags and h.status is CameraStatus.DEGRADED
    assert mon.evaluate(t, _info(t), 5.0, enabled=False).status is CameraStatus.DISABLED
