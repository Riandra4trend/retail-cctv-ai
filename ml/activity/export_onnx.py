"""Export the trained activity classifier to ONNX for the edge (dynamic batch).

Input ``features``: (B, T, F) float32 built by ``edge_agent.perception.activity_features``;
output ``logits``: (B, num_states). A sidecar ``<out>.json`` records the state order, feature
names, window length and the deployable states from ``metrics.json`` so the edge can refuse a
model built for a different feature layout.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

log = logging.getLogger("export_activity")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--checkpoint", required=True, type=Path)
    ap.add_argument("--metrics", type=Path, default=None, help="metrics.json from train.py (default next to checkpoint)")
    ap.add_argument("--out", type=Path, default=Path("models/activity.onnx"))
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch
    except ImportError as exc:
        raise SystemExit("PyTorch is required") from exc
    from model import build_model  # type: ignore[import-not-found]

    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=False)
    model = build_model(ckpt["num_features"], len(ckpt["states"]), hidden=ckpt["hidden"])
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    dummy = torch.randn(3, ckpt["window"], ckpt["num_features"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        model,
        (dummy,),
        str(args.out),
        input_names=["features"],
        output_names=["logits"],
        dynamic_axes={"features": {0: "batch"}, "logits": {0: "batch"}},
        opset_version=args.opset,
    )
    import onnxruntime as ort  # type: ignore[import-not-found]

    out = ort.InferenceSession(str(args.out), providers=["CPUExecutionProvider"]).run(None, {"features": dummy.numpy()})[0]
    with torch.no_grad():
        ref = model(dummy).numpy()
    diff = float(np.max(np.abs(out - ref)))
    if diff > 1e-3:
        raise SystemExit(f"parity check failed: {diff}")
    metrics_path = args.metrics or args.checkpoint.with_name("metrics.json")
    deployable = json.loads(metrics_path.read_text(encoding="utf-8")).get("deployable_states", []) if metrics_path.exists() else []
    meta = {
        "states": ckpt["states"],
        "feature_names": ckpt["feature_names"],
        "num_features": ckpt["num_features"],
        "window": ckpt["window"],
        "deployable_states": deployable,
    }
    args.out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.info("exported %s (parity %.1e); deployable states %s", args.out, diff, deployable)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
