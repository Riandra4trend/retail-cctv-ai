"""Fine-tune RF-DETR (Apache-2.0) on the store dataset produced by ``prepare_dataset.py``.

Example::

    python ml/detector/train_rfdetr.py --dataset data/det --size medium --epochs 60 --batch 8 --out runs/rfdetr

Small is the default for 12–16 cameras per box at 5 fps; Medium if the week-2 benchmark leaves headroom.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.classes import CANONICAL_CLASSES  # noqa: E402
from common.tracking import run as tracking_run  # noqa: E402

log = logging.getLogger("train_rfdetr")

SIZES = {
    "nano": "RFDETRNano",
    "small": "RFDETRSmall",
    "medium": "RFDETRMedium",
    "base": "RFDETRBase",
    "large": "RFDETRLarge",
}


def _parse_extra(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--extra expects key=value, got {item!r}")
        k, v = item.split("=", 1)
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def check_dataset(root: Path) -> dict[str, int]:
    counts = {}
    for split in ("train", "valid", "test"):
        ann = root / split / "_annotations.coco.json"
        if not ann.exists():
            if split == "test":
                continue
            raise SystemExit(f"missing {ann}; run prepare_dataset.py first")
        data = json.loads(ann.read_text(encoding="utf-8"))
        names = [c["name"] for c in sorted(data["categories"], key=lambda c: c["id"])]
        if names != CANONICAL_CLASSES:
            raise SystemExit(f"{ann}: categories {names} do not match the canonical classes")
        counts[split] = len(data["images"])
    if counts.get("train", 0) == 0 or counts.get("valid", 0) == 0:
        raise SystemExit("train and valid splits must not be empty")
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, type=Path)
    ap.add_argument("--size", choices=sorted(SIZES), default="small")
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--grad-accum", type=int, default=2)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--resolution", type=int, default=None, help="input size (multiple of 56/32 depending on size)")
    ap.add_argument("--pretrain", default=None, help="optional checkpoint to start from (e.g. previous store model)")
    ap.add_argument("--out", type=Path, default=Path("runs/rfdetr"))
    ap.add_argument("--extra", nargs="*", default=[], help="additional rfdetr train kwargs as key=value")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    counts = check_dataset(args.dataset)
    log.info("dataset images: %s", counts)

    try:
        import rfdetr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("rfdetr is not installed: pip install -r ml/requirements.txt") from exc
    cls = getattr(rfdetr, SIZES[args.size], None)
    if cls is None:
        raise SystemExit(f"this rfdetr version has no {SIZES[args.size]}; upgrade rfdetr or pick another --size")

    model = cls(pretrain_weights=args.pretrain) if args.pretrain else cls()
    train_kwargs: dict[str, Any] = {
        "dataset_dir": str(args.dataset),
        "epochs": args.epochs,
        "batch_size": args.batch,
        "grad_accum_steps": args.grad_accum,
        "lr": args.lr,
        "output_dir": str(args.out),
        "early_stopping": True,
    }
    if args.resolution:
        train_kwargs["resolution"] = args.resolution
    train_kwargs.update(_parse_extra(args.extra))
    args.out.mkdir(parents=True, exist_ok=True)
    params = {**train_kwargs, "size": args.size, "classes": ",".join(CANONICAL_CLASSES), **{f"n_{k}": v for k, v in counts.items()}}
    with tracking_run("detector-rfdetr", run_name=f"rfdetr-{args.size}", params=params) as tr:
        model.train(**train_kwargs)
        # rfdetr writes per-epoch logs; surface the last line of metrics if present.
        for candidate in ("results.json", "log.txt"):
            path = args.out / candidate
            if path.exists():
                tr.log_artifact(path)
        best = sorted(args.out.glob("checkpoint_best*.pth"))
        if best:
            log.info("best checkpoint: %s", best[0])
            (args.out / "best_checkpoint.txt").write_text(str(best[0]), encoding="utf-8")
    log.info("done; next: evaluate.py then export_onnx.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
