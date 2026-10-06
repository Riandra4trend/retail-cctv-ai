"""Users & assignments, audit log, retention, health overview and the stale-edge job."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.models import (
    AuditLog,
    Camera,
    DatasetItem,
    EdgeDevice,
    Event,
    ExportFile,
    IngestedMessage,
    LLMCache,
    RetentionSettings,
)
from app.services.analytics.sql_tables import metric_rollups
from app.services.retention import run_retention
from app.workers.jobs import mark_stale_edges

from .conftest import Harness, World, event_message, make_camera, make_device


# ------------------------------------------------------------------ users & assignments
async def test_users_crud_duplicate_and_last_owner(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    users = (await harness.client.get("/api/v1/users", headers=owner)).json()
    assert len(users) == 7 and all("assignments" in u for u in users)
    assert [u["email"] for u in (await harness.client.get("/api/v1/users?q=manager", headers=owner)).json()] == ["manager.a@t.local", "manager.b@t.local"]
    body = {"email": "New.Person@T.local", "name": "New", "locale": "en", "assignments": [{"role": "analyst", "scope_type": "org", "scope_id": str(world.org_id)}]}
    r = await harness.client.post("/api/v1/users", json=body, headers=owner)
    assert r.status_code == 201 and r.json()["email"] == "new.person@t.local" and r.json()["assignments"][0]["scope_name"] == "Test Org"
    r = await harness.client.post("/api/v1/users", json=body, headers=owner)
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate"
    bad = {**body, "email": "x@t.local", "assignments": [{"role": "analyst", "scope_type": "store", "scope_id": str(uuid.uuid4())}]}
    r = await harness.client.post("/api/v1/users", json=bad, headers=owner)
    assert r.status_code == 422 and r.json()["error"]["details"][0]["loc"] == ["body", "assignments", 0, "scope_id"]
    owner_id = next(u["id"] for u in users if u["email"] == world.users["owner"])
    r = await harness.client.put(f"/api/v1/users/{owner_id}/assignments", json={"assignments": [{"role": "analyst", "scope_type": "org", "scope_id": str(world.org_id)}]}, headers=owner)
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    r = await harness.client.patch(f"/api/v1/users/{owner_id}", json={"is_active": False}, headers=owner)
    assert r.status_code == 409
    # Add a second owner, then the first can step down.
    new_id = (await harness.client.get("/api/v1/users?q=new.person", headers=owner)).json()[0]["id"]
    r = await harness.client.put(f"/api/v1/users/{new_id}/assignments", json={"assignments": [{"role": "owner", "scope_type": "org", "scope_id": str(world.org_id)}, {"role": "store_manager", "scope_type": "store", "scope_id": str(world.store_a)}]}, headers=owner)
    assert r.status_code == 200 and {a["role"] for a in r.json()["assignments"]} == {"owner", "store_manager"}
    r = await harness.client.put(f"/api/v1/users/{owner_id}/assignments", json={"assignments": [{"role": "hr_viewer", "scope_type": "region", "scope_id": str(world.region_id)}]}, headers=owner)
    assert r.status_code == 200 and r.json()["assignments"][0]["scope_name"] == "Region 1"
    me = (await harness.client.get("/api/v1/me", headers=owner)).json()
    assert me["org_permissions"] == [] and set(me["store_permissions"]) == {str(world.store_a), str(world.store_b)}
    admin = await harness.headers(world.users["admin"])
    assert (await harness.client.patch(f"/api/v1/users/{new_id}", json={"name": "Renamed", "locale": "id"}, headers=admin)).json()["name"] == "Renamed"
    manager = await harness.headers(world.users["manager_a"])
    assert (await harness.client.post("/api/v1/users", json={**body, "email": "z@t.local"}, headers=manager)).status_code == 403
    async with harness.ctx.db.session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_type == "user"))).scalars()]
    assert actions.count("user.create") == 1 and actions.count("assignments.update") == 2 and "user.update" in actions


async def test_audit_log_filters_and_pagination(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    for i in range(5):
        await harness.client.post("/api/v1/regions", json={"name": f"R{i}"}, headers=owner)
    cam = await make_camera(harness, world.store_a)
    for i in range(3):
        await harness.client.patch(f"/api/v1/cameras/{cam['id']}", json={"name": f"CAM-{i}"}, headers=owner)
    admin = await harness.headers(world.users["admin"])
    page = (await harness.client.get("/api/v1/audit-logs?action=camera.update,camera.create&limit=2", headers=admin)).json()
    assert [x["action"] for x in page["items"]] == ["camera.update", "camera.update"] and page["next_cursor"]
    seen = [x["id"] for x in page["items"]]
    cursor = page["next_cursor"]
    while cursor:
        page = (await harness.client.get(f"/api/v1/audit-logs?action=camera.update,camera.create&limit=2&cursor={cursor}", headers=admin)).json()
        seen += [x["id"] for x in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == 4 and len(set(seen)) == 4
    by_store = (await harness.client.get(f"/api/v1/audit-logs?store_id={world.store_a}", headers=admin)).json()["items"]
    assert by_store and all(x["store_id"] == str(world.store_a) for x in by_store)
    me_id = (await harness.client.get("/api/v1/me", headers=owner)).json()["user"]["id"]
    mine = (await harness.client.get(f"/api/v1/audit-logs?user_id={me_id}&resource_type=camera", headers=admin)).json()["items"]
    assert len(mine) == 4 and all(x["user_email"] == world.users["owner"] for x in mine)
    item = mine[0]
    assert item["ip"] and item["user_agent"] is not None and isinstance(item["details"], dict)
    future = (await harness.client.get("/api/v1/audit-logs", params={"from": "2030-01-01T00:00:00Z", "to": "2030-02-01T00:00:00Z"}, headers=admin)).json()
    assert future["items"] == [] and future["next_cursor"] is None


# ------------------------------------------------------------------ retention
async def test_retention_bounds(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    current = (await harness.client.get("/api/v1/retention", headers=owner)).json()
    assert current == {"raw_video_days": 14, "event_clips_days": 90, "structured_events_days": 395, "analytics_days": 395, "audit_log_days": 730, "dataset_days": 365}
    for key, value in (("raw_video_days", 31), ("event_clips_days", 6), ("structured_events_days", 1096), ("audit_log_days", 89), ("dataset_days", 29)):
        r = await harness.client.put("/api/v1/retention", json={**current, key: value}, headers=owner)
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error", key
    r = await harness.client.put("/api/v1/retention", json={**current, "event_clips_days": 30}, headers=owner)
    assert r.status_code == 200 and r.json()["event_clips_days"] == 30
    admin = await harness.headers(world.users["admin"])
    assert (await harness.client.get("/api/v1/retention", headers=admin)).status_code == 200
    assert (await harness.client.put("/api/v1/retention", json=current, headers=admin)).status_code == 403


async def test_retention_purges_every_data_type(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    now = datetime.now(UTC)
    ancient, middle, fresh = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    msgs = []
    for eid, age in ((ancient, 500), (middle, 120), (fresh, 1)):
        t = now - timedelta(days=age)
        msgs.append(event_message(world.store_a, eid, "closed", device_id=device["device_id"], started_at=(t - timedelta(minutes=5)).isoformat(), triggered_at=t.isoformat(), ended_at=(t + timedelta(minutes=1)).isoformat()))
    r = await harness.client.post("/api/v1/edge/ingest", json={"messages": msgs}, headers={"Authorization": f"Bearer {token}"})
    assert r.json()["accepted"] == 3
    keys: dict[uuid.UUID, str] = {}
    async with harness.ctx.db.session() as s:
        for eid in (ancient, middle, fresh):
            key = f"events/{world.store_a}/x/{eid}/clip.mp4"
            await harness.ctx.storage.put(key, b"clip", "video/mp4")
            keys[eid] = key
            await s.execute(update(Event).where(Event.id == eid).values(clip_key=key, clip_status="ready"))
        s.add(IngestedMessage(msg_id=uuid.uuid4(), store_id=world.store_a, kind="metrics", received_at=now - timedelta(days=8)))
        s.add(LLMCache(key="k" * 64, alias="summary", response={}, expires_at=now - timedelta(minutes=1)))
        await harness.ctx.storage.put("exports/old.zip", b"zip", "application/zip")
        s.add(ExportFile(key="exports/old.zip", kind="event", created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1)))
        s.add(AuditLog(org_id=world.org_id, at=now - timedelta(days=800), action="clip.view", resource_type="event", details={}))
        s.add(DatasetItem(org_id=world.org_id, source="manual", store_id=world.store_a, label="x", created_at=now - timedelta(days=400), annotation={}))
        await s.commit()
    async with harness.ctx.db.engine.begin() as c:
        await c.execute(metric_rollups.insert(), [
            {"store_id": world.store_a, "ts": now - timedelta(days=500), "b15": 1, "bucket_seconds": 60, "metric": "entries", "sum": 1, "avg": 1, "min": 1, "max": 1, "last": 1, "samples": 60},
            {"store_id": world.store_a, "ts": now - timedelta(days=1), "b15": 2, "bucket_seconds": 60, "metric": "entries", "sum": 1, "avg": 1, "min": 1, "max": 1, "last": 1, "samples": 60},
        ])
    result = await run_retention(harness.ctx, now=now)
    org = result[str(world.org_id)]
    assert org["events"] == 1 and org["clips"] == 1 and org["audit_logs"] == 1 and org["dataset_items"] == 1 and org["analytics_rows"] == 1
    assert result["housekeeping"] == {"ingested_messages": 1, "llm_cache": 1, "ingest_failures": 0, "exports": 1}
    async with harness.ctx.db.session() as s:
        assert await s.get(Event, ancient) is None
        mid = await s.get(Event, middle)
        assert mid is not None and mid.clip_key is None and mid.clip_status == "none" and mid.media_expired_at is not None
        assert (await s.get(Event, fresh)).clip_key == keys[fresh]  # type: ignore[union-attr]
        assert (await s.get(RetentionSettings, world.org_id)).last_run_at is not None  # type: ignore[union-attr]
    assert not await harness.ctx.storage.exists(keys[ancient]) and not await harness.ctx.storage.exists(keys[middle])
    assert await harness.ctx.storage.exists(keys[fresh]) and not await harness.ctx.storage.exists("exports/old.zip")
    async with harness.ctx.db.engine.connect() as c:
        assert (await c.execute(select(func.count()).select_from(metric_rollups))).scalar_one() == 1
    # Expired media is not resurrected by a late duplicate "updated (clip ready)" message.
    late = event_message(world.store_a, middle, "updated", device_id=device["device_id"], clip_status="ready")
    await harness.client.post("/api/v1/edge/ingest", json={"messages": [late]}, headers={"Authorization": f"Bearer {token}"})
    async with harness.ctx.db.session() as s:
        assert (await s.get(Event, middle)).clip_status == "none"  # type: ignore[union-attr]


# ------------------------------------------------------------------ health
async def test_health_overview_and_cameras(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a)
    health = {
        "kind": "health", "store_id": str(world.store_a), "device_id": device["device_id"], "sent_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
        "device": {"version": "0.9.0", "outbox_depth": 12, "outbox_oldest_age_seconds": 30.0},
        "cameras": [{"camera_id": cam["id"], "status": "online", "input_fps": 25.0, "analysis_fps": 5.0, "width": 1280, "height": 720, "flags": [], "brightness": 120.0, "sharpness": 300.5, "drift_score": 0.05, "reconnects": 1}],
    }
    await harness.client.post("/api/v1/edge/ingest", json={"messages": [health, event_message(world.store_a, uuid.uuid4(), device_id=device["device_id"])]}, headers={"Authorization": f"Bearer {token}"})
    m = await harness.headers(world.users["manager_a"])
    ov = (await harness.client.get("/api/v1/health/overview", headers=m)).json()
    assert [s["store_name"] for s in ov["stores"]] == ["Store A"]
    row = ov["stores"][0]
    assert row["edge"]["status"] == "online" and row["edge"]["version"] == "0.9.0" and row["outbox_depth"] == 12 and row["outbox_oldest_age_seconds"] == 30.0
    assert row["cameras"] == {"total": 1, "online": 1, "degraded": 0, "offline": 0}
    assert ov["ingest_lag_seconds"] is not None and ov["ingest_lag_seconds"] >= 1.5
    assert ov["alert_latency_p95_ms"] is not None
    cams = (await harness.client.get("/api/v1/health/cameras", headers=m)).json()
    assert cams[0]["sharpness"] == 300.5 and cams[0]["reconnects"] == 1 and cams[0]["store_name"] == "Store A" and cams[0]["analysis_fps"] == 5.0
    owner = await harness.headers(world.users["owner"])
    assert len((await harness.client.get("/api/v1/health/overview", headers=owner)).json()["stores"]) == 2
    analyst = await harness.headers(world.users["analyst"])
    assert (await harness.client.get("/api/v1/health/overview", headers=analyst)).status_code == 403


async def test_stale_edge_job_marks_cameras_offline_once(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a)
    health = {"kind": "health", "store_id": str(world.store_a), "device_id": device["device_id"], "device": {"version": "1"}, "cameras": [{"camera_id": cam["id"], "status": "online"}]}
    await harness.client.post("/api/v1/edge/ingest", json={"messages": [health]}, headers={"Authorization": f"Bearer {token}"})
    assert await mark_stale_edges(harness.ctx) == 0  # fresh
    async with harness.ctx.db.session() as s:
        await s.execute(update(EdgeDevice).where(EdgeDevice.id == uuid.UUID(device["id"])).values(last_seen_at=datetime.now(UTC) - timedelta(seconds=120)))
        await s.commit()
    before = len(harness.bus.published)
    assert await mark_stale_edges(harness.ctx) == 1
    pushes = [json.loads(p.data) for p in harness.bus.published[before:]]
    assert pushes and pushes[0]["type"] == "camera_status" and pushes[0]["data"]["status"] == "offline"
    async with harness.ctx.db.session() as s:
        assert (await s.get(Camera, uuid.UUID(cam["id"]))).status == "offline"  # type: ignore[union-attr]
    assert await mark_stale_edges(harness.ctx) == 0  # already marked
    owner = await harness.headers(world.users["owner"])
    store = (await harness.client.get(f"/api/v1/stores/{world.store_a}", headers=owner)).json()
    assert store["edge_status"] == "offline"
    # The edge comes back: next message clears the offline mark.
    await harness.client.post("/api/v1/edge/ingest", json={"messages": [{**health, "msg_id": str(uuid.uuid4())}]}, headers={"Authorization": f"Bearer {token}"})
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}", headers=owner)).json()["status"] == "online"
    assert (await harness.client.get(f"/api/v1/stores/{world.store_a}", headers=owner)).json()["edge_status"] == "online"
