"""Same-day cross-camera re-identification by appearance (CV-FR-22, P1, ``reid_enabled``).

Never by face: embeddings describe clothing only. Two embedders:

* :class:`OnnxOSNet` – an OSNet ONNX export (``256 x 128`` RGB, ImageNet normalization, 512-d).
* :class:`ColorHistogramEmbedder` – HSV histograms of the upper and lower body (fallback; also
  used to embed packaging crops for the outside-food check).

:class:`ReIDGallery` keeps an **in-memory, same-day** gallery: a track is matched against people
last seen within ``reid_window_seconds`` (cosine similarity >= ``reid_similarity`` and a
uniqueness margin over the runner-up), otherwise it gets a new anonymous id
``P-<yyyymmdd>-<n>``. The gallery is purged at local midnight and at the store's daily reset;
nothing is ever written to disk.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import time, timedelta
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
from cctv_contracts.schedule import to_local

from ..clock import to_datetime
from .types import Box, box_to_pixels

log = logging.getLogger(__name__)

UNIQUENESS_MARGIN = 0.05
MIN_EMBEDDINGS = 3


def l2n(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


class Embedder(Protocol):
    name: str

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None: ...


class ColorHistogramEmbedder:
    """HSV histogram embedding (8x4x4 bins per part), L2-normalized."""

    name = "color_hist"

    def __init__(self, parts: int = 2, bins: tuple[int, int, int] = (8, 4, 4)) -> None:
        self.parts = parts
        self.bins = bins

    @property
    def dim(self) -> int:
        return self.parts * self.bins[0] * self.bins[1] * self.bins[2]

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None:
        h, w = image.shape[:2]
        x1, y1, x2, y2 = box_to_pixels(box, w, h)
        if x2 - x1 < 3 or y2 - y1 < 3:
            return None
        crop = image[y1:y2, x1:x2]
        # Ignore the head (top 15 %) and the outer 15 % columns (background) for persons.
        if self.parts > 1:
            ch, cw = crop.shape[:2]
            crop = crop[int(0.15 * ch) :, int(0.15 * cw) : max(int(0.15 * cw) + 1, int(0.85 * cw))]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        feats = []
        ch = hsv.shape[0]
        for k in range(self.parts):
            part = hsv[k * ch // self.parts : (k + 1) * ch // self.parts]
            if part.size == 0:
                return None
            hist = cv2.calcHist([part], [0, 1, 2], None, list(self.bins), [0, 180, 0, 256, 0, 256]).reshape(-1)
            feats.append(hist)
        return l2n(np.concatenate(feats).astype(np.float32))


class OnnxOSNet:
    name = "osnet"

    def __init__(self, model_path: Path) -> None:
        import onnxruntime as ort

        from .detector import IMAGENET_MEAN, IMAGENET_STD, select_providers

        if not model_path.exists():
            raise FileNotFoundError(f"re-ID model not found: {model_path}")
        self.session = ort.InferenceSession(str(model_path), providers=select_providers(ort.get_available_providers()))
        names = [i.name for i in self.session.get_inputs()]
        self.input_name = "images" if "images" in names else names[0]
        outs = [o.name for o in self.session.get_outputs()]
        self.output_name = "features" if "features" in outs else outs[0]
        self._mean = IMAGENET_MEAN
        self._std = IMAGENET_STD

    def embed(self, image: np.ndarray, box: Box) -> np.ndarray | None:
        h, w = image.shape[:2]
        x1, y1, x2, y2 = box_to_pixels(box, w, h)
        if x2 - x1 < 8 or y2 - y1 < 16:
            return None
        crop = cv2.resize(image[y1:y2, x1:x2], (128, 256), interpolation=cv2.INTER_LINEAR)
        x = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        x = ((x - self._mean) / self._std).transpose(2, 0, 1)[None]
        out = self.session.run([self.output_name], {self.input_name: np.ascontiguousarray(x)})[0]
        return l2n(np.asarray(out, dtype=np.float32).reshape(-1))


def create_embedder(settings: object) -> Embedder:
    path = settings.model_path(getattr(settings, "reid_model", None), "osnet_x0_25.onnx")  # type: ignore[attr-defined]
    if path.exists():
        try:
            return OnnxOSNet(path)
        except (ImportError, OSError, ValueError) as exc:
            log.warning("OSNet model unusable (%s); using colour histograms for re-ID", exc)
    return ColorHistogramEmbedder()


@dataclass
class _Entry:
    person_id: str
    emb: np.ndarray
    last_seen: float
    active: dict[str, str] = field(default_factory=dict)  # track_id -> camera_id


class ReIDGallery:
    """In-memory same-day appearance gallery."""

    def __init__(self, tz: str, *, day_reset: time = time(4, 0)) -> None:
        self.tz = tz
        self.day_reset = day_reset
        self._entries: dict[str, _Entry] = {}
        self._by_track: dict[str, str] = {}
        self._counter = 0
        self._day: str | None = None
        self._reset_key: str | None = None

    def __len__(self) -> int:
        return len(self._entries)

    def person_of(self, track_id: str) -> str | None:
        return self._by_track.get(track_id)

    def maybe_purge(self, t: float) -> bool:
        """Purge at local midnight and at the daily reset time. Returns True when purged."""
        loc = to_local(to_datetime(t), self.tz)
        day = loc.strftime("%Y%m%d")
        reset_key = (loc - timedelta(hours=self.day_reset.hour, minutes=self.day_reset.minute)).strftime("%Y%m%d")
        purged = False
        if self._day is not None and (day != self._day or reset_key != self._reset_key):
            self.purge()
            purged = True
        self._day = day
        self._reset_key = reset_key
        return purged

    def purge(self) -> None:
        self._entries.clear()
        self._by_track.clear()
        self._counter = 0

    def _new_id(self, t: float) -> str:
        self._counter += 1
        day = to_local(to_datetime(t), self.tz).strftime("%Y%m%d")
        return f"P-{day}-{self._counter}"

    def assign(
        self,
        track_id: str,
        camera_id: str,
        emb: np.ndarray,
        t: float,
        *,
        similarity: float,
        window_seconds: float,
    ) -> str:
        """Match a track to a known person or create a new id."""
        existing = self._by_track.get(track_id)
        if existing is not None and existing in self._entries:
            return existing
        emb = l2n(np.asarray(emb, dtype=np.float32))
        scored: list[tuple[float, _Entry]] = []
        for e in self._entries.values():
            if t - e.last_seen > window_seconds:
                continue
            if camera_id in e.active.values():
                continue  # the same person cannot be two simultaneous tracks on one camera
            scored.append((float(emb @ e.emb), e))
        scored.sort(key=lambda s: -s[0])
        if scored and scored[0][0] >= similarity and (len(scored) == 1 or scored[0][0] - scored[1][0] >= UNIQUENESS_MARGIN):
            entry = scored[0][1]
        else:
            entry = _Entry(self._new_id(t), emb, t)
            self._entries[entry.person_id] = entry
        entry.active[track_id] = camera_id
        entry.last_seen = t
        self._by_track[track_id] = entry.person_id
        return entry.person_id

    def update(self, track_id: str, emb: np.ndarray, t: float, alpha: float = 0.2) -> None:
        pid = self._by_track.get(track_id)
        entry = self._entries.get(pid) if pid else None
        if entry is None:
            return
        entry.emb = l2n((1 - alpha) * entry.emb + alpha * l2n(np.asarray(emb, dtype=np.float32)))
        entry.last_seen = t

    def track_ended(self, track_id: str, t: float) -> None:
        pid = self._by_track.pop(track_id, None)
        entry = self._entries.get(pid) if pid else None
        if entry is not None:
            entry.active.pop(track_id, None)
            entry.last_seen = max(entry.last_seen, t)


__all__ = ["MIN_EMBEDDINGS", "ColorHistogramEmbedder", "OnnxOSNet", "ReIDGallery", "create_embedder"]
