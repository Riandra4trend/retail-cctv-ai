"""Train the temporal activity classifier on windows built by ``dataset.py``.

* Group-aware split by clip (stored in the dataset file).
* Class-weighted cross-entropy (rare states such as eating / using_phone matter most).
* Early stopping on macro-F1. Reports per-state precision and recall, with special attention to
  the PRD phone-use targets (precision ≥ 85 %, recall ≥ 75 %).
* Writes ``best.pt`` (state dict + metadata) and ``metrics.json``. The edge uses the model only
  for states listed in ``metrics.json["deployable_states"]``.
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

from common.tracking import run as tracking_run  # noqa: E402

log = logging.getLogger("train_activity")
# Per-state deployment gates; anything below falls back to the edge heuristics.
DEPLOY_PRECISION = 0.85
DEPLOY_RECALL = 0.70


def per_class_metrics(y_true: np.ndarray, y_pred: np.ndarray, states: list[str]) -> dict[str, dict[str, float | int]]:
    out: dict[str, dict[str, float | int]] = {}
    for i, s in enumerate(states):
        tp = int(((y_pred == i) & (y_true == i)).sum())
        fp = int(((y_pred == i) & (y_true != i)).sum())
        fn = int(((y_pred != i) & (y_true == i)).sum())
        support = int((y_true == i).sum())
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        out[s] = {"precision": p, "recall": r, "f1": f1, "support": support}
    return out


def macro_f1(metrics: dict[str, dict[str, float | int]]) -> float:
    vals = [float(m["f1"]) for m in metrics.values() if int(m["support"]) > 0]
    return float(np.mean(vals)) if vals else 0.0


def deployable_states(metrics: dict[str, dict[str, float | int]], min_support: int = 30) -> list[str]:
    return [
        s
        for s, m in metrics.items()
        if int(m["support"]) >= min_support and float(m["precision"]) >= DEPLOY_PRECISION and float(m["recall"]) >= DEPLOY_RECALL
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, type=Path, help="npz from dataset.py")
    ap.add_argument("--out", type=Path, default=Path("runs/activity"))
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--hidden", type=int, default=96)
    ap.add_argument("--patience", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import torch
        from torch.utils.data import DataLoader, TensorDataset
    except ImportError as exc:
        raise SystemExit("PyTorch is required: pip install -r ml/requirements.txt") from exc
    from model import build_model  # type: ignore[import-not-found]

    data = np.load(args.data, allow_pickle=False)
    x, y, split = data["x"].astype(np.float32), data["y"].astype(np.int64), data["split"]
    states = [str(s) for s in data["states"]]
    feature_names = [str(f) for f in data["feature_names"]]
    tr, va = split == "train", split == "valid"
    if tr.sum() == 0 or va.sum() == 0:
        raise SystemExit("dataset needs non-empty train and valid splits")
    torch.manual_seed(args.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = build_model(x.shape[2], len(states), hidden=args.hidden).to(device)
    flat = x[tr].reshape(-1, x.shape[2])
    model.set_normalization(flat.mean(axis=0), flat.std(axis=0))
    counts = np.bincount(y[tr], minlength=len(states)).astype(np.float64)
    weights = np.where(counts > 0, counts.sum() / np.maximum(counts, 1) / len(states), 0.0)
    loss_fn = torch.nn.CrossEntropyLoss(weight=torch.tensor(weights, dtype=torch.float32, device=device), label_smoothing=0.05)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=args.epochs * max(1, int(np.ceil(tr.sum() / args.batch))))
    train_dl = DataLoader(TensorDataset(torch.from_numpy(x[tr]), torch.from_numpy(y[tr])), batch_size=args.batch, shuffle=True, drop_last=False)
    xv, yv = torch.from_numpy(x[va]).to(device), y[va]

    args.out.mkdir(parents=True, exist_ok=True)
    best_f1, best_metrics, stale = -1.0, {}, 0
    params = {"epochs": args.epochs, "batch": args.batch, "lr": args.lr, "hidden": args.hidden, "n_train": int(tr.sum()), "n_valid": int(va.sum()), "states": ",".join(states)}
    with tracking_run("activity-classifier", params=params) as track:
        for epoch in range(args.epochs):
            model.train()
            total = 0.0
            for xb, yb in train_dl:
                xb, yb = xb.to(device), yb.to(device)
                # Light augmentation: per-window feature jitter (keypoint noise).
                xb = xb + 0.01 * torch.randn_like(xb)
                opt.zero_grad()
                loss = loss_fn(model(xb), yb)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
                opt.step()
                sched.step()
                total += float(loss) * len(xb)
            model.eval()
            with torch.no_grad():
                pred = model(xv).argmax(dim=1).cpu().numpy()
            metrics = per_class_metrics(yv, pred, states)
            f1 = macro_f1(metrics)
            track.log_metrics({"train_loss": total / tr.sum(), "val_macro_f1": f1}, step=epoch)
            log.info("epoch %d loss %.4f val macro-F1 %.3f", epoch, total / tr.sum(), f1)
            if f1 > best_f1:
                best_f1, best_metrics, stale = f1, metrics, 0
                torch.save(
                    {"state_dict": model.state_dict(), "states": states, "feature_names": feature_names, "num_features": x.shape[2], "window": x.shape[1], "hidden": args.hidden},
                    args.out / "best.pt",
                )
            else:
                stale += 1
                if stale >= args.patience:
                    log.info("early stopping at epoch %d", epoch)
                    break
        summary: dict[str, Any] = {"val_macro_f1": best_f1, "per_state": best_metrics, "deployable_states": deployable_states(best_metrics)}
        phone = best_metrics.get("using_phone")
        if phone and int(phone["support"]):
            summary["phone_meets_prd"] = float(phone["precision"]) >= 0.85 and float(phone["recall"]) >= 0.75
        (args.out / "metrics.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        track.log_artifact(args.out / "metrics.json")
    log.info("best macro-F1 %.3f; deployable states: %s", best_f1, summary["deployable_states"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
