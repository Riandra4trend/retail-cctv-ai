"""Train the employee/customer logistic head over SigLIP 2 embeddings (per brand uniform).

* Group k-fold cross-validation by clip+track, so frames of the same person never sit in
  both train and validation.
* Balanced class weights, because customers usually outnumber employees.
* Reports accuracy, ROC-AUC, per-class precision/recall, and calibration error (ECE). It
  suggests the per-crop probability that is reliable enough to lock a label.
* Saves ``role_head.npz`` with ``W`` (D,) and ``b`` (scalar). The edge computes
  ``logit = normalize(embedding) · W + b`` and fuses it with the zone prior in log-odds space.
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

log = logging.getLogger("train_head")


def expected_calibration_error(probs: np.ndarray, labels: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0.0, 1.0, bins + 1)
    ece = 0.0
    n = len(probs)
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (probs >= lo) & (probs < hi) if hi < 1 else (probs >= lo) & (probs <= hi)
        if mask.any():
            ece += mask.sum() / n * abs(probs[mask].mean() - labels[mask].mean())
    return float(ece)


def cross_validate(
    x: np.ndarray, y: np.ndarray, groups: np.ndarray, c: float, folds: int = 5, seed: int = 0
) -> dict[str, Any]:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import precision_recall_fscore_support, roc_auc_score
    from sklearn.model_selection import GroupKFold

    n_groups = len(np.unique(groups))
    k = max(2, min(folds, n_groups))
    oof = np.zeros(len(y), dtype=float)
    for train_idx, val_idx in GroupKFold(n_splits=k).split(x, y, groups):
        if len(np.unique(y[train_idx])) < 2:
            raise SystemExit("a CV fold has a single class; collect more varied tracks")
        clf = LogisticRegression(C=c, class_weight="balanced", max_iter=2000, random_state=seed)
        clf.fit(x[train_idx], y[train_idx])
        oof[val_idx] = clf.predict_proba(x[val_idx])[:, 1]
    pred = (oof >= 0.5).astype(int)
    p, r, f, _ = precision_recall_fscore_support(y, pred, labels=[1, 0], zero_division=0)
    auc = roc_auc_score(y, oof) if len(np.unique(y)) == 2 else float("nan")
    # Probability above which employee predictions are >= 97 % precise (label lock suggestion).
    lock = None
    for thr in np.linspace(0.5, 0.99, 50):
        sel = oof >= thr
        if sel.sum() >= 20 and y[sel].mean() >= 0.97:
            lock = float(thr)
            break
    return {
        "folds": k,
        "accuracy": float((pred == y).mean()),
        "roc_auc": float(auc),
        "employee_precision": float(p[0]),
        "employee_recall": float(r[0]),
        "employee_f1": float(f[0]),
        "customer_precision": float(p[1]),
        "customer_recall": float(r[1]),
        "ece": expected_calibration_error(oof, y),
        "suggested_lock_probability": lock,
    }


def fit_head(x: np.ndarray, y: np.ndarray, c: float, seed: int = 0) -> tuple[np.ndarray, float]:
    from sklearn.linear_model import LogisticRegression

    clf = LogisticRegression(C=c, class_weight="balanced", max_iter=2000, random_state=seed)
    clf.fit(x, y)
    return clf.coef_[0].astype(np.float32), float(clf.intercept_[0])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--embeddings", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("models/role_head.npz"))
    ap.add_argument("--c", type=float, nargs="*", default=[0.1, 0.3, 1.0, 3.0], help="regularization grid")
    ap.add_argument("--folds", type=int, default=5)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    data = np.load(args.embeddings, allow_pickle=False)
    x = data["embeddings"].astype(np.float32)
    x = x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)
    y = data["labels"].astype(int)
    groups = data["groups"]
    if len(np.unique(y)) < 2:
        raise SystemExit("need both employee and customer crops")
    results = {c: cross_validate(x, y, groups, c, args.folds) for c in args.c}
    best_c = max(results, key=lambda c: (results[c]["roc_auc"], -results[c]["ece"]))
    best = results[best_c]
    log.info("best C=%s: %s", best_c, json.dumps(best))
    w, b = fit_head(x, y, best_c)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    model_id = str(data["model_id"]) if "model_id" in data.files else "google/siglip2-base-patch16-224"
    np.savez(
        args.out,
        W=w,
        b=np.float32(b),
        embedding_dim=np.int64(x.shape[1]),
        model_id=np.array(model_id),
        metrics=np.array(json.dumps({"C": best_c, **best})),
    )
    with tracking_run("role-head", params={"C": best_c, "n": len(y), "employees": int(y.sum()), "model_id": model_id}) as tr:
        tr.log_metrics({k: v for k, v in best.items() if isinstance(v, (int, float)) and v is not None})
        tr.log_artifact(args.out)
    log.info("saved %s (D=%d)", args.out, x.shape[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
