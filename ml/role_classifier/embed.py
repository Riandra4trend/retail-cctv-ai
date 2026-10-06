"""Compute L2-normalized SigLIP 2 image embeddings for the role crops.

Output ``.npz``: ``embeddings`` (N, D) float32, ``labels`` (N,) int (1 = employee, 0 = customer),
``groups`` (N,) str, ``paths`` (N,) str, ``model_id``.
"""

from __future__ import annotations

import argparse
import csv
import logging
from pathlib import Path

import numpy as np

log = logging.getLogger("embed")
DEFAULT_MODEL = "google/siglip2-base-patch16-224"


def load_model(model_id: str, device: str):  # type: ignore[no-untyped-def]
    import torch  # type: ignore[import-not-found]
    from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]

    model = AutoModel.from_pretrained(model_id).to(device).eval()
    processor = AutoProcessor.from_pretrained(model_id)
    return torch, model, processor


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--crops", required=True, type=Path, help="folder with index.csv from extract_crops.py")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--device", default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from PIL import Image

    rows = list(csv.DictReader((args.crops / "index.csv").open(encoding="utf-8")))
    if not rows:
        raise SystemExit("index.csv is empty")
    try:
        torch, model, processor = load_model(args.model, args.device or "cpu")
    except ImportError as exc:
        raise SystemExit("torch + transformers are required: pip install -r ml/requirements.txt") from exc
    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)

    embs: list[np.ndarray] = []
    for start in range(0, len(rows), args.batch):
        chunk = rows[start : start + args.batch]
        images = [Image.open(args.crops / r["path"]).convert("RGB") for r in chunk]
        inputs = processor(images=images, return_tensors="pt").to(device)
        with torch.no_grad():
            feats = model.get_image_features(**inputs)
        feats = torch.nn.functional.normalize(feats, dim=-1)
        embs.append(feats.cpu().numpy().astype(np.float32))
        log.info("embedded %d/%d", min(start + args.batch, len(rows)), len(rows))
    np.savez_compressed(
        args.out,
        embeddings=np.concatenate(embs),
        labels=np.array([1 if r["role"] == "employee" else 0 for r in rows], dtype=np.int64),
        groups=np.array([r["group"] for r in rows]),
        paths=np.array([r["path"] for r in rows]),
        model_id=np.array(args.model),
    )
    log.info("saved %s", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
