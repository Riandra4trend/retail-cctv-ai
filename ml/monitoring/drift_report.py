"""Model drift monitoring with Evidently (Apache-2.0).

Compares a *reference* window (e.g. the week after deployment) with a *current* window of edge
statistics and writes an HTML report (+ JSON summary, logged to MLflow). Inputs are CSV exports
with one row per observation, for example from ClickHouse::

    SELECT ts, store_id, camera_id, metric, avg, max FROM metric_rollups WHERE ...   -- people counts
    SELECT store_id, camera_id, role, state, duration ... FROM activity_segments ... -- activity mix

Any numeric/categorical columns present in both files are compared. A drift share above
``--alert-share`` exits with status 3 so a scheduler can open a retraining ticket.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.tracking import run as tracking_run  # noqa: E402

log = logging.getLogger("drift")
DEFAULT_IGNORE = {"ts", "time", "timestamp", "store_id", "camera_id", "zone_id", "track_id", "event_id"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reference", required=True, type=Path)
    ap.add_argument("--current", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("runs/drift"))
    ap.add_argument("--ignore", nargs="*", default=sorted(DEFAULT_IGNORE))
    ap.add_argument("--alert-share", type=float, default=0.3, help="share of drifted columns that triggers an alert")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        import pandas as pd
        from evidently.metric_preset import DataDriftPreset  # type: ignore[import-not-found]
        from evidently.report import Report  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit("pandas + evidently are required: pip install -r ml/requirements.txt") from exc

    ref = pd.read_csv(args.reference)
    cur = pd.read_csv(args.current)
    cols = [c for c in ref.columns if c in cur.columns and c not in set(args.ignore)]
    if not cols:
        raise SystemExit("no comparable columns between the two files")
    report = Report(metrics=[DataDriftPreset()])
    report.run(reference_data=ref[cols], current_data=cur[cols])
    args.out.mkdir(parents=True, exist_ok=True)
    html = args.out / "drift_report.html"
    report.save_html(str(html))
    summary = report.as_dict()
    drift = next((m["result"] for m in summary["metrics"] if "share_of_drifted_columns" in m.get("result", {})), {})
    share = float(drift.get("share_of_drifted_columns", 0.0))
    out_json = args.out / "drift_summary.json"
    out_json.write_text(json.dumps({"columns": cols, "share_of_drifted_columns": share, "dataset_drift": drift.get("dataset_drift")}, indent=2), encoding="utf-8")
    with tracking_run("edge-drift", params={"reference": args.reference.name, "current": args.current.name}) as tr:
        tr.log_metrics({"share_of_drifted_columns": share})
        tr.log_artifact(html)
        tr.log_artifact(out_json)
    log.info("drift share %.2f (alert at %.2f) -> %s", share, args.alert_share, html)
    return 3 if share >= args.alert_share else 0


if __name__ == "__main__":
    raise SystemExit(main())
