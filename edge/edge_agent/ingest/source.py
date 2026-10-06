"""Camera frame sources (CV-FR-01, architecture 3.1 #1).

Every source keeps only its *newest* frame; the runtime samples it at the camera's
``analysis_fps`` and skips stale frames (same ``seq``).

* :class:`OpenCVSource` – ``rtsp://``, ``rtsps://``, ``rtmp://``, ``http(s)://`` (MJPEG) and
  ``file://`` (looped, paced at the file's frame rate) through OpenCV/FFmpeg in a reader thread.
  RTSP uses TCP; open/read timeouts are bounded; the reader reconnects with exponential backoff
  (1 s doubling to 30 s) and reports fps, resolution, codec, last-frame time, reconnects and the
  last error (credentials masked).
* :class:`SimSource` – ``sim://<camera_key>`` renders the shared demo café
  (:mod:`edge_agent.sim`) at the clock's current time and attaches ground truth to the frame.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote, urlparse
from uuid import UUID

import cv2
import numpy as np

from ..clock import Clock
from ..health.camera import SourceInfo
from ..logging import mask_url
from ..perception.types import Frame

log = logging.getLogger(__name__)

# RTSP over TCP is far more robust than UDP on store networks (and needed behind NAT).
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

OPEN_TIMEOUT_MS = 8000
READ_TIMEOUT_MS = 8000
MAX_BACKOFF = 30.0


class FrameSource(Protocol):
    camera_id: UUID
    url: str

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def latest(self) -> Frame | None: ...

    def info(self) -> SourceInfo: ...


def file_url_to_path(url: str) -> Path:
    """``file:///C:/x.mp4`` / ``file:///data/x.mp4`` / ``file://x.mp4`` -> filesystem path."""
    rest = url[len("file://") :]
    rest = unquote(rest)
    if os.name == "nt" and len(rest) >= 3 and rest[0] == "/" and rest[2] == ":":
        rest = rest[1:]
    return Path(rest)


def fourcc_to_str(value: float) -> str | None:
    """Decode OpenCV's FOURCC property (``0`` / garbage -> ``None``)."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    chars = "".join(chr((v >> (8 * i)) & 0xFF) for i in range(4))
    chars = chars.strip("\x00 ").strip()
    if not chars or not all(32 <= ord(c) < 127 for c in chars):
        return None
    return chars.lower()


def open_capture(url: str) -> cv2.VideoCapture:
    """Open a capture with bounded timeouts (``file://`` URLs are opened as paths)."""
    target = str(file_url_to_path(url)) if url.lower().startswith("file://") else url
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, OPEN_TIMEOUT_MS, cv2.CAP_PROP_READ_TIMEOUT_MSEC, READ_TIMEOUT_MS]
    cap = cv2.VideoCapture(target, cv2.CAP_FFMPEG, params)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(target)  # let OpenCV pick another backend (e.g. MJPEG over HTTP)
    return cap


class OpenCVSource:
    def __init__(self, camera_id: UUID, url: str, *, clock: Clock | None = None) -> None:
        self.camera_id = camera_id
        self.url = url
        self.is_file = url.lower().startswith("file://")
        self._clock_fn: Callable[[], float] = clock.time if clock is not None else time.time
        self._lock = threading.Lock()
        self._frame: Frame | None = None
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._info = SourceInfo()
        self._fps_ema: float | None = None
        self._last_read_mono: float | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"source-{str(self.camera_id)[:8]}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def latest(self) -> Frame | None:
        with self._lock:
            return self._frame

    def info(self) -> SourceInfo:
        with self._lock:
            i = self._info
            return SourceInfo(i.connected, i.last_frame_at, self._fps_ema, i.width, i.height, i.codec, i.reconnects, i.error)

    def _set_error(self, msg: str) -> None:
        with self._lock:
            self._info.error = mask_url(msg)
            self._info.connected = False

    def _run(self) -> None:
        backoff = 1.0
        attempt = 0
        while not self._stop.is_set():
            if attempt > 0:
                with self._lock:
                    self._info.reconnects += 1
            attempt += 1
            if self.is_file and not file_url_to_path(self.url).exists():
                self._set_error(f"file not found: {file_url_to_path(self.url)}")
                self._stop.wait(5.0)
                continue
            cap = open_capture(self.url)
            if not cap.isOpened():
                cap.release()
                self._set_error(f"cannot open stream {mask_url(self.url)}")
                log.warning(
                    "camera stream unavailable; retrying in %.0f s",
                    backoff,
                    extra={"camera_id": str(self.camera_id), "url": mask_url(self.url)},
                )
                self._stop.wait(backoff)
                backoff = min(MAX_BACKOFF, backoff * 2)
                continue
            backoff = 1.0
            file_fps = cap.get(cv2.CAP_PROP_FPS) if self.is_file else 0.0
            frame_interval = 1.0 / file_fps if file_fps and 0 < file_fps < 240 else 0.1
            with self._lock:
                self._info.connected = True
                self._info.error = None
                self._info.codec = fourcc_to_str(cap.get(cv2.CAP_PROP_FOURCC))
            try:
                self._read_loop(cap, frame_interval)
            finally:
                cap.release()
                with self._lock:
                    self._info.connected = False
            if not self._stop.is_set():
                self._stop.wait(backoff)

    def _read_loop(self, cap: cv2.VideoCapture, frame_interval: float) -> None:
        next_t = time.monotonic()
        failures = 0
        while not self._stop.is_set():
            ok, img = cap.read()
            if not ok or img is None:
                if self.is_file and failures == 0:
                    # End of file: loop from the start.
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    failures += 1
                    continue
                self._set_error("stream read failed (camera disconnected or timed out)")
                return
            failures = 0
            mono = time.monotonic()
            if self._last_read_mono is not None:
                dt = mono - self._last_read_mono
                if dt > 0:
                    inst = 1.0 / dt
                    self._fps_ema = inst if self._fps_ema is None else 0.9 * self._fps_ema + 0.1 * inst
            self._last_read_mono = mono
            ts = self._clock_fn()
            with self._lock:
                self._seq += 1
                self._frame = Frame(self.camera_id, self._seq, ts, img)
                self._info.last_frame_at = ts
                self._info.width = int(img.shape[1])
                self._info.height = int(img.shape[0])
            if self.is_file:
                next_t += frame_interval
                delay = next_t - time.monotonic()
                if delay > 0:
                    self._stop.wait(delay)
                else:
                    next_t = time.monotonic()


class SimSource:
    """``sim://<camera_key>`` – renders the shared simulated café."""

    def __init__(self, camera_id: UUID, url: str, *, world: object, clock: Clock, width: int = 1280) -> None:
        from ..sim.render import SceneRenderer

        self.camera_id = camera_id
        self.url = url
        self.key = urlparse(url).netloc or url[len("sim://") :].strip("/")
        self.world = world
        self.clock = clock
        self._renderer: SceneRenderer | None = None
        self._error: str | None = None
        try:
            self._renderer = SceneRenderer(self.key, width)
        except KeyError:
            self._error = f"unknown simulated camera {self.key!r} (use cam_entrance, cam_bar or cam_seating)"
        self._frame: Frame | None = None
        self._seq = 0
        self._step = -1
        self._lock = threading.Lock()
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def latest(self) -> Frame | None:
        if self._renderer is None or not self._running:
            return self._frame
        world = self.world
        world.advance_to(self.clock.time())  # type: ignore[attr-defined]
        step = world.step_count  # type: ignore[attr-defined]
        if step != self._step:
            img, gt = self._renderer.render(world)  # type: ignore[arg-type]
            with self._lock:
                self._seq += 1
                self._step = step
                self._frame = Frame(self.camera_id, self._seq, float(world.t), img, {"gt": gt})  # type: ignore[attr-defined]
        return self._frame

    def info(self) -> SourceInfo:
        f = self._frame
        r = self._renderer
        return SourceInfo(
            connected=self._renderer is not None and self._running,
            last_frame_at=self.clock.time() if (r is not None and self._running) else (f.ts if f else None),
            input_fps=5.0 if r is not None else None,
            width=r.width if r else None,
            height=r.height if r else None,
            codec="sim" if r else None,
            reconnects=0,
            error=self._error,
        )

    def render_once(self) -> np.ndarray | None:
        if self._renderer is None:
            return None
        img, _gt = self._renderer.render(self.world)  # type: ignore[arg-type]
        return img
