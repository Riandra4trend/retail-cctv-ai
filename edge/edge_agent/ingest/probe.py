"""Probe a stream URL for the camera setup wizard (CV-FR-01, ``probe_camera`` command).

The stream is opened in a worker thread with a hard deadline (OpenCV/FFmpeg calls can block),
up to 3 frames are read, and the result reports resolution, fps, codec (decoded FOURCC) and a
downscaled JPEG snapshot (base64). Errors are turned into short, user-facing messages and never
contain credentials. ``sim://`` URLs render a frame of the demo café.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np
from cctv_contracts.commands import ProbeResult
from cctv_contracts.config import ALLOWED_STREAM_SCHEMES

from ..logging import mask_url
from .source import file_url_to_path, fourcc_to_str, open_capture

log = logging.getLogger(__name__)

PROBE_FAILED = "The probe failed on the edge box. Check the URL and that the camera is reachable, then try again."


def jpeg_b64(image: np.ndarray, width: int = 640, quality: int = 75) -> str:
    h, w = image.shape[:2]
    if w > width:
        image = cv2.resize(image, (width, max(1, int(round(h * width / w)))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return base64.b64encode(buf.tobytes()).decode("ascii")


@dataclass
class _Outcome:
    result: ProbeResult | None = None
    done: threading.Event = field(default_factory=threading.Event)


def _probe_sim(url: str, snapshot_width: int) -> ProbeResult:
    from ..sim.render import SceneRenderer
    from ..sim.world import SimWorld

    key = url[len("sim://") :].strip("/")
    try:
        renderer = SceneRenderer(key, 1280)
    except KeyError:
        return ProbeResult(ok=False, error=f"Unknown simulated camera {key!r}; use cam_entrance, cam_bar or cam_seating.")
    world = SimWorld(time.time(), seed=7)
    img, _gt = renderer.render(world)
    return ProbeResult(ok=True, width=img.shape[1], height=img.shape[0], fps=5.0, codec="sim", snapshot_jpeg_b64=jpeg_b64(img, snapshot_width))


def _worker(url: str, snapshot_width: int, out: _Outcome) -> None:
    try:
        if url.lower().startswith("file://") and not file_url_to_path(url).exists():
            out.result = ProbeResult(ok=False, error="The video file does not exist on the edge box.")
            return
        cap = open_capture(url)
        try:
            if not cap.isOpened():
                out.result = ProbeResult(
                    ok=False,
                    error="Could not open the stream. Check the URL, the username/password and that the camera is reachable from the edge box.",
                )
                return
            frame = None
            for _ in range(3):
                ok, img = cap.read()
                if ok and img is not None:
                    frame = img
                    break
            if frame is None:
                out.result = ProbeResult(ok=False, error="The stream opened but no video frame could be decoded (unsupported codec or no video track).")
                return
            fps = cap.get(cv2.CAP_PROP_FPS)
            fps_val = float(fps) if fps and 0 < fps < 240 else None
            out.result = ProbeResult(
                ok=True,
                width=int(frame.shape[1]),
                height=int(frame.shape[0]),
                fps=round(fps_val, 2) if fps_val else None,
                codec=fourcc_to_str(cap.get(cv2.CAP_PROP_FOURCC)),
                snapshot_jpeg_b64=jpeg_b64(frame, snapshot_width),
            )
        finally:
            cap.release()
    except Exception:  # never leak a traceback, an exception message or credentials to the UI
        log.warning("probe failed for %s", mask_url(url), exc_info=True)
        out.result = ProbeResult(ok=False, error=PROBE_FAILED)
    finally:
        out.done.set()


def probe_stream(url: str, timeout: float = 8.0, snapshot_width: int = 640) -> ProbeResult:
    url = url.strip()
    if not url.lower().startswith(ALLOWED_STREAM_SCHEMES):
        return ProbeResult(ok=False, error="Unsupported URL; use rtsp://, rtsps://, rtmp://, http(s)://, file:// or sim://.")
    if url.lower().startswith("sim://"):
        return _probe_sim(url, snapshot_width)
    out = _Outcome()
    th = threading.Thread(target=_worker, args=(url, snapshot_width, out), name="probe", daemon=True)
    th.start()
    if not out.done.wait(timeout):
        return ProbeResult(ok=False, error=f"Timed out after {timeout:.0f} s: the camera did not answer. Check the address, port and network.")
    return out.result or ProbeResult(ok=False, error=PROBE_FAILED)
