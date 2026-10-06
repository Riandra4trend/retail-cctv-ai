"""Convert a CVAT "COCO 1.0" export into the RF-DETR dataset layout with a leakage-free split.

Output::

    <out>/train/_annotations.coco.json  + images
    <out>/valid/_annotations.coco.json  + images
    <out>/test/_annotations.coco.json   + images
    <out>/stats.json

* Labels are mapped to the canonical classes (``ml/common/classes.py``); unknown labels are
  dropped and reported.
* Images are grouped by clip (parent folder, or ``--group-regex``) so frames from one clip
  never end up in two splits.
* Boxes are clamped to the image and boxes smaller than ``--min-size`` pixels are dropped.
* ``--blur-heads`` blurs the top part of every person box in the copied images (data
  minimization for stored training data; note this creates a small train/inference mismatch).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import CANONICAL_CLASSES, canonical_name  # noqa: E402
from common.splits import ensure_nonempty_splits, group_split  # noqa: E402

log = logging.getLogger("prepare_dataset")


def clip_group(file_name: str, pattern: re.Pattern[str] | None) -> str:
    """Group key for an image: regex group 1, else parent folder, else the name minus the frame suffix."""
    if pattern is not None:
        m = pattern.search(file_name)
        if m:
            return m.group(1)
    p = Path(file_name)
    if len(p.parts) > 1:
        return str(Path(*p.parts[:-1]))
    stem = p.stem
    m = re.match(r"(.+?)[_\-](?:frame[_\-]?)?\d+$", stem)
    return m.group(1) if m else stem


def flat_name(file_name: str) -> str:
    return "__".join(Path(file_name).parts)


def convert(
    coco: dict[str, Any],
    *,
    min_size: float = 4.0,
    group_regex: str | None = None,
    val: float = 0.15,
    test: float = 0.10,
    seed: int = 13,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Pure conversion step (no file IO) – returns per-split COCO dicts and statistics."""
    pattern = re.compile(group_regex) if group_regex else None
    cat_names = {c["id"]: c["name"] for c in coco.get("categories", [])}
    class_id = {name: i for i, name in enumerate(CANONICAL_CLASSES)}
    images = {img["id"]: img for img in coco.get("images", [])}
    dropped_labels: Counter[str] = Counter()
    dropped_small = 0
    anns_by_image: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for ann in coco.get("annotations", []):
        img = images.get(ann.get("image_id"))
        if img is None:
            continue
        label = cat_names.get(ann.get("category_id"), "")
        canon = canonical_name(label)
        if canon is None:
            dropped_labels[label] += 1
            continue
        x, y, w, h = (float(v) for v in ann.get("bbox", (0, 0, 0, 0)))
        W, H = float(img.get("width", 0)), float(img.get("height", 0))
        x1, y1 = max(0.0, x), max(0.0, y)
        x2 = min(W, x + w) if W > 0 else x + w
        y2 = min(H, y + h) if H > 0 else y + h
        if x2 - x1 < min_size or y2 - y1 < min_size:
            dropped_small += 1
            continue
        anns_by_image[img["id"]].append(
            {
                "bbox": [x1, y1, x2 - x1, y2 - y1],
                "area": (x2 - x1) * (y2 - y1),
                "category_id": class_id[canon],
                "iscrowd": 0,
                "attributes": ann.get("attributes", {}),
            }
        )

    image_list = list(images.values())
    groups = [clip_group(img["file_name"], pattern) for img in image_list]
    splits = ensure_nonempty_splits(groups, group_split(groups, val=val, test=test, seed=seed))
    categories = [{"id": i, "name": n, "supercategory": "object"} for i, n in enumerate(CANONICAL_CLASSES)]
    out: dict[str, dict[str, Any]] = {
        s: {"images": [], "annotations": [], "categories": categories} for s in ("train", "valid", "test")
    }
    next_ann = defaultdict(int)
    per_class: dict[str, Counter[str]] = {s: Counter() for s in out}
    for new_id, (img, split) in enumerate(zip(image_list, splits, strict=True), start=1):
        out[split]["images"].append(
            {
                "id": new_id,
                "file_name": flat_name(img["file_name"]),
                "width": img.get("width"),
                "height": img.get("height"),
                "source_file": img["file_name"],
            }
        )
        for ann in anns_by_image.get(img["id"], []):
            next_ann[split] += 1
            out[split]["annotations"].append({**ann, "id": next_ann[split], "image_id": new_id})
            per_class[split][CANONICAL_CLASSES[ann["category_id"]]] += 1
    stats = {
        "images": {s: len(v["images"]) for s, v in out.items()},
        "annotations": {s: len(v["annotations"]) for s, v in out.items()},
        "groups": {s: len({g for g, sp in zip(groups, splits) if sp == s}) for s in out},
        "per_class": {s: dict(c) for s, c in per_class.items()},
        "dropped_labels": dict(dropped_labels),
        "dropped_small_boxes": dropped_small,
    }
    return out, stats


def _blur_heads(path: Path, anns: list[dict[str, Any]]) -> None:
    import cv2  # local import: only needed with --blur-heads

    img = cv2.imread(str(path))
    if img is None:
        return
    person = CANONICAL_CLASSES.index("person")
    for ann in anns:
        if ann["category_id"] != person:
            continue
        x, y, w, h = (int(round(v)) for v in ann["bbox"])
        hh = max(4, int(h * 0.22))
        x1, y1, x2, y2 = max(0, x), max(0, y), min(img.shape[1], x + w), min(img.shape[0], y + hh)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        roi = img[y1:y2, x1:x2]
        k = max(3, (min(roi.shape[:2]) // 2) | 1)
        img[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (k, k), 0)
    cv2.imwrite(str(path), img)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coco", required=True, type=Path, help="CVAT COCO 1.0 annotations JSON")
    ap.add_argument("--images", required=True, type=Path, help="root folder of the exported images")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--val", type=float, default=0.15)
    ap.add_argument("--test", type=float, default=0.10)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--min-size", type=float, default=4.0, help="drop boxes smaller than this (pixels)")
    ap.add_argument("--group-regex", default=None, help="regex with one group extracting the clip id from file_name")
    ap.add_argument("--blur-heads", action="store_true")
    ap.add_argument("--copy", action="store_true", help="copy images instead of hard-linking")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    coco = json.loads(args.coco.read_text(encoding="utf-8"))
    splits, stats = convert(
        coco, min_size=args.min_size, group_regex=args.group_regex, val=args.val, test=args.test, seed=args.seed
    )
    missing = 0
    for split, data in splits.items():
        target = args.out / split
        target.mkdir(parents=True, exist_ok=True)
        anns_by_img: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for ann in data["annotations"]:
            anns_by_img[ann["image_id"]].append(ann)
        for img in data["images"]:
            src = args.images / img["source_file"]
            dst = target / img["file_name"]
            if not src.exists():
                missing += 1
                continue
            if not dst.exists():
                if args.copy or args.blur_heads:
                    shutil.copy2(src, dst)
                else:
                    try:
                        dst.hardlink_to(src)
                    except OSError:
                        shutil.copy2(src, dst)
            if args.blur_heads:
                _blur_heads(dst, anns_by_img[img["id"]])
        (target / "_annotations.coco.json").write_text(json.dumps(data), encoding="utf-8")
    stats["missing_images"] = missing
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    log.info("split stats: %s", json.dumps(stats["images"]))
    if stats["dropped_labels"]:
        log.warning("dropped unknown labels: %s", stats["dropped_labels"])
    if missing:
        log.warning("%d images referenced in the annotations were not found", missing)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
