"""Privacy masks (CV-FR-03): regions that are never analysed or stored.

Masks are normalized polygons from the camera config. :class:`PrivacyMasker` fills them with
black *before* anything else touches the frame – detection, health checks, the ring buffer,
snapshots, live view – so masked pixels can never reach a model, a clip or the network.
Detections whose reference point (foot point for people, centre for objects) falls inside a
mask are dropped as well (a person standing in front of a masked POS screen is not analysed).

Rasterized masks are cached per ``(width, height, mask hash)`` so resolution changes (camera
reconfigured, sub-stream switch) are handled without recomputation every frame.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

import cv2
import numpy as np

from ..perception.types import Detection

Polygon = Sequence[tuple[float, float]]


class PrivacyMasker:
    def __init__(self, masks: Sequence[Polygon] | None = None) -> None:
        self.masks: list[list[tuple[float, float]]] = [[(float(x), float(y)) for x, y in m] for m in (masks or []) if len(m) >= 3]
        self.key = hashlib.sha1(json.dumps(self.masks).encode()).hexdigest()[:12]
        self._px_cache: dict[tuple[int, int, str], list[np.ndarray]] = {}
        self._mask_cache: dict[tuple[int, int, str], np.ndarray] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.masks)

    def _polys_px(self, w: int, h: int) -> list[np.ndarray]:
        key = (w, h, self.key)
        polys = self._px_cache.get(key)
        if polys is None:
            polys = [np.round(np.asarray(m, dtype=np.float64) * [w, h]).astype(np.int32) for m in self.masks]
            if len(self._px_cache) > 8:
                self._px_cache.clear()
            self._px_cache[key] = polys
        return polys

    def mask(self, w: int, h: int) -> np.ndarray:
        """Boolean ``(h, w)`` raster of the masked area (cached)."""
        key = (w, h, self.key)
        m = self._mask_cache.get(key)
        if m is None:
            raster = np.zeros((h, w), dtype=np.uint8)
            if self.masks:
                cv2.fillPoly(raster, self._polys_px(w, h), 255)
            m = raster.astype(bool)
            if len(self._mask_cache) > 8:
                self._mask_cache.clear()
            self._mask_cache[key] = m
        return m

    def apply(self, image: np.ndarray) -> np.ndarray:
        """Fill masked pixels with black, in place; returns the same array."""
        if not self.masks:
            return image
        h, w = image.shape[:2]
        cv2.fillPoly(image, self._polys_px(w, h), (0, 0, 0) if image.ndim == 3 else 0)
        return image

    def is_masked(self, x: float, y: float, w: int = 1280, h: int = 720) -> bool:
        """Is the normalized point inside a mask (evaluated on the raster at ``w x h``)?"""
        if not self.masks:
            return False
        px = int(min(w - 1, max(0, x * w)))
        py = int(min(h - 1, max(0, y * h)))
        return bool(self.mask(w, h)[py, px])

    def filter_detections(self, dets: Sequence[Detection], w: int = 1280, h: int = 720) -> list[Detection]:
        if not self.masks:
            return list(dets)
        out: list[Detection] = []
        for d in dets:
            ref = d.foot if d.cls == "person" else d.center
            if not self.is_masked(ref[0], ref[1], w, h):
                out.append(d)
        return out
