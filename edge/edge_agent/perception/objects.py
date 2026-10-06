"""Object-to-person association and outside-food detection (CV-FR-71, CV-FR-72).

:func:`associate_objects` assigns every cup / glass / plate / food / tray / packaging / phone
detection to the person whose hands are nearest (wrist keypoints, or the hand region of the box
without pose) when it is within reach, and reports per person the distance (in person-box
heights) to the nearest phone / drink / food. These distances feed the activity features
(eating, drinking, carrying) and the working heuristic.

Outside food (P2, ``EdgeSettings.outside_food_enabled``): a customer's cup or packaging is
embedded (colour histogram, same embedder as the catalogue) and compared with the store's
:class:`PackagingCatalog` (``packaging_catalog_url`` -> ``.npz`` with an ``embeddings`` array).
When the best catalogue similarity stays below :data:`CATALOG_MATCH` for
:data:`OUTSIDE_FOOD_MIN_OBSERVATIONS` observations the track is flagged. Without a catalogue the
flag is never raised (the metric value is unknown).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .reid import ColorHistogramEmbedder, l2n
from .types import DRINK_CLASSES, FOOD_CLASSES, KEYPOINT_CONF, KP, Box, Detection

log = logging.getLogger(__name__)

REACH_MAX = 1.0  # box heights
CATALOG_MATCH = 0.7
OUTSIDE_FOOD_MIN_OBSERVATIONS = 3

GROUP_OF: dict[str, str] = {
    "phone": "phone",
    **{c: "drink" for c in DRINK_CLASSES},
    **{c: "food" for c in FOOD_CLASSES},
    "packaging": "packaging",
}


@dataclass(slots=True)
class PersonObjects:
    dist: dict[str, float] = field(default_factory=dict)  # group -> box heights
    items: list[Detection] = field(default_factory=list)  # objects assigned to this person


def hand_points(box: Box, keypoints: np.ndarray | None) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    if keypoints is not None:
        for w in KP.WRISTS:
            x, y, c = keypoints[w]
            if c >= KEYPOINT_CONF and math.isfinite(x) and math.isfinite(y):
                pts.append((float(x), float(y)))
    if not pts:
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        pts = [(x1 + 0.2 * w, y1 + 0.55 * h), (x2 - 0.2 * w, y1 + 0.55 * h)]
    return pts


def associate_objects(
    persons: Mapping[str, tuple[Box, np.ndarray | None]],
    objects: Sequence[Detection],
    aspect: float = 16.0 / 9.0,
) -> dict[str, PersonObjects]:
    out = {tid: PersonObjects() for tid in persons}
    if not persons or not objects:
        return out
    hands = {tid: (hand_points(b, k), max(b[3] - b[1], 1e-6)) for tid, (b, k) in persons.items()}
    for obj in objects:
        group = GROUP_OF.get(obj.cls)
        if group is None:
            continue
        cx, cy = obj.center
        best_tid: str | None = None
        best_d = REACH_MAX
        for tid, (pts, h) in hands.items():
            d = min(math.hypot((cx - px) * aspect, cy - py) for px, py in pts) / h
            if d <= best_d:
                best_d = d
                best_tid = tid
        if best_tid is None:
            continue
        po = out[best_tid]
        po.items.append(obj)
        if best_d < po.dist.get(group, math.inf):
            po.dist[group] = best_d
        if group == "packaging" and best_d < po.dist.get("food", math.inf):
            po.dist.setdefault("food", best_d)
    return out


class PackagingCatalog:
    """Embeddings of the store's own cups and packaging (L2-normalized rows).

    ``ml/role_classifier/build_packaging_catalog.py`` writes SigLIP 2 embeddings (``embeddings``,
    ``names``, ``model_id``); :func:`build_catalog` writes colour-histogram catalogues
    (``embedder = "color_hist"``) for stores without a SigLIP encoder.
    """

    def __init__(self, embeddings: np.ndarray, embedder: str = "color_hist", model_id: str | None = None) -> None:
        emb = np.asarray(embeddings, dtype=np.float32)
        if emb.ndim != 2 or emb.shape[0] == 0:
            raise ValueError("packaging catalog needs a non-empty (N, D) embeddings array")
        norms = np.linalg.norm(emb, axis=1, keepdims=True)
        self.embeddings = emb / np.where(norms > 0, norms, 1.0)
        self.embedder = embedder
        self.model_id = model_id

    @property
    def dim(self) -> int:
        return int(self.embeddings.shape[1])

    @classmethod
    def load(cls, path: Path) -> PackagingCatalog:
        with np.load(path, allow_pickle=False) as data:
            emb = data["embeddings"]
            model_id = str(data["model_id"]) if "model_id" in data.files else None
            if "embedder" in data.files:
                embedder = str(data["embedder"])
            else:
                embedder = "siglip" if model_id else "color_hist"
        return cls(emb, embedder, model_id)

    def max_similarity(self, emb: np.ndarray) -> float:
        e = l2n(np.asarray(emb, dtype=np.float32).reshape(-1))
        if e.shape[0] != self.embeddings.shape[1]:
            raise ValueError("embedding dimension does not match the packaging catalog")
        return float(np.max(self.embeddings @ e))


def build_catalog(images: Sequence[np.ndarray], path: Path) -> PackagingCatalog:
    """Create a colour-histogram catalogue ``.npz`` from crops of the store's own packaging."""
    embedder = ColorHistogramEmbedder(parts=1)
    rows = []
    for img in images:
        e = embedder.embed(img, (0.0, 0.0, 1.0, 1.0))
        if e is not None:
            rows.append(e)
    cat = PackagingCatalog(np.stack(rows))
    np.savez(path, embeddings=cat.embeddings, embedder=np.array("color_hist"))
    return cat


class OutsideFoodTracker:
    """Per-track evidence counter for outside food or drink (P2)."""

    __slots__ = ("count", "flag", "observations")

    def __init__(self) -> None:
        self.count = 0
        self.flag = False
        self.observations = 0

    def update(self, similarities: Sequence[float]) -> bool:
        """Feed the catalogue similarities of this observation's cups / packaging."""
        if not similarities:
            return self.flag
        self.observations += 1
        if min(similarities) < CATALOG_MATCH:
            self.count += 1
        else:
            self.count = max(0, self.count - 1)
        self.flag = self.count >= OUTSIDE_FOOD_MIN_OBSERVATIONS
        return self.flag


EmbedFn = Callable[[np.ndarray, Sequence[Box]], list[np.ndarray | None]]


class OutsideFoodDetector:
    """Embeds packaging crops and compares them with the catalogue.

    A SigLIP catalogue needs the SigLIP encoder of the role classifier (``embed_fn``) with the
    same embedding dimension; a colour-histogram catalogue works everywhere. Without a usable
    pair the detector is unavailable and ``outside_food`` stays unknown.
    """

    def __init__(self, catalog: PackagingCatalog | None, embed_fn: EmbedFn | None = None) -> None:
        self.catalog = catalog
        self.embed_fn = embed_fn
        self._hist = ColorHistogramEmbedder(parts=1)
        if catalog is not None and catalog.embedder != "color_hist" and embed_fn is None:
            log.warning("packaging catalog uses %s embeddings but no matching encoder is loaded (EDGE_ROLE=onnx); outside-food detection is off", catalog.embedder)

    @property
    def available(self) -> bool:
        if self.catalog is None:
            return False
        return self.catalog.embedder == "color_hist" or self.embed_fn is not None

    def similarities(self, image: np.ndarray, items: Sequence[Detection]) -> list[float]:
        if not self.available or self.catalog is None:
            return []
        boxes = [d.box for d in items if d.cls in ("cup", "glass", "packaging")]
        if not boxes:
            return []
        if self.catalog.embedder == "color_hist":
            embs = [self._hist.embed(image, b) for b in boxes]
        else:
            assert self.embed_fn is not None
            embs = self.embed_fn(image, boxes)
        out: list[float] = []
        for e in embs:
            if e is None:
                continue
            try:
                out.append(self.catalog.max_similarity(e))
            except ValueError as exc:
                log.warning("packaging catalog unusable: %s", exc)
                self.catalog = None
                return []
        return out
