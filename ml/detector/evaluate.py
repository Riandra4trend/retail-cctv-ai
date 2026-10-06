"""Evaluate a detector on a split and check the PRD accuracy targets.

Supports the PyTorch checkpoint (``--weights`` + ``--size``) or the exported ONNX model
(``--onnx``, the same post-processing as the edge: sigmoid over logits, top-k, cxcywh -> xyxy).

Reports per-class AP@0.5, AP@[.5:.95], precision/recall at the deployment thresholds, the
lowest phone threshold reaching 85 % precision, and the PRD acceptance verdict:
person recall >= 95 % (optionally only inside covered zones) and phone precision >= 85 % /
recall >= 75 %. ``--enforce`` exits with status 2 when a target is missed (CI gate).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import CANONICAL_CLASSES  # noqa: E402
from common.detection_metrics import (  # noqa: E402
    ImagePrediction,
    ImageTruth,
    best_threshold_for_precision,
    coco_map,
    per_class_ap,
    prd_acceptance,
    precision_recall_at,
)
from common.tracking import run as tracking_run  # noqa: E402

log = logging.getLogger("evaluate")
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _point_in_poly(x: float, y: float, poly: list[list[float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


class OnnxPredictor:
    def __init__(self, path: Path, topk: int = 300) -> None:
        import onnxruntime as ort  # type: ignore[import-not-found]

        providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in ort.get_available_providers()]
        self.sess = ort.InferenceSession(str(path), providers=providers)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.size = (int(shape[2]) if isinstance(shape[2], int) else 560, int(shape[3]) if isinstance(shape[3], int) else 560)
        self.topk = topk
        names_file = path.with_suffix(".classes.json")
        self.names = json.loads(names_file.read_text(encoding="utf-8")) if names_file.exists() else CANONICAL_CLASSES

    def __call__(self, image_bgr: np.ndarray) -> ImagePrediction:
        import cv2

        h, w = image_bgr.shape[:2]
        rgb = cv2.cvtColor(cv2.resize(image_bgr, (self.size[1], self.size[0])), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        x = ((rgb - IMAGENET_MEAN) / IMAGENET_STD).transpose(2, 0, 1)[None]
        outputs = self.sess.run(None, {self.input_name: x})
        boxes, logits = (outputs[0], outputs[1]) if outputs[0].shape[-1] == 4 else (outputs[1], outputs[0])
        boxes, logits = boxes[0], logits[0]
        probs = 1.0 / (1.0 + np.exp(-logits))
        flat = probs.reshape(-1)
        k = min(self.topk, flat.size)
        idx = np.argpartition(-flat, k - 1)[:k]
        q, c = np.unravel_index(idx, probs.shape)
        cx, cy, bw, bh = boxes[q, 0], boxes[q, 1], boxes[q, 2], boxes[q, 3]
        xyxy = np.stack([(cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h], axis=1)
        labels = [self.names[int(ci)] if int(ci) < len(self.names) else "unknown" for ci in c]
        return ImagePrediction(xyxy, flat[idx], labels)


class TorchPredictor:
    def __init__(self, weights: Path, size: str) -> None:
        import rfdetr  # type: ignore[import-not-found]

        from train_rfdetr import SIZES  # type: ignore[import-not-found]

        self.model = getattr(rfdetr, SIZES[size])(pretrain_weights=str(weights))

    def __call__(self, image_bgr: np.ndarray) -> ImagePrediction:
        import cv2
        from PIL import Image

        det = self.model.predict(Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)), threshold=0.01)
        labels = [CANONICAL_CLASSES[int(c)] if int(c) < len(CANONICAL_CLASSES) else "unknown" for c in det.class_id]
        return ImagePrediction(np.asarray(det.xyxy), np.asarray(det.confidence), labels)


def load_truths(ann_path: Path, covered: dict[str, list[list[list[float]]]] | None) -> tuple[list[dict[str, Any]], list[ImageTruth]]:
    data = json.loads(ann_path.read_text(encoding="utf-8"))
    names = {c["id"]: c["name"] for c in data["categories"]}
    by_img: dict[int, list[dict[str, Any]]] = {}
    for a in data["annotations"]:
        by_img.setdefault(a["image_id"], []).append(a)
    images, truths = [], []
    for img in data["images"]:
        anns = by_img.get(img["id"], [])
        boxes = np.array([[a["bbox"][0], a["bbox"][1], a["bbox"][0] + a["bbox"][2], a["bbox"][1] + a["bbox"][3]] for a in anns]).reshape(-1, 4)
        labels = [names[a["category_id"]] for a in anns]
        counted = None
        if covered:
            polys = next((v for k, v in covered.items() if img["file_name"].startswith(k)), None)
            if polys is not None:
                W, H = float(img["width"]), float(img["height"])
                counted = np.array(
                    [
                        lbl != "person" or any(_point_in_poly(((b[0] + b[2]) / 2) / W, b[3] / H, p) for p in polys)
                        for b, lbl in zip(boxes, labels)
                    ],
                    dtype=bool,
                )
        images.append(img)
        truths.append(ImageTruth(boxes, labels, counted))
    return images, truths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, type=Path)
    ap.add_argument("--split", default="test", choices=["train", "valid", "test"])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--weights", type=Path)
    src.add_argument("--onnx", type=Path)
    ap.add_argument("--size", default="small")
    ap.add_argument("--person-conf", type=float, default=0.35)
    ap.add_argument("--phone-conf", type=float, default=0.30)
    ap.add_argument("--covered-zones", type=Path, help="JSON {file_name prefix: [normalized polygons]}")
    ap.add_argument("--out", type=Path, default=Path("runs/eval"))
    ap.add_argument("--enforce", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    import cv2

    covered = json.loads(args.covered_zones.read_text(encoding="utf-8")) if args.covered_zones else None
    split_dir = args.dataset / args.split
    images, truths = load_truths(split_dir / "_annotations.coco.json", covered)
    if not images:
        raise SystemExit(f"no images in {split_dir}")
    predictor = OnnxPredictor(args.onnx) if args.onnx else TorchPredictor(args.weights, args.size)
    preds: list[ImagePrediction] = []
    for img in images:
        frame = cv2.imread(str(split_dir / img["file_name"]))
        if frame is None:
            raise SystemExit(f"cannot read {img['file_name']}")
        preds.append(predictor(frame))

    ap50 = per_class_ap(preds, truths, 0.5)
    ap_coco = coco_map(preds, truths)
    pr = {}
    for label, conf in (("person", args.person_conf), ("phone", args.phone_conf)):
        p, r, tp, fp, fn = precision_recall_at(preds, truths, label, conf)
        pr[label] = {"conf": conf, "precision": p, "recall": r, "tp": tp, "fp": fp, "fn": fn}
    thr, thr_p, thr_r = best_threshold_for_precision(preds, truths, "phone", 0.85)
    verdict = prd_acceptance(preds, truths, person_conf=args.person_conf, phone_conf=args.phone_conf)
    report = {
        "split": args.split,
        "images": len(images),
        "ap50": ap50,
        "ap50_95": ap_coco,
        "at_thresholds": pr,
        "phone_threshold_for_85_precision": {"threshold": thr, "precision": thr_p, "recall": thr_r},
        "prd_acceptance": {"passed": verdict.passed, "failures": verdict.failures},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / f"eval_{args.split}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    with tracking_run("detector-eval", params={"split": args.split, "model": str(args.onnx or args.weights)}) as tr:
        tr.log_metrics({f"ap50_{k}": v for k, v in ap50.items() if v is not None})
        if ap_coco.get("__mean__") is not None:
            tr.log_metrics({"map50_95": ap_coco["__mean__"]})
        tr.log_artifact(out_file)
    log.info("PRD acceptance: %s %s", "PASS" if verdict.passed else "FAIL", verdict.failures)
    print(json.dumps(report["at_thresholds"], indent=2))
    return 2 if (args.enforce and not verdict.passed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
