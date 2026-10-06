"""Export the SigLIP 2 vision tower (+ pooling) to ONNX producing L2-normalized embeddings.

Writes ``<out>`` (ONNX, dynamic batch) and ``<out>.json`` with the preprocessing the edge must
apply (input size, mean, std, RGB). Verifies parity against PyTorch (max |diff| < 2e-3).
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import numpy as np

log = logging.getLogger("export_siglip")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default="google/siglip2-base-patch16-224")
    ap.add_argument("--out", type=Path, default=Path("models/siglip2-vision.onnx"))
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch  # type: ignore[import-not-found]
        from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("torch + transformers are required") from exc

    model = AutoModel.from_pretrained(args.model).eval()
    processor = AutoProcessor.from_pretrained(args.model)
    ip = processor.image_processor
    size = ip.size.get("height", 224) if isinstance(ip.size, dict) else int(ip.size)

    class Vision(torch.nn.Module):
        def __init__(self, m: torch.nn.Module) -> None:
            super().__init__()
            self.m = m

        def forward(self, pixel_values: torch.Tensor) -> torch.Tensor:
            feats = self.m.get_image_features(pixel_values=pixel_values)
            return torch.nn.functional.normalize(feats, dim=-1)

    wrapper = Vision(model).eval()
    dummy = torch.randn(2, 3, size, size)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        wrapper,
        (dummy,),
        str(args.out),
        input_names=["pixel_values"],
        output_names=["embeddings"],
        dynamic_axes={"pixel_values": {0: "batch"}, "embeddings": {0: "batch"}},
        opset_version=args.opset,
    )
    import onnxruntime as ort  # type: ignore[import-not-found]

    sess = ort.InferenceSession(str(args.out), providers=["CPUExecutionProvider"])
    onnx_out = sess.run(None, {"pixel_values": dummy.numpy()})[0]
    with torch.no_grad():
        ref = wrapper(dummy).numpy()
    diff = float(np.max(np.abs(onnx_out - ref)))
    if diff > 2e-3:
        raise SystemExit(f"ONNX parity check failed: max |diff| = {diff}")
    meta = {
        "model_id": args.model,
        "input_size": size,
        "mean": list(map(float, ip.image_mean)),
        "std": list(map(float, ip.image_std)),
        "color": "RGB",
        "embedding_dim": int(ref.shape[1]),
        "normalized": True,
    }
    args.out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.info("exported %s (parity %.2e) %s", args.out, diff, meta)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
