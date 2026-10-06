"""Build activity training windows from pose observations and labelled segments.

Windows are produced with ``edge_agent.perception.activity_features.build_window`` – the exact
function the edge calls at inference time – so training and serving features cannot drift.

* One window per ``--stride`` seconds inside every labelled segment; the label is the segment's
  state. A window is kept only when at least ``--min-coverage`` of it lies inside the segment
  (transitions are ambiguous and would add label noise).
* Labels outside the model's ``STATES`` (e.g. ``outside_zone`` which is a zone rule, or
  ``unknown``) are skipped and reported.
* Split by clip (``common.splits``), deterministic and leakage-free.

Output ``.npz``: ``x`` (N, T, F) float32, ``y`` (N,), ``split`` (N,), ``clip`` (N,), ``states``,
``feature_names``, ``feature_version``.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.splits import ensure_nonempty_splits, group_split  # noqa: E402

log = logging.getLogger("activity_dataset")


def load_observations(path: Path) -> dict[tuple[str, str], list[dict[str, Any]]]:
    tracks: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rec = json.loads(line)
                tracks[(rec["clip"], str(rec["track_id"]))].append(rec)
    for recs in tracks.values():
        recs.sort(key=lambda r: r["t"])
    return tracks


def to_observation(rec: dict[str, Any]) -> Any:
    from cctv_contracts.enums import ZoneType
    from edge_agent.perception.activity_features import FrameObservation

    kps = rec.get("keypoints")
    return FrameObservation(
        t=float(rec["t"]),
        box=tuple(rec["box"]),
        keypoints=None if kps is None else np.asarray(kps, dtype=np.float32),
        speed_mps=rec.get("speed_mps"),
        speed_hps=float(rec.get("speed_hps", 0.0)),
        object_dist={k: float(v) for k, v in (rec.get("object_dist") or {}).items()},
        zone_types=frozenset(ZoneType(z) for z in rec.get("zone_types", []) if z in ZoneType._value2member_map_),
        phone_score=float(rec.get("phone_score", 0.0)),
        frame_aspect=float(rec.get("frame_aspect", 16 / 9)),
    )


def build_dataset(
    tracks: dict[tuple[str, str], list[dict[str, Any]]],
    segments: list[tuple[str, str, float, float, str]],
    *,
    stride: float = 1.0,
    min_coverage: float = 0.67,
    val: float = 0.15,
    test: float = 0.15,
    seed: int = 13,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    from edge_agent.perception import activity_features as af

    state_index = {s.value: i for i, s in enumerate(af.STATES)}
    xs: list[np.ndarray] = []
    ys: list[int] = []
    clips: list[str] = []
    skipped: Counter[str] = Counter()
    no_obs = 0
    obs_cache: dict[tuple[str, str], list[Any]] = {}
    for clip, tid, start, end, state in segments:
        if state not in state_index:
            skipped[state] += 1
            continue
        key = (clip, tid)
        if key not in tracks:
            no_obs += 1
            continue
        if key not in obs_cache:
            obs_cache[key] = [to_observation(r) for r in tracks[key]]
        obs = obs_cache[key]
        times = np.array([o.t for o in obs])
        t_end = start + af.WINDOW_SECONDS * min_coverage
        while t_end <= end + 1e-9:
            covered = min(end, t_end) - max(start, t_end - af.WINDOW_SECONDS)
            if covered / af.WINDOW_SECONDS >= min_coverage:
                upto = int(np.searchsorted(times, t_end + 1e-9, side="right"))
                if upto > 0:
                    xs.append(af.build_window(obs[:upto], t_end))
                    ys.append(state_index[state])
                    clips.append(clip)
            t_end += stride
    if not xs:
        raise ValueError("no training windows could be built (check clip/track ids and labels)")
    splits = ensure_nonempty_splits(clips, group_split(clips, val=val, test=test, seed=seed))
    data = {
        "x": np.stack(xs).astype(np.float32),
        "y": np.asarray(ys, dtype=np.int64),
        "split": np.asarray(splits),
        "clip": np.asarray(clips),
        "states": np.asarray([s.value for s in af.STATES]),
        "feature_names": np.asarray(af.FEATURE_NAMES),
        "feature_version": np.asarray(af.FEATURE_VERSION),
    }
    stats = {
        "windows": len(ys),
        "per_state": {af.STATES[k].value: v for k, v in sorted(Counter(ys).items())},
        "per_split": dict(Counter(splits)),
        "skipped_labels": dict(skipped),
        "segments_without_observations": no_obs,
    }
    return data, stats


def read_segments(path: Path) -> list[tuple[str, str, float, float, str]]:
    with path.open(encoding="utf-8") as fh:
        return [
            (r["clip"], str(r["track_id"]), float(r["start"]), float(r["end"]), r["state"].strip().lower())
            for r in csv.DictReader(fh)
        ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pose", required=True, type=Path, help="JSONL from extract_pose.py")
    ap.add_argument("--labels", required=True, type=Path, help="segments CSV (clip,track_id,start,end,state)")
    ap.add_argument("--out", type=Path, default=Path("data/activity.npz"))
    ap.add_argument("--stride", type=float, default=1.0)
    ap.add_argument("--min-coverage", type=float, default=0.67)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    data, stats = build_dataset(load_observations(args.pose), read_segments(args.labels), stride=args.stride, min_coverage=args.min_coverage)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out, **data)
    log.info("dataset: %s", json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
