"""Per-camera in-memory ring buffer of recent *masked* frames for event clips (CV-FR-83).

Each entry is ``(ts, JPEG bytes, person boxes, head boxes)``. Frames are privacy-masked before
they are appended and are JPEG-encoded (quality 80, at most 1280 px wide) to bound memory; head
boxes are stored so clips and snapshots can be blurred later. Nothing is ever written to disk
from here – the event manager blurs before writing. The buffer keeps ``clip_pre_seconds`` plus a
margin; post-roll frames are collected by the event manager as they arrive.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..perception.types import Box

JPEG_QUALITY = 80
MAX_WIDTH = 1280
MARGIN_SECONDS = 5.0


@dataclass(slots=True)
class BufferedFrame:
    ts: float
    jpeg: bytes
    width: int
    height: int
    persons: list[tuple[str, Box]] = field(default_factory=list)  # (track id or "", box)
    heads: list[Box] = field(default_factory=list)

    def decode(self) -> np.ndarray:
        img = cv2.imdecode(np.frombuffer(self.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("corrupt buffered frame")
        return img


def encode_jpeg(image: np.ndarray, quality: int = JPEG_QUALITY, max_width: int = MAX_WIDTH) -> tuple[bytes, int, int]:
    h, w = image.shape[:2]
    if w > max_width:
        nh = int(round(h * max_width / w))
        image = cv2.resize(image, (max_width, nh), interpolation=cv2.INTER_AREA)
        h, w = nh, max_width
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return buf.tobytes(), w, h


class RingBuffer:
    def __init__(self, seconds: float, *, quality: int = JPEG_QUALITY, max_width: int = MAX_WIDTH) -> None:
        self.seconds = float(seconds) + MARGIN_SECONDS
        self.quality = quality
        self.max_width = max_width
        self._frames: deque[BufferedFrame] = deque()
        self._lock = threading.Lock()

    def resize(self, seconds: float) -> None:
        self.seconds = float(seconds) + MARGIN_SECONDS

    def append(self, ts: float, image: np.ndarray, persons: list[tuple[str, Box]], heads: list[Box]) -> BufferedFrame:
        jpeg, w, h = encode_jpeg(image, self.quality, self.max_width)
        frame = BufferedFrame(ts, jpeg, w, h, list(persons), list(heads))
        self.append_frame(frame)
        return frame

    def append_frame(self, frame: BufferedFrame) -> None:
        with self._lock:
            if self._frames and frame.ts < self._frames[-1].ts:
                self._frames.clear()  # clock went backwards: the old timeline is meaningless
            self._frames.append(frame)
            cutoff = frame.ts - self.seconds
            while self._frames and self._frames[0].ts < cutoff:
                self._frames.popleft()

    def __len__(self) -> int:
        return len(self._frames)

    def latest(self) -> BufferedFrame | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def between(self, t0: float, t1: float) -> list[BufferedFrame]:
        with self._lock:
            return [f for f in self._frames if t0 <= f.ts <= t1]

    def after(self, t: float) -> list[BufferedFrame]:
        with self._lock:
            return [f for f in self._frames if f.ts > t]

    def nearest(self, t: float) -> BufferedFrame | None:
        with self._lock:
            if not self._frames:
                return None
            return min(self._frames, key=lambda f: abs(f.ts - t))

    def clear(self) -> None:
        with self._lock:
            self._frames.clear()

    def memory_bytes(self) -> int:
        with self._lock:
            return sum(len(f.jpeg) for f in self._frames)
