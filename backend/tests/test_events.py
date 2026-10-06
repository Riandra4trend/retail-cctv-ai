from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import AuditLog, DatasetItem

from .conftest import SQUARE, Harness, World, event_message, make_camera, make_device, make_zone


async def _ingest(h: Harness, token: str, msgs: list[dict[str, Any]]) -> None:
    r = await h.client.post("/api/v1/edge/ingest", json={"messages": msgs}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and not r.json()["rejected"], r.text


async def _event_with_media(h: Harness, store_id: uuid.UUID, clip: bytes = b"0123456789" * 100) -> str:
    token, _ = await make_device(h, store_id, name=f"dev-{uuid.uuid4().hex[:4]}")
    eid = uuid.uuid4()
    msg = event_message(store_id, eid, "closed", clip_status="ready", snapshot_status="ready", bbox=[0.1, 0.2, 0.3, 0.6])
    files = {"clip": ("clip.mp4", clip, "video/mp4"), "snapshot": ("s.jpg", b"\xff\xd8\xff\xe0snap", "image/jpeg")}
    r = await h.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, files=files, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return str(eid)


async def test_event_list_filters_pagination_and_detail(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a, name="Bar cam")
    zone = await make_zone(harness, cam["id"], "Bar", "work", SQUARE)
    base = datetime.now(UTC) - timedelta(hours=2)
    msgs = []
    for i in range(7):
        t = base + timedelta(minutes=10 * i)
        msgs.append(
            event_message(
                world.store_a, uuid.uuid4(), started_at=(t - timedelta(minutes=3)).isoformat(), triggered_at=t.isoformat(),
                type="phone_use" if i % 2 == 0 else "queue_length", subject="employee" if i % 2 == 0 else "zone",
                severity="high" if i < 3 else "low", camera_id=cam["id"], zone_id=zone["id"] if i % 2 == 0 else None,
                **({"value": 8.0, "threshold": 6.0, "peak_value": 9.0} if i % 2 else {}),
            )
        )
    await _ingest(harness, token, msgs)
    owner = await harness.headers(world.users["owner"])
    page = (await harness.client.get("/api/v1/events?limit=3", headers=owner)).json()
    assert len(page["items"]) == 3 and page["next_cursor"]
    times = [e["triggered_at"] for e in page["items"]]
    assert times == sorted(times, reverse=True)
    seen = [e["id"] for e in page["items"]]
    cursor = page["next_cursor"]
    while cursor:
        page = (await harness.client.get(f"/api/v1/events?limit=3&cursor={cursor}", headers=owner)).json()
        seen += [e["id"] for e in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == 7 and len(set(seen)) == 7
    assert (await harness.client.get("/api/v1/events?cursor=garbage", headers=owner)).status_code == 400
    phone = (await harness.client.get("/api/v1/events?type=phone_use&severity=high", headers=owner)).json()["items"]
    assert len(phone) == 2 and all(e["type"] == "phone_use" for e in phone)
    first = phone[0]
    assert first["title"] == "Using phone 3 min — Bar" and first["zone_name"] == "Bar" and first["camera_name"] == "Bar cam"
    id_title = (await harness.client.get("/api/v1/events?type=phone_use&severity=high", headers={**owner, "Accept-Language": "id"})).json()["items"][0]["title"]
    assert id_title == "Menggunakan ponsel 3 mnt — Bar"
    queue = (await harness.client.get("/api/v1/events?type=queue_length", headers=owner)).json()["items"][0]
    assert queue["title"] == "Queue length 9 people — Bar cam"
    assert len((await harness.client.get("/api/v1/events?q=bar cam", headers=owner)).json()["items"]) == 7
    assert len((await harness.client.get("/api/v1/events?q=ponsel", headers=owner)).json()["items"]) == 4
    assert len((await harness.client.get(f"/api/v1/events?zone_id={zone['id']}", headers=owner)).json()["items"]) == 4
    assert (await harness.client.get("/api/v1/events?status=bogus", headers=owner)).status_code == 400
    old = (await harness.client.get("/api/v1/events", params={"from": (base - timedelta(days=3)).isoformat(), "to": (base - timedelta(days=2)).isoformat()}, headers=owner)).json()
    assert old["items"] == []
    r = await harness.client.get("/api/v1/events", params={"from": "2020-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"}, headers=owner)
    assert r.status_code == 400  # > 400 days
    detail = (await harness.client.get(f"/api/v1/events/{first['id']}", headers=owner)).json()
    assert detail["comments"] == [] and detail["history"] == [] and detail["alerts"][0]["channel"] == "in_app"
    stats = (await harness.client.get("/api/v1/events/stats", headers=owner)).json()
    assert stats["total"] == 7 and stats["by_status"]["new"] == 7 and stats["by_type"] == {"phone_use": 4, "queue_length": 3}
    assert stats["precision"] is None and stats["alert_latency_p95_ms"] is not None


async def test_workflow_transitions_comments_history_and_dataset(harness: Harness, world: World) -> None:
    eid = await _event_with_media(harness, world.store_a)
    m = await harness.headers(world.users["manager_a"])
    r = await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "acknowledged", "comment": "Checking"}, headers=m)
    assert r.status_code == 200 and r.json()["status"] == "acknowledged" and r.json()["acknowledged_by"] == "manager.a"
    r = await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "new"}, headers=m)
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_transition"
    r = await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "false_positive", "false_positive_reason": "POS tablet"}, headers=m)
    assert r.status_code == 200 and r.json()["status"] == "false_positive" and r.json()["false_positive_reason"] == "POS tablet"
    r = await harness.client.post(f"/api/v1/events/{eid}/comments", json={"body": "Noted"}, headers=m)
    assert r.status_code == 201 and r.json()["user_name"] == "manager.a"
    assert (await harness.client.post(f"/api/v1/events/{eid}/comments", json={"body": ""}, headers=m)).status_code == 422
    assert (await harness.client.post(f"/api/v1/events/{eid}/comments", json={"body": "x" * 2001}, headers=m)).status_code == 422
    detail = (await harness.client.get(f"/api/v1/events/{eid}", headers=m)).json()
    assert [c["body"] for c in detail["comments"]] == ["Checking", "Noted"] and detail["comment_count"] == 2
    assert [(h["from_status"], h["to_status"]) for h in detail["history"]] == [("new", "acknowledged"), ("acknowledged", "false_positive")]
    # Reopen then resolve.
    assert (await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "acknowledged"}, headers=m)).json()["false_positive_reason"] is None
    assert (await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "resolved"}, headers=m)).json()["resolved_at"] is not None
    async with harness.ctx.db.session() as s:
        items = (await s.execute(select(DatasetItem).where(DatasetItem.event_id == uuid.UUID(eid)))).scalars().all()
        assert len(items) == 1 and items[0].source == "false_positive" and items[0].label == "false_positive:phone_use"
        assert items[0].clip_key and items[0].clip_key.startswith("dataset/") and items[0].notes == "POS tablet"
        audits = [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_id == eid))).scalars()]
    assert audits.count("event.transition") == 4


async def test_media_signed_urls_range_and_tokens(harness: Harness, world: World) -> None:
    clip = bytes(range(256)) * 8
    eid = await _event_with_media(harness, world.store_a, clip=clip)
    m = await harness.headers(world.users["manager_a"])
    r = await harness.client.get(f"/api/v1/events/{eid}/media/clip", headers=m)
    assert r.status_code == 200
    signed = r.json()
    assert signed["url"].startswith("/api/v1/media/stream/") and signed["expires_at"].endswith("Z")
    full = await harness.client.get(signed["url"])
    assert full.status_code == 200 and full.content == clip and full.headers["accept-ranges"] == "bytes" and full.headers["content-type"] == "video/mp4"
    part = await harness.client.get(signed["url"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == clip[100:200] and part.headers["content-range"] == f"bytes 100-199/{len(clip)}"
    tail = await harness.client.get(signed["url"], headers={"Range": "bytes=-10"})
    assert tail.status_code == 206 and tail.content == clip[-10:]
    open_end = await harness.client.get(signed["url"], headers={"Range": "bytes=2000-"})
    assert open_end.status_code == 206 and open_end.content == clip[2000:]
    bad = await harness.client.get(signed["url"], headers={"Range": f"bytes={len(clip) + 5}-"})
    assert bad.status_code == 416 and bad.json()["error"]["code"] == "range_not_satisfiable"
    token = signed["url"].rsplit("/", 1)[1]
    body, sig = token.split(".")
    tampered = await harness.client.get(f"/api/v1/media/stream/{body}.{sig[:-2]}AA")
    assert tampered.status_code == 403 and tampered.json()["error"]["code"] == "forbidden"
    expired_token, _ = harness.ctx.media.issue("events/x/clip.mp4", content_type="video/mp4", ttl_seconds=-5)
    r = await harness.client.get(f"/api/v1/media/stream/{expired_token}")
    assert r.status_code == 403 and "expired" in r.json()["error"]["message"]
    snap = (await harness.client.get(f"/api/v1/events/{eid}/media/snapshot", headers=m)).json()
    assert (await harness.client.get(snap["url"])).content == b"\xff\xd8\xff\xe0snap"
    assert (await harness.client.get(f"/api/v1/events/{eid}/media/thumbnail", headers=m)).status_code == 404
    async with harness.ctx.db.session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_id == eid))).scalars()]
    assert actions.count("clip.view") == 1 and actions.count("snapshot.view") == 1
    # Not ready -> 404
    token2, _ = await make_device(harness, world.store_a, name="d2")
    eid2 = uuid.uuid4()
    await _ingest(harness, token2, [event_message(world.store_a, eid2)])
    r = await harness.client.get(f"/api/v1/events/{eid2}/media/clip", headers=m)
    assert r.status_code == 404


async def test_export_zip(harness: Harness, world: World) -> None:
    eid = await _event_with_media(harness, world.store_a)
    m = await harness.headers(world.users["manager_a"])
    r = await harness.client.post(f"/api/v1/events/{eid}/export", headers=m)
    assert r.status_code == 200
    url = r.json()["url"]
    resp = await harness.client.get(url)
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    assert f'filename="event-{eid}.zip"' in resp.headers["content-disposition"] and resp.headers["content-disposition"].startswith("attachment")
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert sorted(zf.namelist()) == ["clip.mp4", "event.json", "snapshot.jpg"]
    doc = json.loads(zf.read("event.json"))
    assert doc["id"] == eid and "comments" in doc and "alerts" in doc
    analyst = await harness.headers(world.users["analyst"])
    assert (await harness.client.post(f"/api/v1/events/{eid}/export", headers=analyst)).status_code == 403
    async with harness.ctx.db.session() as s:
        assert (await s.execute(select(AuditLog).where(AuditLog.action == "clip.export"))).scalars().first() is not None


async def test_notifications(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    await _ingest(harness, token, [event_message(world.store_a, uuid.uuid4()) for _ in range(3)])
    m = await harness.headers(world.users["manager_a"])
    assert (await harness.client.get("/api/v1/notifications/unread-count", headers=m)).json() == {"count": 3}
    page = (await harness.client.get("/api/v1/notifications?limit=2", headers=m)).json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    n = page["items"][0]
    assert n["title"] and n["store_id"] == str(world.store_a) and n["read_at"] is None
    assert (await harness.client.post(f"/api/v1/notifications/{n['id']}/read", headers=m)).status_code == 204
    assert (await harness.client.get("/api/v1/notifications/unread-count", headers=m)).json() == {"count": 2}
    assert len((await harness.client.get("/api/v1/notifications?unread_only=true", headers=m)).json()["items"]) == 2
    other = await harness.headers(world.users["owner"])
    assert (await harness.client.post(f"/api/v1/notifications/{n['id']}/read", headers=other)).status_code == 404
    assert (await harness.client.post("/api/v1/notifications/read-all", headers=m)).status_code == 204
    assert (await harness.client.get("/api/v1/notifications/unread-count", headers=m)).json() == {"count": 0}
    mb = await harness.headers(world.users["manager_b"])
    assert (await harness.client.get("/api/v1/notifications/unread-count", headers=mb)).json() == {"count": 0}


async def test_track_label_correction(harness: Harness, world: World) -> None:
    cam = await make_camera(harness, world.store_a)
    m = await harness.headers(world.users["manager_a"])
    body = {"store_id": str(world.store_a), "camera_id": cam["id"], "track_id": "bar:5", "role": "customer"}
    r = await harness.client.post("/api/v1/tracks/label", json=body, headers=m)
    assert r.status_code == 200 and r.json()["applied_on_edge"] is False
    seen = harness.bus.edge_ok(world.store_a)
    r = await harness.client.post("/api/v1/tracks/label", json=body, headers=m)
    assert r.json()["applied_on_edge"] is True
    cmd = next(c for c in seen if c.type == "label_correction")
    assert cmd.payload == {"camera_id": cam["id"], "track_id": "bar:5", "role": "customer"}
    other_cam = await make_camera(harness, world.store_b)
    r = await harness.client.post("/api/v1/tracks/label", json={**body, "camera_id": other_cam["id"]}, headers=m)
    assert r.status_code == 400
    analyst = await harness.headers(world.users["analyst"])
    assert (await harness.client.post("/api/v1/tracks/label", json=body, headers=analyst)).status_code == 403
    items = (await harness.client.get("/api/v1/dataset/items?source=role_correction", headers=analyst)).json()["items"]
    assert len(items) == 2 and items[0]["label"] == "role:customer"


async def test_dataset_export_formats(harness: Harness, world: World) -> None:
    eid = await _event_with_media(harness, world.store_a)
    m = await harness.headers(world.users["manager_a"])
    await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "false_positive", "comment": "bad"}, headers=m)
    analyst = await harness.headers(world.users["analyst"])
    items = (await harness.client.get("/api/v1/dataset/items", headers=analyst)).json()["items"]
    assert len(items) == 1 and items[0]["has_clip"] and items[0]["has_snapshot"] and items[0]["status"] == "pending"
    r = await harness.client.post("/api/v1/dataset/export", json={"format": "coco"}, headers=analyst)
    assert r.status_code == 200 and r.json()["count"] == 1
    zf = zipfile.ZipFile(io.BytesIO((await harness.client.get(r.json()["url"])).content))
    names = zf.namelist()
    assert "annotations.json" in names and "manifest.json" in names and any(n.endswith("event.json") for n in names)
    coco = json.loads(zf.read("annotations.json"))
    assert coco["categories"][0]["name"] == "false_positive:phone_use" and len(coco["images"]) == 1
    items = (await harness.client.get("/api/v1/dataset/items?status=exported", headers=analyst)).json()["items"]
    assert items[0]["exported_at"] is not None
    r = await harness.client.post("/api/v1/dataset/export", json={"format": "cvat_video", "item_ids": [items[0]["id"]]}, headers=analyst)
    zf = zipfile.ZipFile(io.BytesIO((await harness.client.get(r.json()["url"])).content))
    xml = zf.read(f"items/{items[0]['id']}/annotations.xml").decode()
    assert "<annotations>" in xml and 'label="false_positive:phone_use"' in xml and "<box" in xml
    r = await harness.client.patch(f"/api/v1/dataset/items/{items[0]['id']}", json={"status": "discarded", "notes": "dup"}, headers=analyst)
    assert r.json()["status"] == "discarded"
    assert (await harness.client.post("/api/v1/dataset/export", json={"format": "coco", "item_ids": [str(uuid.uuid4())]}, headers=analyst)).status_code == 404
    hr = await harness.headers(world.users["hr"])
    assert (await harness.client.get("/api/v1/dataset/items", headers=hr)).status_code == 403
    async with harness.ctx.db.session() as s:
        assert len((await s.execute(select(AuditLog).where(AuditLog.action == "dataset.export"))).scalars().all()) == 2
