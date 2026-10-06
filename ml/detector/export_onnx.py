"""Export a fine-tuned RF-DETR checkpoint to ONNX for the edge (ONNX Runtime + TensorRT).

Writes ``<out>/<name>.onnx`` and ``<out>/<name>.classes.json`` (canonical class order read by the
edge's ``OnnxDetrBackend``), optionally simplifies the graph, and verifies the exported model
with ONNX Runtime (input/output shapes and a finite forward pass).
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import CANONICAL_CLASSES  # noqa: E402

log = logging.getLogger("export_onnx")


def verify(path: Path) -> dict[str, object]:
    import onnxruntime as ort  # type: ignore[import-not-found]

    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0]
    h = inp.shape[2] if isinstance(inp.shape[2], int) else 560
    w = inp.shape[3] if isinstance(inp.shape[3], int) else 560
    x = np.random.default_rng(0).standard_normal((1, 3, h, w)).astype(np.float32)
    outs = sess.run(None, {inp.name: x})
    info = {
        "input": {"name": inp.name, "shape": inp.shape},
        "outputs": [{"name": o.name, "shape": list(v.shape)} for o, v in zip(sess.get_outputs(), outs)],
    }
    for v in outs:
        if not np.all(np.isfinite(v)):
            raise SystemExit("exported model produced non-finite values")
    boxes = [v for v in outs if v.ndim == 3 and v.shape[-1] == 4]
    logits = [v for v in outs if v.ndim == 3 and v.shape[-1] != 4]
    if not boxes or not logits:
        raise SystemExit(f"unexpected outputs {info['outputs']}; expected boxes (B,Q,4) and logits (B,Q,C)")
    if logits[0].shape[-1] < len(CANONICAL_CLASSES):
        log.warning("model has %d logits but %d canonical classes", logits[0].shape[-1], len(CANONICAL_CLASSES))
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--weights", required=True, type=Path)
    ap.add_argument("--size", default="small")
    ap.add_argument("--out", type=Path, default=Path("models"))
    ap.add_argument("--name", default=None, help="default rfdetr-<size>-store")
    ap.add_argument("--opset", type=int, default=17)
    ap.add_argument("--no-simplify", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    name = args.name or f"rfdetr-{args.size}-store"
    args.out.mkdir(parents=True, exist_ok=True)

    try:
        import rfdetr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("rfdetr is not installed: pip install -r ml/requirements.txt") from exc
    from train_rfdetr import SIZES  # type: ignore[import-not-found]

    model = getattr(rfdetr, SIZES[args.size])(pretrain_weights=str(args.weights))
    tmp = args.out / f".export-{name}"
    tmp.mkdir(exist_ok=True)
    model.export(output_dir=str(tmp), opset_version=args.opset, simplify=not args.no_simplify)
    produced = sorted(tmp.glob("*.onnx"))
    if not produced:
        raise SystemExit(f"rfdetr export produced no .onnx file in {tmp}")
    target = args.out / f"{name}.onnx"
    shutil.move(str(produced[0]), target)
    shutil.rmtree(tmp, ignore_errors=True)
    (args.out / f"{name}.classes.json").write_text(json.dumps(CANONICAL_CLASSES), encoding="utf-8")
    info = verify(target)
    log.info("exported %s: %s", target, json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
