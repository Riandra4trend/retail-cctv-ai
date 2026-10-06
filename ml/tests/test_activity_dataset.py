"""Activity dataset tests. They need the edge package (shared feature code), so they run in the
edge virtualenv (``make test-ml``) and skip elsewhere."""

import numpy as np
import pytest

af = pytest.importorskip("edge_agent.perception.activity_features")

from activity.cvat_tracks import activity_segments, parse_cvat_video  # noqa: E402
from activity.dataset import build_dataset  # noqa: E402

CVAT_XML = """<?xml version="1.0" encoding="utf-8"?>
<annotations><version>1.1</version>
<meta><task><original_size><width>1000</width><height>500</height></original_size></task></meta>
<track id="3" label="person" source="manual">
  <box frame="0" outside="0" occluded="0" keyframe="1" xtl="100" ytl="50" xbr="200" ybr="450"><attribute name="activity">standing</attribute><attribute name="role">employee</attribute></box>
  <box frame="1" outside="0" occluded="0" keyframe="0" xtl="100" ytl="50" xbr="200" ybr="450"><attribute name="activity">standing</attribute><attribute name="role">employee</attribute></box>
  <box frame="2" outside="0" occluded="0" keyframe="1" xtl="100" ytl="50" xbr="200" ybr="450"><attribute name="activity">using_phone</attribute><attribute name="role">employee</attribute></box>
  <box frame="3" outside="1" occluded="0" keyframe="1" xtl="100" ytl="50" xbr="200" ybr="450"><attribute name="activity">using_phone</attribute></box>
</track>
<track id="4" label="cell phone" source="manual">
  <box frame="2" outside="0" occluded="0" keyframe="1" xtl="150" ytl="150" xbr="170" ybr="190"></box>
</track>
</annotations>"""


def test_parse_cvat_video_and_segments(tmp_path):
    p = tmp_path / "clip.xml"
    p.write_text(CVAT_XML, encoding="utf-8")
    ann = parse_cvat_video(p)
    assert (ann.width, ann.height) == (1000, 500)
    track = ann.persons["3"]
    assert [b.frame for b in track.boxes] == [0, 1, 2]  # "outside" boxes are dropped
    assert track.boxes[0].box == pytest.approx((0.1, 0.1, 0.2, 0.9))
    assert ann.objects[2][0][0] == "phone"
    assert activity_segments(track, fps=1.0) == [(0.0, 2.0, "standing"), (2.0, 3.0, "using_phone")]


def _obs(clip, tid, t, speed):
    return {"clip": clip, "track_id": tid, "t": t, "box": [0.4, 0.2, 0.5, 0.8], "keypoints": None, "speed_hps": speed, "object_dist": {}, "zone_types": ["queue"], "phone_score": 0.0, "frame_aspect": 16 / 9}


def test_build_dataset_windows_labels_and_split():
    tracks = {}
    segments = []
    for c in range(6):
        clip = f"clip{c}"
        recs = [_obs(clip, "1", round(i * 0.2, 2), 0.0 if i < 50 else 1.5) for i in range(100)]  # 20 s
        tracks[(clip, "1")] = recs
        segments += [(clip, "1", 0.0, 10.0, "standing"), (clip, "1", 10.0, 20.0, "walking"), (clip, "1", 0.0, 20.0, "outside_zone")]
    data, stats = build_dataset(tracks, segments, stride=1.0, min_coverage=0.67, val=0.2, test=0.2)
    assert data["x"].shape[1:] == (af.T, af.F)
    assert stats["skipped_labels"] == {"outside_zone": 6}
    states = list(data["states"])
    assert set(stats["per_state"]) == {"standing", "walking"}
    # Walking windows must see the higher image speed in their last step.
    speed_col = list(af.FEATURE_NAMES).index("speed_hps")
    walking = data["x"][data["y"] == states.index("walking")]
    assert np.all(walking[:, -1, speed_col] > 1.0)
    # Clips never straddle splits.
    for clip in set(data["clip"]):
        assert len(set(data["split"][data["clip"] == clip])) == 1


def test_build_dataset_rejects_empty():
    with pytest.raises(ValueError):
        build_dataset({}, [("c", "1", 0.0, 5.0, "standing")])
