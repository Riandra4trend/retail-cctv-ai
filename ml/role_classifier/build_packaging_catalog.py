"""Build the store packaging catalog for outside-food detection (CV-FR-72, P2).

Input: a folder of photos of the store's own cups, lids, bags and boxes, one sub-folder per
item (e.g. ``catalog/cup_hot_12oz/*.jpg``). Output ``packaging_catalog.npz`` with ``embeddings``
(N, D) L2-normalized, ``names`` (N,), ``model_id``. The edge flags a customer's cup/packaging as
outside food when its best cosine similarity to every catalog entry stays below the threshold.
Use several photos per item (angles, lighting, with/without sleeve).
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import numpy as np

log = logging.getLogger("packaging_catalog")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("models/packaging_catalog.npz"))
    ap.add_argument("--model", default="google/siglip2-base-patch16-224")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch  # type: ignore[import-not-found]
        from PIL import Image
        from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("torch + transformers + pillow are required") from exc

    files = [(p.parent.name, p) for p in sorted(args.catalog.glob("*/*")) if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}]
    if not files:
        raise SystemExit("no images found (expected <catalog>/<item>/<image>)")
    model = AutoModel.from_pretrained(args.model).eval()
    processor = AutoProcessor.from_pretrained(args.model)
    embs = []
    for i in range(0, len(files), 32):
        chunk = files[i : i + 32]
        inputs = processor(images=[Image.open(p).convert("RGB") for _, p in chunk], return_tensors="pt")
        with torch.no_grad():
            feats = torch.nn.functional.normalize(model.get_image_features(**inputs), dim=-1)
        embs.append(feats.numpy().astype(np.float32))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.out, embeddings=np.concatenate(embs), names=np.array([n for n, _ in files]), model_id=np.array(args.model))
    log.info("catalog with %d images of %d items -> %s", len(files), len({n for n, _ in files}), args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
