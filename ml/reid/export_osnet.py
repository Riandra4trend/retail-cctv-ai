"""Export a pretrained OSNet (torchreid, MIT) appearance model to ONNX for same-day re-ID (CV-FR-22, P1).

Install torchreid from source first::

    pip install git+https://github.com/KaiyangZhou/deep-person-reid.git

The edge feeds 256x128 RGB person crops normalized with ImageNet statistics and L2-normalizes
the 512-d output. Embeddings live only in edge memory for the current day (privacy policy).
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import numpy as np

log = logging.getLogger("export_osnet")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--variant", default="osnet_x0_25", choices=["osnet_x0_25", "osnet_x0_5", "osnet_x1_0", "osnet_ain_x1_0"])
    ap.add_argument("--weights", default=None, help="optional local .pth (e.g. MSMT17-trained); default ImageNet init")
    ap.add_argument("--out", type=Path, default=Path("models/osnet_x0_25.onnx"))
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch  # type: ignore[import-not-found]
        import torchreid  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("torch + torchreid are required (see module docstring)") from exc

    model = torchreid.models.build_model(name=args.variant, num_classes=1000, pretrained=args.weights is None)
    if args.weights:
        torchreid.utils.load_pretrained_weights(model, args.weights)
    model.eval()
    dummy = torch.randn(2, 3, 256, 128)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        model,
        (dummy,),
        str(args.out),
        input_names=["images"],
        output_names=["features"],
        dynamic_axes={"images": {0: "batch"}, "features": {0: "batch"}},
        opset_version=args.opset,
    )
    import onnxruntime as ort  # type: ignore[import-not-found]

    out = ort.InferenceSession(str(args.out), providers=["CPUExecutionProvider"]).run(None, {"images": dummy.numpy()})[0]
    with torch.no_grad():
        ref = model(dummy).numpy()
    diff = float(np.max(np.abs(out - ref)))
    if diff > 1e-3:
        raise SystemExit(f"parity check failed: {diff}")
    meta = {"variant": args.variant, "input": [3, 256, 128], "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225], "dim": int(ref.shape[1])}
    args.out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.info("exported %s %s", args.out, meta)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
