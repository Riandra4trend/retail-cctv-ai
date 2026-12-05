"""Live view relay (CV-FR-90).

While a viewer is connected the backend renews ``live_start`` (TTL); the relay then publishes
privacy-masked, optionally face-blurred (``EdgeSettings.live_face_blur``), downscaled JPEG frames
(quality 70) on core NATS ``cctv.live.<store>.<camera>`` at most ``max_fps`` (also capped by
``live_max_fps``), with the overlay metadata as the ``Cctv-Live-Meta`` header
(:class:`~cctv_contracts.messages.LiveFrameMeta`: normalized boxes, role, state, phone, zones,
outside-assigned-zone and zone counts). Sessions expire automatically when not renewed; at most
``live_max_cameras`` (default 8) cameras can be live at once.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import cv2
import numpy as np
from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.messages import LiveFrameMeta
from cctv_contracts.subjects import LIVE_META_HEADER, live_subject

from ..media.blur import blur_boxes
from ..perception.types import Box

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

LIVE_JPEG_QUALITY = 70
Publisher = Callable[[str, bytes, dict[str, str]], None]


@dataclass(slots=True)
class LiveSession:
    camera_id: UUID
    expires_at: float
    max_fps: float
    width: int
    last_sent: float = float("-inf")
    seq: int = 0


def encode_live_frame(image: np.ndarray, width: int, heads: list[Box], blur: bool) -> tuple[bytes, int, int]:
    img = image
    h, w = img.shape[:2]
    if w > width:
        nh = max(1, int(round(h * width / w)))
        img = cv2.resize(img, (width, nh), interpolation=cv2.INTER_AREA)
    else:
        img = img.copy()
    if blur and heads:
        blur_boxes(img, heads)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), LIVE_JPEG_QUALITY])
    if not ok:
        raise ValueError("live JPEG encoding failed")
    return buf.tobytes(), img.shape[1], img.shape[0]


class LiveRelay:
    def __init__(self, store_id: UUID | str, publisher: Publisher | None = None, *, max_cameras: int = 8) -> None:
        self.store_id = str(store_id)
        self.publisher = publisher
        self.max_cameras = max_cameras
        self._sessions: dict[UUID, LiveSession] = {}
        self._lock = threading.Lock()
        self.published = 0

    def start(self, camera_id: UUID, *, max_fps: float, width: int, ttl: float, now: float) -> tuple[bool, str | None]:
        with self._lock:
            s = self._sessions.get(camera_id)
            if s is None:
                active = sum(1 for x in self._sessions.values() if x.expires_at > now)
                if active >= self.max_cameras:
                    return False, f"live view is limited to {self.max_cameras} cameras at a time"
                s = self._sessions[camera_id] = LiveSession(camera_id, now + ttl, max_fps, width)
            else:
                s.expires_at = now + ttl
                s.max_fps = max_fps
                s.width = width
        return True, None

    def stop(self, camera_id: UUID) -> bool:
        with self._lock:
            return self._sessions.pop(camera_id, None) is not None

    def expire(self, now: float) -> list[UUID]:
        with self._lock:
            gone = [cid for cid, s in self._sessions.items() if s.expires_at <= now]
            for cid in gone:
                del self._sessions[cid]
        for cid in gone:
            log.info("live view expired", extra={"camera_id": str(cid)})
        return gone

    def active(self, now: float | None = None) -> list[UUID]:
        with self._lock:
            return [cid for cid, s in self._sessions.items() if now is None or s.expires_at > now]

    def is_live(self, camera_id: UUID) -> bool:
        with self._lock:
            return camera_id in self._sessions

    def due(self, camera_id: UUID, now: float, global_max_fps: float) -> LiveSession | None:
        with self._lock:
            s = self._sessions.get(camera_id)
            if s is None or s.expires_at <= now:
                return None
            fps = max(0.5, min(s.max_fps, global_max_fps))
            if now - s.last_sent < 1.0 / fps - 1e-6:
                return None
            return s

    def publish(
        self,
        camera_id: UUID,
        now: float,
        image: np.ndarray,
        meta: LiveFrameMeta,
        heads: list[Box],
        *,
        blur: bool,
        global_max_fps: float = 15.0,
    ) -> bool:
        s = self.due(camera_id, now, global_max_fps)
        if s is None or self.publisher is None:
            return False
        try:
            jpeg, w, h = encode_live_frame(image, s.width, heads, blur)
        except (ValueError, cv2.error) as exc:
            _throttled_logger.warning("live frame encoding failed: %s", exc, key=f"encode:{camera_id}", extra={"camera_id": str(camera_id)})
            return False
        s.seq += 1
        s.last_sent = now
        meta = meta.model_copy(update={"width": w, "height": h, "seq": s.seq})
        try:
            self.publisher(live_subject(self.store_id, camera_id), jpeg, {LIVE_META_HEADER: meta.model_dump_json()})
        except Exception as exc:  # the publisher lives on another thread / event loop
            log.debug("live publish failed: %s", exc)
            return False
        self.published += 1
        return True
