"""Event media: blurred snapshot (JPEG) and blurred 20 s clip (CV-FR-83).

* **Snapshot** – the buffered frame nearest to the trigger time, every head blurred, the subject
  box and a label drawn on top.
* **Clip** – the frames in ``[trigger - pre, trigger + post]`` laid onto a constant-fps timeline
  (frames are duplicated or dropped so playback speed is real time even when analysis frames
  were skipped), every head blurred, encoded by the first working encoder of the chain:

  1. ``ffmpeg`` (libx264, yuv420p, ``+faststart``) fed raw frames over stdin – the system binary,
     else the static build bundled with ``imageio-ffmpeg``,
  2. OpenCV ``avc1`` (H.264 MP4, needs an OpenH264/FFmpeg build with an encoder),
  3. OpenCV ``VP80`` (WebM),
  4. OpenCV ``mp4v`` (MPEG-4 Part 2) as the last resort.

  The chosen codec and content type are recorded so the upload carries the right MIME type.

Frames are blurred in memory before they reach any encoder; nothing unblurred is ever written to
disk. Files are written to a temporary name and atomically renamed.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import cv2
import numpy as np

from ..perception.types import Box
from .blur import FaceDetector, anonymize
from .ring_buffer import BufferedFrame

log = logging.getLogger(__name__)

SNAPSHOT_QUALITY = 85


@dataclass(slots=True)
class EncodedMedia:
    path: Path
    content_type: str
    codec: str
    frames: int = 1
    width: int = 0
    height: int = 0

    @property
    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def draw_subject(image: np.ndarray, box: Box | None, label: str | None, color: tuple[int, int, int] = (0, 64, 255)) -> None:
    if box is None:
        return
    h, w = image.shape[:2]
    x1, y1 = int(box[0] * w), int(box[1] * h)
    x2, y2 = int(box[2] * w), int(box[3] * h)
    t = max(2, w // 400)
    cv2.rectangle(image, (x1, y1), (x2, y2), color, t)
    if label:
        scale = max(0.45, w / 1600.0)
        (tw, th), base = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, max(1, t - 1))
        ty = max(th + 4, y1 - 4)
        cv2.rectangle(image, (x1, ty - th - 4), (x1 + tw + 6, ty + base), color, -1)
        cv2.putText(image, label, (x1 + 3, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), max(1, t - 1), cv2.LINE_AA)


def write_snapshot(
    frame: BufferedFrame,
    out_path: Path,
    *,
    subject_box: Box | None = None,
    label: str | None = None,
    face_detector: FaceDetector | None = None,
    quality: int = SNAPSHOT_QUALITY,
    max_width: int | None = None,
) -> EncodedMedia:
    img = frame.decode()
    anonymize(img, frame.heads, face_detector)  # blur first: nothing unblurred is encoded
    draw_subject(img, subject_box, label)
    if max_width and img.shape[1] > max_width:
        nh = int(round(img.shape[0] * max_width / img.shape[1]))
        img = cv2.resize(img, (max_width, nh), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise ValueError("snapshot encoding failed")
    _atomic_write(out_path, buf.tobytes())
    return EncodedMedia(out_path, "image/jpeg", "jpeg", 1, img.shape[1], img.shape[0])


def timeline(frames: Sequence[BufferedFrame], t0: float, t1: float, fps: float) -> list[int]:
    """Index of the frame shown at each step of a constant-``fps`` timeline over [t0, t1]."""
    if not frames or t1 <= t0 or fps <= 0:
        return []
    n = max(1, int(round((t1 - t0) * fps)))
    times = np.array([f.ts for f in frames])
    steps = t0 + np.arange(n) / fps
    idx = np.searchsorted(times, steps + 1e-6, side="right") - 1
    return np.clip(idx, 0, len(frames) - 1).astype(int).tolist()


# --------------------------------------------------------------------------------------------
# Encoders
# --------------------------------------------------------------------------------------------


class _FfmpegEncoder:
    codec = "h264"
    content_type = "video/mp4"
    suffix = ".mp4"

    def __init__(self, binary: str, crf: int = 26) -> None:
        self.binary = binary
        self.crf = crf

    def encode(self, images: list[np.ndarray], fps: float, path: Path) -> bool:
        h, w = images[0].shape[:2]
        cmd = [
            self.binary, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:.3f}", "-i", "-",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(self.crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(path),
        ]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as exc:
            log.debug("ffmpeg not runnable: %s", exc)
            return False
        assert proc.stdin is not None
        try:
            for img in images:
                proc.stdin.write(np.ascontiguousarray(img).tobytes())
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            _out, err = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            return False
        if proc.returncode != 0:
            log.warning("ffmpeg encoding failed: %s", (err or b"").decode(errors="replace")[-300:])
            return False
        return path.exists() and path.stat().st_size > 0


class _CvEncoder:
    def __init__(self, fourcc: str, suffix: str, content_type: str, codec: str) -> None:
        self.fourcc = fourcc
        self.suffix = suffix
        self.content_type = content_type
        self.codec = codec
        self.unavailable = False  # the codec could not even be opened on this host

    def encode(self, images: list[np.ndarray], fps: float, path: Path) -> bool:
        h, w = images[0].shape[:2]
        prev = cv2.utils.logging.getLogLevel()
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
        try:
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*self.fourcc), float(fps), (w, h))
            if not writer.isOpened():
                self.unavailable = True
                return False
            try:
                for img in images:
                    writer.write(img)
            finally:
                writer.release()
        except cv2.error as exc:
            log.debug("OpenCV %s writer failed: %s", self.fourcc, exc)
            return False
        finally:
            cv2.utils.logging.setLogLevel(prev)
        return path.exists() and path.stat().st_size > 0


def find_ffmpeg() -> str | None:
    """System ``ffmpeg`` on PATH, else the static build shipped with ``imageio-ffmpeg``."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        return exe if exe and Path(exe).exists() else None
    except Exception:  # package missing or binary not available for this platform
        return None


class ClipEncoderChain:
    """Encoder chain with a per-process memory of encoders that do not work on this host.

    ``ffmpeg_binary=""`` disables the ffmpeg step (tests of the OpenCV fallbacks).
    """

    _broken: ClassVar[set[str]] = set()
    _lock = threading.Lock()

    def __init__(self, ffmpeg_binary: str | None = None, *, crf: int = 26) -> None:
        binary = ffmpeg_binary if ffmpeg_binary is not None else find_ffmpeg()
        self.encoders: list[_FfmpegEncoder | _CvEncoder] = []
        if binary:
            self.encoders.append(_FfmpegEncoder(binary, crf=crf))
        self.encoders += [
            _CvEncoder("avc1", ".mp4", "video/mp4", "h264"),
            _CvEncoder("VP80", ".webm", "video/webm", "vp8"),
            _CvEncoder("mp4v", ".mp4", "video/mp4", "mpeg4"),
        ]

    def encode(self, images: list[np.ndarray], fps: float, base: Path) -> EncodedMedia:
        if not images:
            raise ValueError("no frames to encode")
        base.parent.mkdir(parents=True, exist_ok=True)
        errors: list[str] = []
        for enc in self.encoders:
            key = f"{type(enc).__name__}:{getattr(enc, 'fourcc', 'ffmpeg')}"
            if key in self._broken:
                continue
            final = base.with_suffix(enc.suffix)
            tmp = final.with_name(final.stem + ".tmp" + enc.suffix)
            try:
                ok = enc.encode(images, fps, tmp)
            except Exception as exc:  # an encoder must never take the event pipeline down
                log.warning("clip encoder %s raised: %s", key, exc)
                ok = False
            if ok:
                os.replace(tmp, final)
                h, w = images[0].shape[:2]
                return EncodedMedia(final, enc.content_type, enc.codec, len(images), w, h)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            errors.append(key)
            if isinstance(enc, _CvEncoder) and enc.unavailable:
                with self._lock:
                    self._broken.add(key)  # do not retry (and re-log) a missing codec every clip
        raise RuntimeError("no working video encoder (tried " + ", ".join(errors) + ")")


def write_clip(
    frames: Sequence[BufferedFrame],
    t0: float,
    t1: float,
    fps: float,
    base_path: Path,
    *,
    face_detector: FaceDetector | None = None,
    max_width: int | None = None,
    chain: ClipEncoderChain | None = None,
) -> EncodedMedia:
    """Blur and encode the frames between ``t0`` and ``t1`` at a constant ``fps``."""
    frames = sorted(frames, key=lambda f: f.ts)
    idx = timeline(frames, t0, t1, fps)
    if not idx:
        raise ValueError("no frames in the clip window")
    cache: dict[int, np.ndarray] = {}
    size: tuple[int, int] | None = None
    images: list[np.ndarray] = []
    for i in idx:
        img = cache.get(i)
        if img is None:
            img = frames[i].decode()
            anonymize(img, frames[i].heads, face_detector)
            if size is None:
                h, w = img.shape[:2]
                if max_width and w > max_width:
                    h, w = int(round(h * max_width / w)), max_width
                size = (w - (w % 2), h - (h % 2))  # yuv420p needs even dimensions
            if (img.shape[1], img.shape[0]) != size:
                img = cv2.resize(img, size, interpolation=cv2.INTER_AREA)
            cache[i] = img
        images.append(img)
    return (chain or ClipEncoderChain()).encode(images, fps, base_path)


def reencode_smaller(media: EncodedMedia, *, chain: ClipEncoderChain | None = None) -> EncodedMedia | None:
    """Re-encode at half resolution (used once when the backend answers 413)."""
    try:
        if media.content_type == "image/jpeg":
            img = cv2.imread(str(media.path))
            if img is None:
                return None
            img = cv2.resize(img, (max(16, img.shape[1] // 2), max(16, img.shape[0] // 2)), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
            if not ok:
                return None
            out = media.path.with_name(media.path.stem + "_small.jpg")
            _atomic_write(out, buf.tobytes())
            return EncodedMedia(out, "image/jpeg", "jpeg", 1, img.shape[1], img.shape[0])
        cap = cv2.VideoCapture(str(media.path))
        fps = cap.get(cv2.CAP_PROP_FPS) or 5.0
        images: list[np.ndarray] = []
        while True:
            ok, img = cap.read()
            if not ok:
                break
            w, h = img.shape[1] // 2, img.shape[0] // 2
            images.append(cv2.resize(img, (w - w % 2, h - h % 2), interpolation=cv2.INTER_AREA))
        cap.release()
        if not images:
            return None
        enc_chain = chain or ClipEncoderChain(crf=32)
        return enc_chain.encode(images, float(fps) if fps > 0 else 5.0, media.path.with_name(media.path.stem + "_small"))
    except (OSError, RuntimeError, cv2.error, ValueError) as exc:
        log.warning("re-encoding %s failed: %s", media.path.name, exc)
        return None
