import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from cctv_contracts.commands import CommandType, EdgeCommand, LiveStartPayload
from cctv_contracts.config import CameraConfig, EdgeConfig, ZoneConfig
from cctv_contracts.messages import (
    EventMessage,
    HeatmapGrid,
    IngestBatch,
    MessageKind,
    MetricsMessage,
    parse_message,
)
from cctv_contracts.rules import RULE_TEMPLATES, RuleDefinition
from cctv_contracts.subjects import command_subject, ingest_subject, live_subject, parse_ingest_subject

STORE = uuid.uuid4()
ORG = uuid.uuid4()
CAM = uuid.uuid4()
FLOOR = uuid.uuid4()
NOW = datetime(2026, 10, 5, 3, 0, tzinfo=timezone.utc)


def make_config(**overrides):
    zone_id = uuid.uuid4()
    data = {
        "generated_at": NOW,
        "store": {
            "id": STORE,
            "org_id": ORG,
            "name": "Kopi Senja - Kemang",
            "opening_hours": [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "07:00", "end": "22:00"}],
            "capacity": 60,
            "floors": [{"id": FLOOR, "name": "Ground", "width_m": 12, "height_m": 8}],
            "staff_roles": ["Barista", "cashier"],
        },
        "cameras": [
            {
                "id": CAM,
                "name": "Bar",
                "stream_url": "rtsp://user:pw@10.0.0.10/stream1",
                "floor_id": FLOOR,
                "privacy_masks": [[(0.8, 0.0), (1.0, 0.0), (1.0, 0.2), (0.8, 0.2)]],
            }
        ],
        "zones": [
            {
                "id": zone_id,
                "version": 1,
                "camera_id": CAM,
                "name": "Bar",
                "type": "work",
                "points": [(0.1, 0.5), (0.6, 0.5), (0.6, 0.95), (0.1, 0.95)],
                "role": "Barista",
            },
            {
                "id": uuid.uuid4(),
                "version": 2,
                "camera_id": CAM,
                "name": "Door",
                "type": "entrance_line",
                "points": [(0.2, 0.3), (0.8, 0.3)],
                "in_side": "right",
                "counting_group": "main-door",
            },
        ],
        "shifts": [
            {
                "id": uuid.uuid4(),
                "name": "Morning bar",
                "role": "barista",
                "zone_ids": [zone_id],
                "days": [0, 1, 2, 3, 4],
                "start": "07:00",
                "end": "15:00",
            }
        ],
        "rules": [
            RuleDefinition(id=uuid.uuid4(), **RULE_TEMPLATES["employee_phone_use"].spec.model_dump()).model_dump(mode="json")
        ],
    }
    data.update(overrides)
    return data


def test_edge_config_roundtrip_and_version_stability():
    cfg = EdgeConfig.model_validate(make_config()).with_version()
    assert cfg.store.staff_roles == ["barista", "cashier"]
    assert cfg.zones[0].role == "barista"
    again = EdgeConfig.model_validate_json(cfg.model_dump_json())
    assert again.compute_version() == cfg.version
    # generated_at does not change the version
    later = again.model_copy(update={"generated_at": NOW + timedelta(hours=1)})
    assert later.compute_version() == cfg.version


def test_edge_config_rejects_dangling_references():
    data = make_config()
    data["zones"][0]["camera_id"] = uuid.uuid4()
    with pytest.raises(ValidationError, match="unknown camera"):
        EdgeConfig.model_validate(data)
    data = make_config()
    data["shifts"][0]["zone_ids"] = [uuid.uuid4()]
    with pytest.raises(ValidationError, match="unknown zones"):
        EdgeConfig.model_validate(data)
    data = make_config()
    data["cameras"][0]["floor_id"] = uuid.uuid4()
    with pytest.raises(ValidationError, match="unknown floor"):
        EdgeConfig.model_validate(data)


def test_bad_timezone_and_stream_url():
    data = make_config()
    data["store"]["timezone"] = "Nowhere/City"
    with pytest.raises(ValidationError, match="timezone"):
        EdgeConfig.model_validate(data)
    with pytest.raises(ValidationError, match="stream URL"):
        CameraConfig(id=CAM, name="x", stream_url="ftp://camera/1")


def test_zone_geometry_by_type():
    with pytest.raises(ValidationError, match="exactly 2"):
        ZoneConfig(id=uuid.uuid4(), version=1, camera_id=CAM, name="L", type="entrance_line", points=[(0, 0), (1, 1), (0, 1)])
    with pytest.raises(ValidationError, match="only seating"):
        ZoneConfig(id=uuid.uuid4(), version=1, camera_id=CAM, name="T", type="queue", is_table=True, points=[(0, 0), (1, 0), (1, 1)])
    br = ZoneConfig(id=uuid.uuid4(), version=1, camera_id=CAM, name="Break", type="break_room", points=[(0, 0), (1, 0), (1, 1)])
    assert br.phone_exempt is True


def event_msg(**event_overrides):
    ev = {
        "event_id": str(uuid.uuid4()),
        "action": "opened",
        "type": "phone_use",
        "severity": "medium",
        "subject": "employee",
        "camera_id": str(CAM),
        "track_id": "cam:17",
        "started_at": "2026-10-05T03:00:00Z",
        "triggered_at": "2026-10-05T03:03:00Z",
        "confidence": 0.91,
        "bbox": [0.1, 0.2, 0.3, 0.9],
    }
    ev.update(event_overrides)
    return {"kind": "event", "store_id": str(STORE), "device_id": "edge-1", "event": ev}


def test_parse_event_message_and_discriminator():
    msg = parse_message(json.dumps(event_msg()).encode())
    assert isinstance(msg, EventMessage)
    assert msg.event.triggered_at.tzinfo is not None
    metrics = parse_message({"kind": "metrics", "store_id": str(STORE), "device_id": "e", "points": []})
    assert isinstance(metrics, MetricsMessage)
    with pytest.raises(ValidationError):
        parse_message({"kind": "unknown", "store_id": str(STORE), "device_id": "e"})


def test_event_time_validation():
    with pytest.raises(ValidationError, match="triggered_at"):
        parse_message(event_msg(triggered_at="2026-10-05T02:00:00Z"))
    with pytest.raises(ValidationError, match="closed event needs ended_at"):
        parse_message(event_msg(action="closed"))
    with pytest.raises(ValidationError, match="bbox"):
        parse_message(event_msg(bbox=[0.5, 0.5, 0.1, 0.1]))


def test_heatmap_grid_validation():
    with pytest.raises(ValidationError, match="floor_id"):
        HeatmapGrid(bucket_start=NOW, space="floor", cell_size=0.5, grid_w=10, grid_h=10, role="customer")
    with pytest.raises(ValidationError, match="outside the grid"):
        HeatmapGrid(bucket_start=NOW, space="image", camera_id=CAM, cell_size=0.1, grid_w=2, grid_h=2, role="customer", cells=[{"ix": 5, "iy": 0, "value": 1}])


def test_ingest_batch_mixed_kinds():
    batch = IngestBatch.model_validate({"messages": [event_msg(), {"kind": "visits", "store_id": str(STORE), "device_id": "e", "visits": []}]})
    assert [m.kind for m in batch.messages] == ["event", "visits"]


def test_subjects():
    s = ingest_subject(STORE, MessageKind.EVENT)
    assert parse_ingest_subject(s) == (str(STORE), MessageKind.EVENT)
    with pytest.raises(ValueError):
        parse_ingest_subject("cctv.other.x.event")
    assert command_subject(STORE).startswith("cctv.cmd.")
    assert live_subject(STORE, CAM).endswith(str(CAM))


def test_command_payloads():
    cmd = EdgeCommand(type=CommandType.LIVE_START, payload=LiveStartPayload(camera_id=CAM).model_dump(mode="json"))
    parsed = LiveStartPayload.model_validate(cmd.payload)
    assert parsed.max_fps == 5.0
    with pytest.raises(ValidationError):
        LiveStartPayload(camera_id=CAM, max_fps=100)


def test_live_state_is_ephemeral_kind():
    from cctv_contracts.messages import EPHEMERAL_KINDS, LiveStateMessage
    from cctv_contracts.subjects import state_subject

    msg = parse_message({"kind": "live_state", "store_id": str(STORE), "device_id": "e", "ts": "2026-10-05T03:00:00Z", "occupancy": 12, "zones": [{"zone_id": str(uuid.uuid4()), "occupancy": 3, "queue_length": 2}]})
    assert isinstance(msg, LiveStateMessage)
    assert MessageKind.LIVE_STATE in EPHEMERAL_KINDS and MessageKind.EVENT not in EPHEMERAL_KINDS
    assert state_subject(STORE) == f"cctv.state.{STORE}.live_state"


def test_demo_entrance_in_side_matches_camera_geometry():
    from cctv_contracts.demo import DEMO_SCENE
    from cctv_contracts.geometry import line_side, side_name_to_sign

    side = DEMO_SCENE.line_in_side("cam_entrance", "entrance")
    assert side == "left"  # cam_entrance faces the door: A projects right of B on screen
    a, b = DEMO_SCENE.zone_image_points("cam_entrance", "entrance")
    inside_uv, _ = DEMO_SCENE.camera("cam_entrance").camera.floor_to_image([(2.0, 6.8)])
    outside_uv, _ = DEMO_SCENE.camera("cam_entrance").camera.floor_to_image([(2.0, 8.8)])
    assert line_side(a, b, tuple(inside_uv[0])) == side_name_to_sign(side)
    assert line_side(a, b, tuple(outside_uv[0])) == -side_name_to_sign(side)
    assert DEMO_SCENE.zone("entrance").in_side == side  # static value agrees with geometry
