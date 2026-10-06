"""Parse "CVAT for video 1.1" XML exports into person tracks (with per-frame activity labels)
and per-frame object boxes.

Expected labelling convention (see ml/README.md): tracks labelled ``person`` carry the attributes
``role`` (employee/customer) and ``activity`` (an ActivityState value, e.g. ``using_phone``) on
every box; objects (``phone``, ``cup``, ``glass``, ``food``, ``plate`` ...) are separate tracks or shapes.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# Object labels grouped the way activity_features expects (phone / drink / food).
OBJECT_GROUP_OF: dict[str, str] = {
    "phone": "phone",
    "cell phone": "phone",
    "cup": "drink",
    "glass": "drink",
    "mug": "drink",
    "bottle": "drink",
    "food": "food",
    "plate": "food",
    "tray": "food",
}


@dataclass
class TrackBox:
    frame: int
    box: tuple[float, float, float, float]  # normalized xyxy
    activity: str | None = None
    role: str | None = None
    occluded: bool = False


@dataclass
class PersonTrack:
    track_id: str
    boxes: list[TrackBox] = field(default_factory=list)


@dataclass
class ClipAnnotations:
    width: int
    height: int
    persons: dict[str, PersonTrack]
    objects: dict[int, list[tuple[str, tuple[float, float, float, float]]]]  # frame -> (group, box)


def _norm_box(el: ET.Element, w: float, h: float) -> tuple[float, float, float, float]:
    x1, y1 = float(el.get("xtl", 0)) / w, float(el.get("ytl", 0)) / h
    x2, y2 = float(el.get("xbr", 0)) / w, float(el.get("ybr", 0)) / h
    clamp = lambda v: min(1.0, max(0.0, v))  # noqa: E731
    return (clamp(x1), clamp(y1), clamp(x2), clamp(y2))


def _attrs(el: ET.Element) -> dict[str, str]:
    return {a.get("name", ""): (a.text or "").strip() for a in el.findall("attribute")}


def parse_cvat_video(path: Path | str) -> ClipAnnotations:
    root = ET.parse(path).getroot()
    size = root.find(".//original_size")
    if size is None:
        raise ValueError(f"{path}: no <original_size> in meta; export with 'CVAT for video 1.1'")
    w = float(size.findtext("width", "0"))
    h = float(size.findtext("height", "0"))
    if w <= 0 or h <= 0:
        raise ValueError(f"{path}: invalid original size")
    persons: dict[str, PersonTrack] = {}
    objects: dict[int, list[tuple[str, tuple[float, float, float, float]]]] = defaultdict(list)
    for track in root.findall("track"):
        label = (track.get("label") or "").strip().lower()
        tid = track.get("id", "")
        for box in track.findall("box"):
            if box.get("outside") == "1":
                continue
            frame = int(box.get("frame", "0"))
            nb = _norm_box(box, w, h)
            if label == "person":
                attrs = _attrs(box)
                persons.setdefault(tid, PersonTrack(tid)).boxes.append(
                    TrackBox(
                        frame,
                        nb,
                        activity=(attrs.get("activity") or None),
                        role=(attrs.get("role") or None),
                        occluded=box.get("occluded") == "1",
                    )
                )
            elif label in OBJECT_GROUP_OF:
                objects[frame].append((OBJECT_GROUP_OF[label], nb))
    # Objects can also be annotated as per-frame shapes (images mode exports).
    for image in root.findall("image"):
        frame = int(image.get("id", "0"))
        for box in image.findall("box"):
            label = (box.get("label") or "").strip().lower()
            if label in OBJECT_GROUP_OF:
                objects[frame].append((OBJECT_GROUP_OF[label], _norm_box(box, w, h)))
    for t in persons.values():
        t.boxes.sort(key=lambda b: b.frame)
    return ClipAnnotations(int(w), int(h), persons, dict(objects))


def activity_segments(track: PersonTrack, fps: float) -> list[tuple[float, float, str]]:
    """Collapse per-frame activity attributes into ``(start_s, end_s, state)`` segments."""
    segs: list[tuple[float, float, str]] = []
    cur: str | None = None
    start = prev = 0
    for b in track.boxes:
        if b.activity != cur or (cur is not None and b.frame != prev + 1):
            if cur:
                segs.append((start / fps, (prev + 1) / fps, cur))
            cur, start = b.activity, b.frame
        prev = b.frame
    if cur:
        segs.append((start / fps, (prev + 1) / fps, cur))
    return segs
