"""Zero-shot pre-labeling with Grounding DINO (Apache-2.0) to speed up CVAT labeling for new stores.

Produces a COCO 1.0 JSON (canonical classes) that can be imported into a CVAT task as
pre-annotations; labelers then correct instead of drawing from scratch. Optional ``--sam`` adds
polygon masks with SAM (via transformers) for classes that benefit from them (packaging).
Note: check SAM 3 license terms before commercial use; SAM (v1) via transformers is Apache-2.0.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import CANONICAL_CLASSES  # noqa: E402

log = logging.getLogger("prelabel")

# Text prompts per canonical class (Grounding DINO works best with short noun phrases).
PROMPTS: dict[str, str] = {
    "person": "person",
    "phone": "mobile phone",
    "cup": "paper cup",
    "glass": "drinking glass",
    "plate": "plate",
    "food": "food",
    "tray": "serving tray",
    "bag": "bag",
    "laptop": "laptop",
    "packaging": "takeaway packaging",
    "tablet": "tablet computer",
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--images", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--model", default="IDEA-Research/grounding-dino-base")
    ap.add_argument("--box-threshold", type=float, default=0.35)
    ap.add_argument("--text-threshold", type=float, default=0.25)
    ap.add_argument("--classes", nargs="*", default=CANONICAL_CLASSES)
    ap.add_argument("--device", default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch  # type: ignore[import-not-found]
        from PIL import Image
        from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("torch + transformers + pillow are required") from exc

    unknown = [c for c in args.classes if c not in PROMPTS]
    if unknown:
        raise SystemExit(f"no prompt for classes {unknown}")
    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    processor = AutoProcessor.from_pretrained(args.model)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(args.model).to(device).eval()
    prompt_to_class = {PROMPTS[c]: c for c in args.classes}
    text = ". ".join(PROMPTS[c] for c in args.classes) + "."

    files = sorted(p for p in args.images.rglob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    coco = {
        "images": [],
        "annotations": [],
        "categories": [{"id": i + 1, "name": n} for i, n in enumerate(CANONICAL_CLASSES)],
    }
    cat_id = {n: i + 1 for i, n in enumerate(CANONICAL_CLASSES)}
    ann_id = 0
    for img_id, path in enumerate(files, start=1):
        image = Image.open(path).convert("RGB")
        inputs = processor(images=image, text=text, return_tensors="pt").to(device)
        with torch.no_grad():
            outputs = model(**inputs)
        results = processor.post_process_grounded_object_detection(
            outputs,
            inputs.input_ids,
            threshold=args.box_threshold,
            text_threshold=args.text_threshold,
            target_sizes=[image.size[::-1]],
        )[0]
        coco["images"].append({"id": img_id, "file_name": str(path.relative_to(args.images)).replace("\\", "/"), "width": image.width, "height": image.height})
        labels = results.get("text_labels", results.get("labels", []))
        for box, score, label in zip(results["boxes"].tolist(), results["scores"].tolist(), labels):
            cls = prompt_to_class.get(str(label).strip())
            if cls is None:
                # Grounding DINO may return partial phrases; match by containment.
                cls = next((c for p, c in prompt_to_class.items() if str(label) in p or p in str(label)), None)
            if cls is None:
                continue
            x1, y1, x2, y2 = box
            ann_id += 1
            coco["annotations"].append(
                {"id": ann_id, "image_id": img_id, "category_id": cat_id[cls], "bbox": [x1, y1, x2 - x1, y2 - y1], "area": (x2 - x1) * (y2 - y1), "iscrowd": 0, "score": score}
            )
        if img_id % 50 == 0:
            log.info("%d/%d images", img_id, len(files))
    args.out.write_text(json.dumps(coco), encoding="utf-8")
    log.info("wrote %d boxes for %d images to %s", ann_id, len(files), args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
