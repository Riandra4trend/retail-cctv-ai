"""Extract person crops labelled employee/customer from a CVAT COCO export.

CVAT person annotations carry an attribute ``role`` (``employee`` / ``customer``); exports made
from tracks also carry ``track_id``. Crops are padded to a square and resized so the embedding
model sees the whole body. Writes ``<out>/<role>/<file>.jpg`` and ``<out>/index.csv`` with the
group key (clip + track) used for leakage-free cross-validation.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import canonical_name  # noqa: E402
from detector.prepare_dataset import clip_group  # noqa: E402

log = logging.getLogger("extract_crops")
ROLE_ALIASES = {
    "employee": "employee",
    "staff": "employee",
    "karyawan": "employee",
    "barista": "employee",
    "cashier": "employee",
    "customer": "customer",
    "pelanggan": "customer",
    "guest": "customer",
}


def role_of(ann: dict[str, Any]) -> str | None:
    attrs = ann.get("attributes") or {}
    raw = attrs.get("role") or attrs.get("Role")
    if raw is None:
        return None
    return ROLE_ALIASES.get(str(raw).strip().lower())


def square_crop(img: Any, bbox: list[float], pad: float, size: int) -> Any:
    import cv2
    import numpy as np

    h, w = img.shape[:2]
    x, y, bw, bh = bbox
    cx, cy = x + bw / 2, y + bh / 2
    side = max(bw, bh) * (1 + pad)
    x1, y1 = int(round(cx - side / 2)), int(round(cy - side / 2))
    x2, y2 = int(round(cx + side / 2)), int(round(cy + side / 2))
    canvas = np.zeros((y2 - y1, x2 - x1, 3), dtype=img.dtype)
    sx1, sy1, sx2, sy2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if sx2 <= sx1 or sy2 <= sy1:
        return None
    canvas[sy1 - y1 : sy2 - y1, sx1 - x1 : sx2 - x1] = img[sy1:sy2, sx1:sx2]
    return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--coco", required=True, type=Path)
    ap.add_argument("--images", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--size", type=int, default=224)
    ap.add_argument("--pad", type=float, default=0.1)
    ap.add_argument("--min-height", type=float, default=48, help="skip person boxes shorter than this (px)")
    ap.add_argument("--every", type=int, default=5, help="keep every Nth crop per track (decorrelate frames)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    import cv2

    coco = json.loads(args.coco.read_text(encoding="utf-8"))
    cats = {c["id"]: c["name"] for c in coco["categories"]}
    images = {i["id"]: i for i in coco["images"]}
    per_track_seen: dict[str, int] = {}
    rows = []
    cache: dict[int, Any] = {}
    for ann in coco["annotations"]:
        if canonical_name(cats.get(ann["category_id"], "")) != "person":
            continue
        role = role_of(ann)
        if role is None or ann["bbox"][3] < args.min_height:
            continue
        img_meta = images.get(ann["image_id"])
        if img_meta is None:
            continue
        group = clip_group(img_meta["file_name"], None)
        track = (ann.get("attributes") or {}).get("track_id")
        key = f"{group}#{track}" if track is not None else f"{group}#a{ann['id']}"
        n = per_track_seen.get(key, 0)
        per_track_seen[key] = n + 1
        if n % args.every:
            continue
        if ann["image_id"] not in cache:
            cache.clear()  # annotations are usually sorted by image; keep memory bounded
            cache[ann["image_id"]] = cv2.imread(str(args.images / img_meta["file_name"]))
        img = cache[ann["image_id"]]
        if img is None:
            continue
        crop = square_crop(img, ann["bbox"], args.pad, args.size)
        if crop is None:
            continue
        target = args.out / role
        target.mkdir(parents=True, exist_ok=True)
        name = f"{key.replace('/', '__').replace('#', '_')}_{ann['id']}.jpg"
        cv2.imwrite(str(target / name), crop)
        rows.append({"path": f"{role}/{name}", "role": role, "group": key})
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "index.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["path", "role", "group"])
        w.writeheader()
        w.writerows(rows)
    counts = {r: sum(1 for x in rows if x["role"] == r) for r in ("employee", "customer")}
    log.info("wrote %d crops %s from %d tracks", len(rows), counts, len(per_track_seen))
    if min(counts.values(), default=0) < 50:
        log.warning("fewer than 50 crops for a class; the head will be unreliable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
