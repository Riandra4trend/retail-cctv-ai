"""Stores, floors, edge devices, cameras (incl. calibration & masks), zones, templates, shifts."""

from __future__ import annotations

import io
import uuid

from PIL import Image
from sqlalchemy import select

from cctv_contracts.demo import DEMO_SCENE

from app.models import AuditLog, Camera, Rule, ZoneVersion

from .conftest import SQUARE, Harness, World, make_camera, make_zone


# ------------------------------------------------------------------ stores & regions
async def test_store_crud_and_auto_rules(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    body = {
        "name": "Store C",
        "code": "C-1",
        "region_id": str(world.region_id),
        "opening_hours": [{"days": [0, 1, 2, 3, 4], "start": "08:00:00", "end": "21:30"}],
        "capacity": 30,
        "occupancy_mode": "visible",
        "day_reset_time": "05:00",
        "staff_roles": ["Barista"],
    }
    r = await harness.client.post("/api/v1/stores", json=body, headers=owner)
    assert r.status_code == 201, r.text
    store = r.json()
    assert store["opening_hours"] == [{"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "21:30"}]
    assert store["timezone"] == "Asia/Jakarta" and store["edge_status"] == "never" and store["camera_count"] == 0
    assert store["staff_roles"] == ["barista"] and store["day_reset_time"] == "05:00"
    async with harness.ctx.db.session() as s:
        templates = sorted(r.template for r in (await s.execute(select(Rule).where(Rule.store_id == uuid.UUID(store["id"])))).scalars())
    assert templates == sorted(["employee_outside_zone", "employee_phone_use", "store_occupancy_high", "camera_offline", "camera_blocked", "camera_moved", "camera_low_light"])
    r = await harness.client.post("/api/v1/stores", json={"name": "Dup", "code": "C-1"}, headers=owner)
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate"
    r = await harness.client.patch(f"/api/v1/stores/{store['id']}", json={"capacity": None, "timezone": "Asia/Makassar"}, headers=owner)
    assert r.status_code == 200 and r.json()["capacity"] is None and r.json()["timezone"] == "Asia/Makassar"
    r = await harness.client.patch(f"/api/v1/stores/{store['id']}", json={"timezone": "Mars/Base"}, headers=owner)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert isinstance(r.json()["error"]["details"], list) and r.json()["error"]["details"][0]["loc"][0] == "body"
    r = await harness.client.delete(f"/api/v1/stores/{store['id']}", headers=owner)
    assert r.status_code == 204
    assert (await harness.client.get(f"/api/v1/stores/{store['id']}", headers=owner)).status_code == 404
    # The code is free again after the soft delete.
    assert (await harness.client.post("/api/v1/stores", json={"name": "C again", "code": "C-1"}, headers=owner)).status_code == 201


async def test_area_manager_cannot_create_stores_but_region_admin_rules(harness: Harness, world: World) -> None:
    area = await harness.headers(world.users["area"])
    r = await harness.client.post("/api/v1/stores", json={"name": "X", "code": "X", "region_id": str(world.region_id)}, headers=area)
    assert r.status_code == 403


async def test_regions(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    regions = (await harness.client.get("/api/v1/regions", headers=owner)).json()
    assert regions == [{"id": str(world.region_id), "name": "Region 1", "store_count": 2}]
    r = await harness.client.post("/api/v1/regions", json={"name": "Bandung"}, headers=owner)
    assert r.status_code == 201 and r.json()["store_count"] == 0
    assert (await harness.client.post("/api/v1/regions", json={"name": "Bandung"}, headers=owner)).status_code == 409
    rid = r.json()["id"]
    assert (await harness.client.patch(f"/api/v1/regions/{rid}", json={"name": "Bandung Raya"}, headers=owner)).json()["name"] == "Bandung Raya"
    r = await harness.client.delete(f"/api/v1/regions/{world.region_id}", headers=owner)
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    assert (await harness.client.delete(f"/api/v1/regions/{rid}", headers=owner)).status_code == 204


async def test_org_settings_patch(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    org = (await harness.client.get("/api/v1/org", headers=owner)).json()
    assert org["settings"]["default_timezone"] == "Asia/Jakarta" and org["settings"]["hr_individual_reports"] is False
    r = await harness.client.patch(
        "/api/v1/org", json={"settings": {"hr_individual_reports": True, "summary_local_time": "07:30:00", "edge_settings": {"phone_confidence": 0.4}}}, headers=owner
    )
    assert r.status_code == 200, r.text
    s = r.json()["settings"]
    assert s["hr_individual_reports"] is True and s["summary_local_time"] == "07:30"
    r = await harness.client.patch("/api/v1/org", json={"settings": {"edge_settings": {"unknown_knob": 1}}}, headers=owner)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert r.json()["error"]["details"] == [{"loc": ["body", "settings", "edge_settings", "unknown_knob"], "msg": "unknown edge setting"}]
    r = await harness.client.patch("/api/v1/org", json={"settings": {"edge_settings": {"phone_confidence": "high"}}}, headers=owner)
    assert r.status_code == 422 and r.json()["error"]["details"][0]["loc"][:4] == ["body", "settings", "edge_settings", "phone_confidence"]
    assert "Traceback" not in r.text and "pydantic" not in r.text
    r = await harness.client.patch("/api/v1/org", json={"settings": {"weekly_summary_day": 9}}, headers=owner)
    assert r.status_code == 422
    async with harness.ctx.db.session() as sess:
        actions = [a.action for a in (await sess.execute(select(AuditLog))).scalars()]
    assert "org.update" in actions


# ------------------------------------------------------------------ floors
def _png(w: int = 100, h: int = 60) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (200, 200, 200)).save(out, format="PNG")
    return out.getvalue()


async def test_floors_and_plan_upload(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post(f"/api/v1/stores/{world.store_a}/floors", json={"name": "Ground", "width_m": 14, "height_m": 9}, headers=owner)
    assert r.status_code == 201
    floor = r.json()
    assert floor["plan_url"] is None and floor["level"] == 0
    r = await harness.client.put(f"/api/v1/floors/{floor['id']}/plan", files={"file": ("plan.png", _png(), "image/png")}, headers=owner)
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["plan_width_px"] == 100 and f["plan_height_px"] == 60 and f["plan_url"].startswith("/api/v1/media/stream/")
    img = await harness.client.get(f["plan_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content.startswith(b"\x89PNG")
    r = await harness.client.put(f"/api/v1/floors/{floor['id']}/plan", files={"file": ("plan.txt", b"not an image", "text/plain")}, headers=owner)
    assert r.status_code == 400
    harness.ctx.settings.max_plan_bytes = 10  # type: ignore[misc]
    r = await harness.client.put(f"/api/v1/floors/{floor['id']}/plan", files={"file": ("plan.png", _png(), "image/png")}, headers=owner)
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    manager = await harness.headers(world.users["manager_a"])
    assert len((await harness.client.get(f"/api/v1/stores/{world.store_a}/floors", headers=manager)).json()) == 1
    assert (await harness.client.post(f"/api/v1/stores/{world.store_a}/floors", json={"name": "X", "width_m": 1, "height_m": 1}, headers=manager)).status_code == 403
    assert (await harness.client.patch(f"/api/v1/floors/{floor['id']}", json={"name": "Lantai 1"}, headers=owner)).json()["name"] == "Lantai 1"
    assert (await harness.client.delete(f"/api/v1/floors/{floor['id']}", headers=owner)).status_code == 204
    assert (await harness.client.get(f"/api/v1/stores/{world.store_a}/floors", headers=owner)).json() == []


# ------------------------------------------------------------------ edge devices
async def test_edge_device_lifecycle(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post(f"/api/v1/stores/{world.store_a}/edge-devices", json={"name": "Box 1"}, headers=owner)
    assert r.status_code == 201
    dev = r.json()
    assert dev["token"].startswith("cctv_edge_") and dev["status"] == "never" and dev["device_id"].startswith("edge-")
    listed = (await harness.client.get(f"/api/v1/stores/{world.store_a}/edge-devices", headers=owner)).json()
    assert len(listed) == 1 and "token" not in listed[0]
    auth = {"Authorization": f"Bearer {dev['token']}"}
    assert (await harness.client.get("/api/v1/edge/config", headers=auth)).status_code == 200
    rotated = (await harness.client.post(f"/api/v1/edge-devices/{dev['id']}/rotate-token", headers=owner)).json()
    assert rotated["token"] != dev["token"] and rotated["device_id"] == dev["device_id"]
    r = await harness.client.get("/api/v1/edge/config", headers=auth)
    assert r.status_code == 401
    assert (await harness.client.get("/api/v1/edge/config", headers={"Authorization": f"Bearer {rotated['token']}"})).status_code == 200
    assert (await harness.client.delete(f"/api/v1/edge-devices/{dev['id']}", headers=owner)).status_code == 204
    assert (await harness.client.get("/api/v1/edge/config", headers={"Authorization": f"Bearer {rotated['token']}"})).status_code == 401
    manager = await harness.headers(world.users["manager_a"])
    assert (await harness.client.get(f"/api/v1/stores/{world.store_a}/edge-devices", headers=manager)).status_code == 200  # health.view
    assert (await harness.client.post(f"/api/v1/stores/{world.store_a}/edge-devices", json={"name": "x"}, headers=manager)).status_code == 403


# ------------------------------------------------------------------ cameras
async def test_camera_crud_masks_credentials(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a, url="rtsp://admin:s3cr3t@10.1.1.9:554/Streaming/101")
    assert cam["stream_url_masked"] == "rtsp://***:***@10.1.1.9:554/Streaming/101"
    assert cam["status"] == "unknown" and cam["health_flags"] == [] and cam["calibration"] is None
    async with harness.ctx.db.session() as s:
        row = await s.get(Camera, uuid.UUID(cam["id"]))
        assert row is not None and "s3cr3t" not in row.stream_url_enc and "s3cr3t" not in row.stream_url_masked
    r = await harness.client.patch(f"/api/v1/cameras/{cam['id']}", json={"enabled": False, "stream_url": "http://cam.local/mjpeg?user=bob&pwd=hunter2"}, headers=owner)
    assert r.status_code == 200
    assert r.json()["status"] == "disabled" and "hunter2" not in r.json()["stream_url_masked"] and "pwd=***" in r.json()["stream_url_masked"]
    r = await harness.client.post("/api/v1/cameras", json={"store_id": str(world.store_a), "name": "bad", "stream_url": "ftp://x/y"}, headers=owner)
    assert r.status_code == 422
    other = await make_camera(harness, world.store_a, name="CAM-2")
    foreign = await make_camera(harness, world.store_b, name="CAM-B")
    r = await harness.client.patch(f"/api/v1/cameras/{cam['id']}", json={"overlaps_with": [other["id"]]}, headers=owner)
    assert r.json()["overlaps_with"] == [other["id"]]
    r = await harness.client.patch(f"/api/v1/cameras/{cam['id']}", json={"overlaps_with": [foreign["id"]]}, headers=owner)
    assert r.status_code == 400
    listed = (await harness.client.get(f"/api/v1/cameras?store_id={world.store_a}", headers=owner)).json()
    assert {c["name"] for c in listed} == {"CAM-1", "CAM-2"}
    manager = await harness.headers(world.users["manager_a"])
    assert (await harness.client.patch(f"/api/v1/cameras/{cam['id']}", json={"name": "x"}, headers=manager)).status_code == 403


async def test_camera_delete_deactivates_zones(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    zone = await make_zone(harness, cam["id"], "Bar", "work", SQUARE, role="barista")
    assert (await harness.client.delete(f"/api/v1/cameras/{cam['id']}", headers=owner)).status_code == 204
    z = (await harness.client.get(f"/api/v1/zones/{zone['id']}", headers=owner)).json()
    assert z["active"] is False
    async with harness.ctx.db.session() as s:
        versions = (await s.execute(select(ZoneVersion).where(ZoneVersion.zone_id == uuid.UUID(zone["id"])))).scalars().all()
        assert all(v.valid_to is not None for v in versions)
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}", headers=owner)).status_code == 404


async def test_privacy_masks(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    r = await harness.client.put(f"/api/v1/cameras/{cam['id']}/privacy-masks", json={"masks": [[[0.8, 0.0], [1.0, 0.0], [1.0, 0.2], [0.8, 0.2]]]}, headers=owner)
    assert r.status_code == 200 and len(r.json()["privacy_masks"]) == 1
    r = await harness.client.put(f"/api/v1/cameras/{cam['id']}/privacy-masks", json={"masks": [[[0, 0], [1, 1], [1, 0], [0, 1]]]}, headers=owner)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_geometry"
    r = await harness.client.put(f"/api/v1/cameras/{cam['id']}/privacy-masks", json={"masks": [[[0, 0], [1.5, 0], [1, 1]]]}, headers=owner)
    assert r.status_code == 400 and "outside the frame" in r.json()["error"]["message"]


async def test_calibration_preview_save_and_zone_reprojection(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    floor = (await harness.client.post(f"/api/v1/stores/{world.store_a}/floors", json={"name": "G", "width_m": 14, "height_m": 9}, headers=owner)).json()
    cam = await make_camera(harness, world.store_a)
    zone = await make_zone(harness, cam["id"], "Queue", "queue", [[0.3, 0.6], [0.7, 0.6], [0.7, 0.9], [0.3, 0.9]])
    assert zone["floor_points"] is None
    pin = DEMO_SCENE.camera("cam_bar").camera
    img, flr = pin.calibration_points()
    body = {"floor_id": floor["id"], "image_points": img, "floor_points": flr}
    r = await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json=body, headers=owner)
    assert r.status_code == 200, r.text
    prev = r.json()
    assert prev["rmse_m"] < 0.01 and prev["warnings"] == [] and prev["calibrated_at"] is None and len(prev["point_errors_m"]) == 5
    four = {"floor_id": floor["id"], "image_points": img[:4], "floor_points": flr[:4]}
    warnings = (await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json=four, headers=owner)).json()["warnings"]
    assert any("5th point" in w for w in warnings)
    bad = {"floor_id": floor["id"], "image_points": img, "floor_points": [*flr[:4], [flr[4][0], flr[4][1] + 3]]}
    warnings = (await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json=bad, headers=owner)).json()["warnings"]
    assert any("0.5 m" in w for w in warnings) and any("more than 1 m" in w for w in warnings)
    small = {"floor_id": floor["id"], "image_points": [[0.4, 0.4], [0.5, 0.4], [0.5, 0.5], [0.4, 0.5], [0.45, 0.45]], "floor_points": [[1, 1], [2, 1], [2, 2], [1, 2], [1.5, 1.5]]}
    warnings = (await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json=small, headers=owner)).json()["warnings"]
    assert any("cover only" in w for w in warnings)
    degenerate = {"floor_id": floor["id"], "image_points": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3], [0.4, 0.4]], "floor_points": [[0, 0], [1, 1], [2, 2], [3, 3]]}
    r = await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json=degenerate, headers=owner)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_calibration"
    r = await harness.client.post(f"/api/v1/cameras/{cam['id']}/calibration/preview", json={**body, "floor_points": flr[:3]}, headers=owner)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_calibration"
    r = await harness.client.put(f"/api/v1/cameras/{cam['id']}/calibration", json=body, headers=owner)
    assert r.status_code == 200
    saved = r.json()
    assert saved["floor_id"] == floor["id"] and saved["calibration"]["calibrated_by"] == world.users["owner"]
    assert saved["calibration"]["calibrated_at"] is not None and len(saved["calibration"]["homography"]) == 3
    z = (await harness.client.get(f"/api/v1/zones/{zone['id']}", headers=owner)).json()
    assert z["floor_points"] is not None and z["area_m2"] and z["area_m2"] > 0
    assert z["version"] == 1  # floor projection is derived; image geometry unchanged
    r = await harness.client.delete(f"/api/v1/cameras/{cam['id']}/calibration", headers=owner)
    assert r.json()["calibration"] is None
    assert (await harness.client.get(f"/api/v1/zones/{zone['id']}", headers=owner)).json()["floor_points"] is None
    async with harness.ctx.db.session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_id == cam["id"]))).scalars()]
    assert actions.count("calibration.update") == 2


async def test_edge_commands_via_fake_edge(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    # No responder -> edge offline.
    r = await harness.client.post(f"/api/v1/stores/{world.store_a}/cameras/discover", json={}, headers=owner)
    assert r.status_code == 503 and r.json()["error"]["code"] == "edge_unavailable"
    harness.bus.edge_timeout(world.store_a)
    r = await harness.client.post(f"/api/v1/stores/{world.store_a}/cameras/probe", json={"url": "rtsp://10.0.0.9/1"}, headers=owner)
    assert r.status_code == 504 and r.json()["error"]["code"] == "edge_timeout"
    import base64

    jpeg = io.BytesIO()
    Image.new("RGB", (32, 18)).save(jpeg, format="JPEG")
    jpeg_b64 = base64.b64encode(jpeg.getvalue()).decode()

    def reply(cmd):  # type: ignore[no-untyped-def]
        if cmd.type == "discover_onvif":
            return {"cameras": [{"address": "10.0.0.20", "xaddr": "http://10.0.0.20/onvif/device_service", "stream_urls": ["rtsp://10.0.0.20/1"], "requires_auth": True}]}
        if cmd.type == "probe_camera":
            return {"ok": True, "width": 1920, "height": 1080, "fps": 25.0, "codec": "h264"}
        if cmd.type == "snapshot":
            return {"camera_id": cmd.payload["camera_id"], "taken_at": "2026-10-05T03:00:00Z", "width": 32, "height": 18, "jpeg_b64": jpeg_b64}
        return {}

    seen = harness.bus.edge_ok(world.store_a, reply)
    found = (await harness.client.post(f"/api/v1/stores/{world.store_a}/cameras/discover", json={"timeout_seconds": 2}, headers=owner)).json()
    assert found[0]["address"] == "10.0.0.20" and found[0]["requires_auth"] is True
    probe = (await harness.client.post(f"/api/v1/stores/{world.store_a}/cameras/probe", json={"url": "rtsp://10.0.0.20/1"}, headers=owner)).json()
    assert probe["ok"] is True and probe["width"] == 1920
    r = await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot?width=640", headers=owner)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == jpeg.getvalue()
    # Cached for 10 s: a second call does not reach the edge.
    n = len([c for c in seen if c.type == "snapshot"])
    await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot?width=640", headers=owner)
    assert len([c for c in seen if c.type == "snapshot"]) == n
    analyst = await harness.headers(world.users["analyst"])
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot", headers=analyst)).status_code == 403
    manager = await harness.headers(world.users["manager_a"])
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot", headers=manager)).status_code == 200
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot?masked=false", headers=manager)).status_code == 403
    async with harness.ctx.db.session() as s:
        assert (await s.execute(select(AuditLog).where(AuditLog.action == "snapshot.live"))).scalars().first() is not None
    r = await harness.client.post(f"/api/v1/cameras/{cam['id']}/reset-reference", headers=owner)
    assert r.json() == {"ok": True}


# ------------------------------------------------------------------ zones
async def test_zone_validation_and_versioning(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    bad = {"camera_id": cam["id"], "name": "Bad", "type": "queue", "points": [[0, 0], [1, 1], [1, 0], [0, 1]]}
    r = await harness.client.post("/api/v1/zones", json=bad, headers=owner)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_geometry" and r.json()["error"]["message"]
    line_bad = {"camera_id": cam["id"], "name": "Door", "type": "entrance_line", "points": [[0.1, 0.1], [0.5, 0.5], [0.2, 0.3]]}
    assert (await harness.client.post("/api/v1/zones", json=line_bad, headers=owner)).json()["error"]["code"] == "invalid_geometry"
    tiny = {"camera_id": cam["id"], "name": "Tiny", "type": "queue", "points": [[0.1, 0.1], [0.1001, 0.1], [0.1, 0.1001]]}
    assert (await harness.client.post("/api/v1/zones", json=tiny, headers=owner)).json()["error"]["code"] == "invalid_geometry"
    table_bad = {"camera_id": cam["id"], "name": "T", "type": "queue", "points": SQUARE, "is_table": True}
    assert (await harness.client.post("/api/v1/zones", json=table_bad, headers=owner)).status_code == 400
    line = await make_zone(harness, cam["id"], "Door", "entrance_line", [[0.1, 0.8], [0.6, 0.8]], in_side="left", counting_group="main")
    assert line["in_side"] == "left" and line["color"] == "#0ea5e9"
    brk = await make_zone(harness, cam["id"], "Break", "break_room", SQUARE)
    assert brk["phone_exempt"] is True
    zone = await make_zone(harness, cam["id"], "Bar", "work", SQUARE, role="Barista", capacity=3)
    assert zone["version"] == 1 and zone["role"] == "barista"
    r = await harness.client.patch(f"/api/v1/zones/{zone['id']}", json={"name": "Bar utama", "capacity": 4, "color": "#112233"}, headers=owner)
    assert r.json()["version"] == 1 and r.json()["name"] == "Bar utama"
    new_pts = [[0.1, 0.1], [0.6, 0.1], [0.6, 0.6], [0.1, 0.6]]
    r = await harness.client.patch(f"/api/v1/zones/{zone['id']}", json={"points": new_pts}, headers=owner)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["points"] == new_pts
    r = await harness.client.patch(f"/api/v1/zones/{zone['id']}", json={"type": "counter"}, headers=owner)
    assert r.json()["version"] == 3
    r = await harness.client.patch(f"/api/v1/zones/{zone['id']}", json={"points": [[0, 0], [1, 1], [1, 0], [0, 1]]}, headers=owner)
    assert r.status_code == 400
    versions = (await harness.client.get(f"/api/v1/zones/{zone['id']}/versions", headers=owner)).json()
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert versions[0]["valid_to"] is None and versions[1]["valid_to"] is not None and versions[2]["valid_to"] is not None
    assert versions[1]["created_by"] == world.users["owner"]
    assert (await harness.client.delete(f"/api/v1/zones/{zone['id']}", headers=owner)).status_code == 204
    zones = (await harness.client.get(f"/api/v1/zones?camera_id={cam['id']}", headers=owner)).json()
    assert zone["id"] not in {z["id"] for z in zones}
    all_zones = (await harness.client.get(f"/api/v1/zones?store_id={world.store_a}&include_inactive=true", headers=owner)).json()
    assert any(z["id"] == zone["id"] and z["active"] is False for z in all_zones)
    versions = (await harness.client.get(f"/api/v1/zones/{zone['id']}/versions", headers=owner)).json()
    assert all(v["valid_to"] is not None for v in versions)
    assert (await harness.client.patch(f"/api/v1/zones/{zone['id']}", json={"name": "x"}, headers=owner)).status_code == 404


async def test_zone_templates_apply(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    src = await make_camera(harness, world.store_a, name="SRC")
    dst = await make_camera(harness, world.store_b, name="DST")
    await make_zone(harness, src["id"], "Bar", "work", SQUARE, role="barista")
    await make_zone(harness, src["id"], "Door", "entrance_line", [[0.1, 0.8], [0.6, 0.8]])
    r = await harness.client.post("/api/v1/zone-templates", json={"name": "Cafe layout", "camera_id": src["id"]}, headers=owner)
    assert r.status_code == 201
    tpl = r.json()
    assert {z["name"] for z in tpl["zones"]} == {"Bar", "Door"}
    await make_zone(harness, dst["id"], "Old", "queue", SQUARE)
    applied = (await harness.client.post(f"/api/v1/zone-templates/{tpl['id']}/apply", json={"camera_id": dst["id"]}, headers=owner)).json()
    assert {z["name"] for z in applied} == {"Bar", "Door"} and all(z["store_id"] == str(world.store_b) for z in applied)
    names = {z["name"] for z in (await harness.client.get(f"/api/v1/zones?camera_id={dst['id']}", headers=owner)).json()}
    assert names == {"Old", "Bar", "Door"}
    applied = (await harness.client.post(f"/api/v1/zone-templates/{tpl['id']}/apply", json={"camera_id": dst["id"], "replace_existing": True}, headers=owner)).json()
    names = sorted(z["name"] for z in (await harness.client.get(f"/api/v1/zones?camera_id={dst['id']}", headers=owner)).json())
    assert names == ["Bar", "Door"]
    assert len((await harness.client.get("/api/v1/zone-templates", headers=owner)).json()) == 1
    hr = await harness.headers(world.users["hr"])
    assert (await harness.client.get("/api/v1/zone-templates", headers=hr)).status_code == 403
    assert (await harness.client.delete(f"/api/v1/zone-templates/{tpl['id']}", headers=owner)).status_code == 204


async def test_shifts(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    bar = await make_zone(harness, cam["id"], "Bar", "work", SQUARE, role="barista")
    queue = await make_zone(harness, cam["id"], "Queue", "queue", [[0.5, 0.5], [0.9, 0.5], [0.9, 0.9], [0.5, 0.9]])
    body = {"store_id": str(world.store_a), "name": "Night", "role": "Barista", "zone_ids": [bar["id"]], "days": [4, 5], "start": "22:00", "end": "06:00", "breaks": [{"start": "02:00", "end": "02:30"}], "required_staff": 2}
    r = await harness.client.post("/api/v1/shifts", json=body, headers=owner)
    assert r.status_code == 201, r.text
    shift = r.json()
    assert shift["role"] == "barista" and shift["start"] == "22:00" and shift["end"] == "06:00" and shift["active"] is True
    r = await harness.client.post("/api/v1/shifts", json={**body, "zone_ids": [queue["id"]]}, headers=owner)
    assert r.status_code == 400 and "work or counter" in r.json()["error"]["message"]
    r = await harness.client.post("/api/v1/shifts", json={**body, "breaks": [{"start": "12:00", "end": "12:30"}]}, headers=owner)
    assert r.status_code == 400
    other_cam = await make_camera(harness, world.store_b)
    foreign = await make_zone(harness, other_cam["id"], "B bar", "work", SQUARE)
    assert (await harness.client.post("/api/v1/shifts", json={**body, "zone_ids": [foreign["id"]]}, headers=owner)).status_code == 400
    area = await harness.headers(world.users["area"])  # area managers manage shifts
    r = await harness.client.patch(f"/api/v1/shifts/{shift['id']}", json={"required_staff": 3, "breaks": []}, headers=area)
    assert r.status_code == 200 and r.json()["required_staff"] == 3 and r.json()["breaks"] == []
    admin = await harness.headers(world.users["admin"])
    assert (await harness.client.patch(f"/api/v1/shifts/{shift['id']}", json={"required_staff": 1}, headers=admin)).status_code == 403
    assert len((await harness.client.get(f"/api/v1/shifts?store_id={world.store_a}", headers=owner)).json()) == 1
    assert (await harness.client.delete(f"/api/v1/shifts/{shift['id']}", headers=owner)).status_code == 204
    assert (await harness.client.get(f"/api/v1/shifts?store_id={world.store_a}", headers=owner)).json() == []
