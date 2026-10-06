"""Turn labelled clips into per-frame activity observations (JSONL) + label segments (CSV).

For every clip ``<name>.mp4`` with a CVAT export ``<name>.xml`` ("CVAT for video 1.1"):

1. sample frames at ``--fps`` (default 5, the edge analysis rate),
2. run the edge's own pose estimator (``edge_agent.perception.pose.OnnxTopDownPose``) on the
   labelled person boxes,
3. compute the same inputs the edge computes: image speed (box heights/s), object distances
   (phone/drink/food, from labelled object boxes, measured from the wrists in box heights),
   the phone score (``edge_agent.perception.phone.score_phone``) and zone-type flags (optional
   ``--zones`` JSON: ``{"<clip name>": [{"type": "work", "points": [[x, y], ...]}, ...]}``),
4. write one JSON line per (clip, track, frame) and the activity segments per track.

The JSONL is consumed by ``dataset.py``, which builds windows with ``build_window`` – the code
the edge runs at inference time.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import sys
import uuid
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cvat_tracks import activity_segments, parse_cvat_video  # noqa: E402

log = logging.getLogger("extract_pose")


def _point_in_poly(x: float, y: float, poly: list[list[float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def object_distances(
    box: tuple[float, float, float, float],
    kps: np.ndarray | None,
    objects: list[tuple[str, tuple[float, float, float, float]]],
    aspect: float,
    kp_conf: float = 0.3,
) -> dict[str, float]:
    """Min distance (box heights) from the wrists (or upper-body centre) to each object group."""
    h = max(box[3] - box[1], 1e-6)
    anchors: list[tuple[float, float]] = []
    if kps is not None:
        for idx in (9, 10):  # wrists
            x, y, c = kps[idx]
            if c >= kp_conf:
                anchors.append((float(x), float(y)))
    if not anchors:
        anchors = [((box[0] + box[2]) / 2.0, box[1] + 0.45 * h)]
    out: dict[str, float] = {}
    for group, ob in objects:
        cx, cy = (ob[0] + ob[2]) / 2.0, (ob[1] + ob[3]) / 2.0
        d = min(math.hypot((cx - ax) * aspect, cy - ay) for ax, ay in anchors) / h
        out[group] = min(out.get(group, math.inf), d)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", required=True, type=Path, help="folder with <name>.mp4 + <name>.xml")
    ap.add_argument("--pose-model", required=True, type=Path, help="RTMPose ONNX (see ml/pose/export_rtmpose.md)")
    ap.add_argument("--out", type=Path, default=Path("data/pose.jsonl"))
    ap.add_argument("--labels-out", type=Path, default=Path("data/activity_segments.csv"))
    ap.add_argument("--fps", type=float, default=5.0)
    ap.add_argument("--zones", type=Path, default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    import cv2

    try:
        from edge_agent.perception.phone import score_phone
        from edge_agent.perception.pose import OnnxTopDownPose
        from edge_agent.perception.types import Detection, Frame
    except ImportError as exc:
        raise SystemExit("install the edge package first: pip install -e contracts -e edge") from exc

    zones: dict[str, list[dict[str, Any]]] = json.loads(args.zones.read_text(encoding="utf-8")) if args.zones else {}
    pose = OnnxTopDownPose(args.pose_model)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    n_obs = 0
    with args.out.open("w", encoding="utf-8") as out, args.labels_out.open("w", newline="", encoding="utf-8") as lab:
        writer = csv.writer(lab)
        writer.writerow(["clip", "track_id", "start", "end", "state"])
        for video in sorted(args.clips.glob("*.mp4")):
            xml = video.with_suffix(".xml")
            if not xml.exists():
                log.warning("skipping %s: no %s", video.name, xml.name)
                continue
            ann = parse_cvat_video(xml)
            cap = cv2.VideoCapture(str(video))
            vfps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            step = max(1, int(round(vfps / args.fps)))
            aspect = ann.width / ann.height
            clip = video.stem
            for track in ann.persons.values():
                for start, end, state in activity_segments(track, vfps):
                    writer.writerow([clip, track.track_id, f"{start:.3f}", f"{end:.3f}", state])
            boxes_by_frame: dict[int, list[tuple[str, Any]]] = {}
            for track in ann.persons.values():
                for b in track.boxes:
                    if b.frame % step == 0:
                        boxes_by_frame.setdefault(b.frame, []).append((track.track_id, b))
            last_center: dict[str, tuple[float, float, float]] = {}
            frame_idx = 0
            cam = uuid.uuid5(uuid.NAMESPACE_URL, clip)
            while True:
                ok, image = cap.read()
                if not ok:
                    break
                if frame_idx in boxes_by_frame:
                    items = boxes_by_frame[frame_idx]
                    t = frame_idx / vfps
                    frame = Frame(camera_id=cam, seq=frame_idx, ts=t, image=image)
                    kps_list = pose.estimate([(frame, [b.box for _, b in items])])[0]
                    phones = [Detection("phone", 0.9, ob) for g, ob in ann.objects.get(frame_idx, []) if g == "phone"]
                    for (tid, b), kps in zip(items, kps_list):
                        h = max(b.box[3] - b.box[1], 1e-6)
                        cx, cy = (b.box[0] + b.box[2]) / 2.0, b.box[3]
                        speed_hps = 0.0
                        if tid in last_center:
                            px, py, pt = last_center[tid]
                            if t > pt:
                                speed_hps = math.hypot((cx - px) * aspect, cy - py) / h / (t - pt)
                        last_center[tid] = (cx, cy, t)
                        zone_types = sorted(
                            {z["type"] for z in zones.get(clip, []) if _point_in_poly(cx, cy, z["points"])}
                        )
                        phone = score_phone(b.box, kps, phones, aspect=aspect)
                        rec = {
                            "clip": clip,
                            "track_id": tid,
                            "t": round(t, 4),
                            "box": [round(v, 5) for v in b.box],
                            "keypoints": None if kps is None else np.round(kps, 5).tolist(),
                            "speed_mps": None,
                            "speed_hps": round(speed_hps, 4),
                            "object_dist": {k: round(v, 4) for k, v in object_distances(b.box, kps, ann.objects.get(frame_idx, []), aspect).items()},
                            "zone_types": zone_types,
                            "phone_score": round(phone.score, 4),
                            "frame_aspect": aspect,
                        }
                        out.write(json.dumps(rec) + "\n")
                        n_obs += 1
                frame_idx += 1
            cap.release()
            log.info("%s: %d person tracks", clip, len(ann.persons))
    log.info("wrote %d observations to %s and segments to %s", n_obs, args.out, args.labels_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
