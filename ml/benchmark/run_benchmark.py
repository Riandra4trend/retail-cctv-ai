"""Week-2 edge sizing benchmark (PRD: 12–16 cameras at 5 fps per GPU box).

Runs ``python -m edge_agent benchmark --cameras N --fps F --seconds S --json`` for each camera count
with the detector configured through the usual EDGE_* environment variables, then writes a
markdown sizing table and the raw JSON. A configuration "passes" when the achieved analysis fps
per camera is at least 95 % of the target and the inference p95 leaves headroom in the frame
budget.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def run_one(cameras: int, fps: float, seconds: int, python: str) -> dict[str, Any]:
    cmd = [python, "-m", "edge_agent", "benchmark", "--cameras", str(cameras), "--fps", str(fps), "--seconds", str(seconds), "--json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {"cameras": cameras, "error": proc.stderr.strip()[-2000:]}
    # The benchmark prints one JSON object on its last stdout line.
    for line in reversed(proc.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            data = json.loads(line)
            data["cameras"] = cameras
            return data
    return {"cameras": cameras, "error": "no JSON result in benchmark output"}


def verdict(row: dict[str, Any], fps: float) -> str:
    if "error" in row:
        return "error"
    achieved = row.get("achieved_fps_per_camera") or 0.0
    p95 = row.get("inference_ms_p95") or 0.0
    budget_ms = 1000.0 / fps
    return "PASS" if achieved >= 0.95 * fps and p95 <= 0.8 * budget_ms else "FAIL"


def to_markdown(rows: list[dict[str, Any]], fps: float) -> str:
    lines = [
        f"# Edge sizing benchmark ({fps:g} fps per camera)",
        "",
        "| Cameras | Achieved fps/camera | Inference p50 (ms) | Inference p95 (ms) | Dropped frames | GPU util % | Verdict |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | :-: |",
    ]
    for r in rows:
        if "error" in r:
            lines.append(f"| {r['cameras']} | – | – | – | – | – | error: {r['error'][:80]} |")
            continue
        lines.append(
            "| {cameras} | {fps:.2f} | {p50:.1f} | {p95:.1f} | {drop} | {gpu} | {v} |".format(
                cameras=r["cameras"],
                fps=r.get("achieved_fps_per_camera", 0.0),
                p50=r.get("inference_ms_p50", 0.0),
                p95=r.get("inference_ms_p95", 0.0),
                drop=r.get("dropped_frames", 0),
                gpu=r.get("gpu_util_pct", "n/a"),
                v=verdict(r, fps),
            )
        )
    passing = [r["cameras"] for r in rows if verdict(r, fps) == "PASS"]
    lines += ["", f"Maximum passing camera count: **{max(passing) if passing else 'none'}** (target 12–16)."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cameras", type=int, nargs="+", default=[4, 8, 12, 16])
    ap.add_argument("--fps", type=float, default=5.0)
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--out", type=Path, default=Path("benchmark.md"))
    args = ap.parse_args(argv)
    rows = [run_one(n, args.fps, args.seconds, args.python) for n in args.cameras]
    args.out.write_text(to_markdown(rows, args.fps), encoding="utf-8")
    args.out.with_suffix(".json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(args.out.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
