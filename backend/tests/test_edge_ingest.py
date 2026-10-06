"""Edge config (ETag/304), HTTP ingest, media upload, JetStream consumer semantics."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from cctv_contracts.config import EdgeConfig

from app.models import AlertDelivery, EdgeDevice, Event, IngestFailure, Notification, Rule
from app.services.analytics.sql_tables import metric_rollups
from app.workers.ingest_consumer import IngestConsumer

from .conftest import SQUARE, Harness, World, event_message, make_camera, make_device, make_zone
from .fakes import FakeJsMsg, wait_for


def _now(minutes: float = 0) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


async def _setup_store(h: Harness, world: World) -> dict[str, Any]:
    owner = await h.headers(world.users["owner"])
    floor = (await h.client.post(f"/api/v1/stores/{world.store_a}/floors", json={"name": "G", "width_m": 14, "height_m": 9}, headers=owner)).json()
    cam = await make_camera(h, world.store_a)
    disabled = await make_camera(h, world.store_a, name="OFF")
    await h.client.patch(f"/api/v1/cameras/{disabled['id']}", json={"enabled": False, "floor_id": floor["id"]}, headers=owner)
    bar = await make_zone(h, cam["id"], "Bar", "work", SQUARE, role="barista")
    await make_zone(h, disabled["id"], "Hidden", "queue", SQUARE)
    shift = (await h.client.post("/api/v1/shifts", json={"store_id": str(world.store_a), "name": "AM", "role": "barista", "zone_ids": [bar["id"]], "start": "07:00", "end": "15:00"}, headers=owner)).json()
    token, device = await make_device(h, world.store_a)
    return {"cam": cam, "bar": bar, "shift": shift, "token": token, "device": device, "floor": floor, "owner": owner}


async def test_edge_config_etag_and_content(harness: Harness, world: World) -> None:
    s = await _setup_store(harness, world)
    owner = s["owner"]
    await harness.client.post("/api/v1/rules", json={"name": "B only", "subject": "store", "metric": "occupancy_pct", "operator": ">", "threshold": 90, "store_id": str(world.store_b)}, headers=owner)
    await harness.client.post("/api/v1/rules", json={"name": "Org all", "subject": "store", "metric": "occupancy_pct", "operator": ">", "threshold": 95, "store_id": None}, headers=owner)
    auth = {"Authorization": f"Bearer {s['token']}"}
    r = await harness.client.get("/api/v1/edge/config", headers=auth)
    assert r.status_code == 200
    etag = r.headers["etag"]
    cfg = EdgeConfig.model_validate(r.json())
    assert etag == f'"{cfg.version}"' and cfg.compute_version() == cfg.version
    assert cfg.store.id == world.store_a and cfg.store.timezone == "Asia/Jakarta" and len(cfg.store.floors) == 1
    assert [c.name for c in cfg.cameras] == ["CAM-1"]
    assert cfg.cameras[0].stream_url == "rtsp://admin:secret@10.0.0.5/stream1"  # decrypted for the edge only
    assert [z.name for z in cfg.zones] == ["Bar"] and cfg.zones[0].role == "barista"
    assert [str(sh.id) for sh in cfg.shifts] == [s["shift"]["id"]]
    names = {r.name for r in cfg.rules}
    assert "Org all" in names and "B only" not in names
    assert "Penggunaan ponsel > 3 menit" not in names  # world rules use English names
    assert all(r.enabled for r in cfg.rules)
    r304 = await harness.client.get("/api/v1/edge/config", headers={**auth, "If-None-Match": etag})
    assert r304.status_code == 304 and r304.headers["etag"] == etag
    await harness.client.patch(f"/api/v1/zones/{s['bar']['id']}", json={"points": [[0.1, 0.1], [0.7, 0.1], [0.7, 0.7], [0.1, 0.7]]}, headers=owner)
    r2 = await harness.client.get("/api/v1/edge/config", headers={**auth, "If-None-Match": etag})
    assert r2.status_code == 200 and r2.headers["etag"] != etag
    assert EdgeConfig.model_validate(r2.json()).zones[0].version == 2


async def test_config_changed_after_writes(harness: Harness, world: World) -> None:
    seen = harness.bus.edge_ok(world.store_a)
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    await make_zone(harness, cam["id"], "Q", "queue", SQUARE)
    assert await wait_for(lambda: any(c.type == "config_changed" for c in seen))
    n = len(seen)
    await harness.client.patch(f"/api/v1/stores/{world.store_a}", json={"capacity": 55}, headers=owner)
    assert await wait_for(lambda: len(seen) > n)
    # Debounced: a burst of writes yields one notification.
    harness.ctx.settings.config_changed_debounce_seconds = 5.0  # type: ignore[misc]
    before = len([c for c in seen if c.type == "config_changed"])
    for cap in (60, 61, 62):
        await harness.client.patch(f"/api/v1/stores/{world.store_a}", json={"capacity": cap}, headers=owner)
    assert len([c for c in seen if c.type == "config_changed"]) == before  # still waiting
    await harness.ctx.config_notifier.flush()
    assert len([c for c in seen if c.type == "config_changed"]) == before + 1


async def test_invalid_tokens(harness: Harness, world: World) -> None:
    for header in ({}, {"Authorization": "Bearer cctv_edge_deadbeef_nope-not-valid"}, {"Authorization": "Bearer junk"}):
        r = await harness.client.get("/api/v1/edge/config", headers=header)
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated"
    # A user's JWT is not an edge token.
    owner = await harness.headers(world.users["owner"])
    assert (await harness.client.post("/api/v1/edge/ingest", json={"messages": []}, headers=owner)).status_code == 401


async def _ingest(h: Harness, token: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    r = await h.client.post("/api/v1/edge/ingest", json={"messages": messages}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


def _metrics(store_id: Any, n: int = 1, msg_id: str | None = None) -> dict[str, Any]:
    ts = datetime.now(UTC).replace(second=0, microsecond=0)
    return {
        "kind": "metrics", "msg_id": msg_id or str(uuid.uuid4()), "store_id": str(store_id), "device_id": "edge-x", "bucket_seconds": 60,
        "points": [{"ts": (ts - timedelta(minutes=i)).isoformat(), "metric": "entries", "sum": 3, "avg": 3, "max": 3, "last": 3, "samples": 60} for i in range(n)],
    }


async def _rollup_count(h: Harness) -> int:
    async with h.ctx.db.engine.connect() as c:
        return int((await c.execute(select(func.count()).select_from(metric_rollups))).scalar_one())


async def test_msg_id_dedupe_and_poison_item(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    m = _metrics(world.store_a, n=3)
    res = await _ingest(harness, token, [m, {"kind": "metrics", "store_id": "not-a-uuid"}, _metrics(world.store_b)])
    assert res["accepted"] == 1 and res["duplicates"] == 0
    assert [x["index"] for x in res["rejected"]] == [1, 2]
    assert "store" in res["rejected"][1]["error"]
    assert await _rollup_count(harness) == 3
    res = await _ingest(harness, token, [m])
    assert res == {"accepted": 0, "duplicates": 1, "rejected": []}
    assert await _rollup_count(harness) == 3
    async with harness.ctx.db.session() as s:
        failures = (await s.execute(select(IngestFailure))).scalars().all()
        assert len(failures) == 2 and all(f.transport == "http" for f in failures)


async def test_batch_limits(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    auth = {"Authorization": f"Bearer {token}"}
    r = await harness.client.post("/api/v1/edge/ingest", json={"messages": [{}] * 501}, headers=auth)
    assert r.status_code == 413
    r = await harness.client.post("/api/v1/edge/ingest", content=b"not json", headers={**auth, "Content-Type": "application/json"})
    assert r.status_code == 400
    r = await harness.client.post("/api/v1/edge/ingest", json={"nope": 1}, headers=auth)
    assert r.status_code == 422


async def test_event_upsert_ordering(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    eid = uuid.uuid4()
    started, triggered, ended = _now(-10), _now(-7), _now(-1)
    closed = event_message(world.store_a, eid, "closed", started_at=started, triggered_at=triggered, ended_at=ended, duration_seconds=540, peak_value=None)
    assert (await _ingest(harness, token, [closed]))["accepted"] == 1
    late_open = event_message(world.store_a, eid, "opened", started_at=started, triggered_at=triggered, confidence=0.5, track_id="bar:99")
    res = await _ingest(harness, token, [late_open])
    late_update = event_message(world.store_a, eid, "updated", started_at=started, triggered_at=triggered, clip_status="ready", snapshot_status="pending")
    await _ingest(harness, token, [late_update])
    async with harness.ctx.db.session() as s:
        ev = await s.get(Event, eid)
        assert ev is not None
        assert ev.last_action == "closed" and ev.ended_at is not None and ev.duration_seconds == 540
        assert ev.confidence == 0.9 and ev.track_id == "bar:7"  # late opened did not overwrite
        assert ev.edge_clip_status == "ready" and ev.clip_status == "pending"  # ready on edge, not uploaded yet
    assert res["accepted"] == 0 and res["duplicates"] == 1
    # Exact duplicate of the closed message is a no-op.
    assert (await _ingest(harness, token, [closed]))["duplicates"] == 1
    # Media status never regresses.
    await _ingest(harness, token, [event_message(world.store_a, eid, "closed", started_at=started, triggered_at=triggered, ended_at=ended, clip_status="pending")])
    async with harness.ctx.db.session() as s:
        ev = await s.get(Event, eid)
        assert ev is not None and ev.edge_clip_status == "ready"
        deliveries = (await s.execute(select(AlertDelivery).where(AlertDelivery.event_id == eid))).scalars().all()
        assert {d.kind for d in deliveries} == {"opened"}  # created once, on first sight


async def test_event_first_sight_creates_alerts_and_notifications(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    async with harness.ctx.db.session() as s:
        rule = (await s.execute(select(Rule).where(Rule.store_id == world.store_a, Rule.template == "employee_phone_use"))).scalar_one()
    eid = uuid.uuid4()
    msg = event_message(world.store_a, eid, rule_id=str(rule.id), rule_version=1)
    await _ingest(harness, token, [msg])
    async with harness.ctx.db.session() as s:
        deliveries = {d.channel: d for d in (await s.execute(select(AlertDelivery).where(AlertDelivery.event_id == eid))).scalars()}
        assert deliveries["in_app"].status == "sent" and deliveries["in_app"].latency_ms is not None
        assert deliveries["telegram"].status == "skipped" and "not configured" in (deliveries["telegram"].last_error or "")
        recipients = {n.user_id for n in (await s.execute(select(Notification).where(Notification.event_id == eid))).scalars()}
        from app.models import User

        emails = {u.email for u in (await s.execute(select(User).where(User.id.in_(recipients)))).scalars()}
    assert emails == {world.users[k] for k in ("owner", "area", "manager_a", "analyst", "admin")}
    published = [json.loads(p.data) for p in harness.bus.published if p.subject == "cctv.app.events"]
    kinds = {p["type"] for p in published}
    assert {"event", "notification"} <= kinds
    ev_msg = next(p for p in published if p["type"] == "event")
    assert ev_msg["data_by_locale"]["en"]["title"].startswith("Using phone") and ev_msg["data_by_locale"]["id"]["title"].startswith("Menggunakan ponsel")


async def test_unknown_rule_gets_in_app_only(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    eid = uuid.uuid4()
    await _ingest(harness, token, [event_message(world.store_a, eid, rule_id=str(uuid.uuid4()))])
    async with harness.ctx.db.session() as s:
        channels = [d.channel for d in (await s.execute(select(AlertDelivery).where(AlertDelivery.event_id == eid))).scalars()]
    assert channels == ["in_app"]


async def test_media_upload_before_event_message(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    eid = uuid.uuid4()
    msg = event_message(world.store_a, eid, "updated", clip_status="ready", snapshot_status="ready")
    jpeg = b"\xff\xd8\xff\xe0fakejpeg"
    files = {"clip": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 1000, "video/mp4"), "snapshot": ("s.jpg", jpeg, "image/jpeg")}
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, files=files, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert r.json() == {"clip_status": "ready", "snapshot_status": "ready"}
    await _ingest(harness, token, [event_message(world.store_a, eid, "opened")])
    async with harness.ctx.db.session() as s:
        ev = await s.get(Event, eid)
        assert ev is not None and ev.clip_status == "ready" and ev.snapshot_status == "ready" and ev.last_action == "updated"
        assert await harness.ctx.storage.get(ev.snapshot_key) == jpeg  # type: ignore[arg-type]
    # Another store's device cannot upload media for this store's event.
    token_b, _ = await make_device(harness, world.store_b)
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, headers={"Authorization": f"Bearer {token_b}"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "store_forbidden"
    bad_id = event_message(world.store_a, uuid.uuid4(), "opened")
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(bad_id)}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, files={"snapshot": ("s.jpg", b"PNGNOTJPEG", "image/jpeg")}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400


async def test_media_upload_storage_failure_marks_failed(harness: Harness, world: World) -> None:
    from app.services.storage import StorageError

    token, _ = await make_device(harness, world.store_a)
    eid = uuid.uuid4()
    msg = event_message(world.store_a, eid, "updated", clip_status="ready")
    original = harness.ctx.storage.put

    async def broken(key: str, data: bytes, content_type: str) -> None:
        raise StorageError("s3 down")

    harness.ctx.storage.put = broken  # type: ignore[method-assign]
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, files={"clip": ("c.mp4", b"1234", "video/mp4")}, headers={"Authorization": f"Bearer {token}"})
    assert r.json()["clip_status"] == "failed"
    # A later "ready" event message keeps it failed until a successful re-upload.
    await _ingest(harness, token, [event_message(world.store_a, eid, "closed", clip_status="ready")])
    async with harness.ctx.db.session() as s:
        assert (await s.get(Event, eid)).clip_status == "failed"  # type: ignore[union-attr]
    harness.ctx.storage.put = original  # type: ignore[method-assign]
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps(msg)}, files={"clip": ("c.mp4", b"1234", "video/mp4")}, headers={"Authorization": f"Bearer {token}"})
    assert r.json()["clip_status"] == "ready"


async def test_health_message_updates_cameras_and_pushes(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a)
    health = {
        "kind": "health", "store_id": str(world.store_a), "device_id": device["device_id"],
        "device": {"version": "1.2.3", "config_version": "abc", "outbox_depth": 4, "outbox_oldest_age_seconds": 12.5},
        "cameras": [{"camera_id": cam["id"], "status": "degraded", "input_fps": 24.0, "analysis_fps": 4.8, "width": 1920, "height": 1080, "codec": "h264", "last_frame_at": _now(), "flags": ["low_light"], "brightness": 30.0, "reconnects": 2}],
    }
    assert (await _ingest(harness, token, [health]))["accepted"] == 1
    owner = await harness.headers(world.users["owner"])
    c = (await harness.client.get(f"/api/v1/cameras/{cam['id']}", headers=owner)).json()
    assert c["status"] == "degraded" and c["health_flags"] == ["low_light"] and c["width"] == 1920 and c["analysis_fps_actual"] == 4.8
    devs = (await harness.client.get(f"/api/v1/stores/{world.store_a}/edge-devices", headers=owner)).json()
    assert devs[0]["version"] == "1.2.3" and devs[0]["status"] == "online" and devs[0]["health"]["outbox_depth"] == 4
    pushes = [json.loads(p.data) for p in harness.bus.published if p.subject == "cctv.app.events"]
    status = [p for p in pushes if p["type"] == "camera_status"]
    assert status and status[-1]["data"]["status"] == "degraded" and status[-1]["data"]["health_flags"] == ["low_light"]
    # A stale (older) health message does not overwrite newer state.
    old = {**health, "msg_id": str(uuid.uuid4()), "sent_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(), "cameras": [{**health["cameras"][0], "status": "offline"}]}
    await _ingest(harness, token, [old])
    assert (await harness.client.get(f"/api/v1/cameras/{cam['id']}", headers=owner)).json()["status"] == "degraded"


async def test_live_state_and_positions(harness: Harness, world: World) -> None:
    token, device = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a)
    queue = await make_zone(harness, cam["id"], "Queue", "queue", SQUARE, capacity=10)
    live = {
        "kind": "live_state", "store_id": str(world.store_a), "device_id": device["device_id"], "ts": _now(), "occupancy": 17, "peak_today": 25,
        "entries_today": 120, "exits_today": 103, "employees_present": 3, "customers_present": 14,
        "zones": [{"zone_id": queue["id"], "occupancy": 5, "customers": 5, "queue_length": 5, "queue_wait_seconds": 150.0}],
    }
    positions = {"kind": "positions", "store_id": str(world.store_a), "device_id": device["device_id"], "ts": _now(), "positions": []}
    res = await _ingest(harness, token, [live, positions])
    assert res["accepted"] == 2
    owner = await harness.headers(world.users["owner"])
    dash = (await harness.client.get(f"/api/v1/stores/{world.store_a}/dashboard", headers=owner)).json()
    assert dash["occupancy"]["current"] == 17 and dash["occupancy"]["pct"] == 42.5 and dash["entries_today"] == 120
    assert dash["queues"] == [{"zone_id": queue["id"], "zone_name": "Queue", "length": 5, "wait_seconds": 150.0}]
    assert dash["edge_online"] is True
    subjects = [p.subject for p in harness.bus.published]
    assert f"cctv.state.{world.store_a}.positions" in subjects and f"cctv.state.{world.store_a}.live_state" in subjects


# ------------------------------------------------------------------ JetStream consumer
async def test_consumer_accept_duplicate_and_poison(harness: Harness, world: World) -> None:
    _, device = await make_device(harness, world.store_a)
    consumer = IngestConsumer(harness.ctx)
    m = _metrics(world.store_a)
    m["device_id"] = device["device_id"]
    subject = f"cctv.ingest.{world.store_a}.metrics"
    msg = FakeJsMsg(subject, json.dumps(m).encode())
    assert await consumer.handle(msg) == "accepted" and msg.acked
    msg2 = FakeJsMsg(subject, json.dumps(m).encode())
    assert await consumer.handle(msg2) == "duplicate" and msg2.acked
    # Subject store must match payload store.
    wrong = FakeJsMsg(f"cctv.ingest.{world.store_b}.metrics", json.dumps(_metrics(world.store_a)).encode())
    assert await consumer.handle(wrong) == "poison" and wrong.acked
    garbage = FakeJsMsg(subject, b"{not json")
    assert await consumer.handle(garbage) == "poison" and garbage.acked
    kind_mismatch = FakeJsMsg(f"cctv.ingest.{world.store_a}.visits", json.dumps(_metrics(world.store_a)).encode())
    assert await consumer.handle(kind_mismatch) == "poison"
    async with harness.ctx.db.session() as s:
        failures = (await s.execute(select(IngestFailure).where(IngestFailure.transport == "nats"))).scalars().all()
    assert len(failures) == 3


async def test_consumer_device_resolution(harness: Harness, world: World) -> None:
    consumer = IngestConsumer(harness.ctx)
    subject = f"cctv.ingest.{world.store_a}.metrics"
    # No device registered for the store -> rejected.
    assert await consumer.handle(FakeJsMsg(subject, json.dumps(_metrics(world.store_a)).encode())) == "poison"
    _, device = await make_device(harness, world.store_a)
    m = _metrics(world.store_a)
    m["device_id"] = "my-hostname"
    assert await consumer.handle(FakeJsMsg(subject, json.dumps(m).encode())) == "accepted"
    async with harness.ctx.db.session() as s:
        dev = (await s.execute(select(EdgeDevice).where(EdgeDevice.id == uuid.UUID(device["id"])))).scalar_one()
        assert dev.reported_device_id == "my-hostname" and dev.last_seen_at is not None
    await make_device(harness, world.store_a, name="second")
    other = _metrics(world.store_a)
    other["device_id"] = "unknown-box"
    assert await consumer.handle(FakeJsMsg(subject, json.dumps(other).encode())) == "poison"
    ok = _metrics(world.store_a)
    ok["device_id"] = device["device_id"]
    assert await consumer.handle(FakeJsMsg(subject, json.dumps(ok).encode())) == "accepted"


async def test_consumer_transient_failure_naks_then_dead_letters(harness: Harness, world: World) -> None:
    _, device = await make_device(harness, world.store_a)
    consumer = IngestConsumer(harness.ctx)
    calls = {"n": 0}

    async def boom(*a: Any, **k: Any) -> str:
        calls["n"] += 1
        raise RuntimeError("database is down")

    consumer.service.process = boom  # type: ignore[method-assign]
    m = _metrics(world.store_a)
    m["device_id"] = device["device_id"]
    subject = f"cctv.ingest.{world.store_a}.metrics"
    first = FakeJsMsg(subject, json.dumps(m).encode(), num_delivered=1)
    assert await consumer.handle(first) == "retry" and first.naked == 1 and not first.acked
    third = FakeJsMsg(subject, json.dumps(m).encode(), num_delivered=3)
    assert await consumer.handle(third) == "retry" and third.naked == 5
    last = FakeJsMsg(subject, json.dumps(m).encode(), num_delivered=harness.ctx.settings.worker_ingest_max_deliver)
    assert await consumer.handle(last) == "poison" and last.acked
    async with harness.ctx.db.session() as s:
        failure = (await s.execute(select(IngestFailure))).scalars().one()
        assert "database is down" in failure.error and failure.deliveries == harness.ctx.settings.worker_ingest_max_deliver


async def test_consumer_event_and_analytics_kinds(harness: Harness, world: World) -> None:
    _, device = await make_device(harness, world.store_a)
    cam = await make_camera(harness, world.store_a)
    zone = await make_zone(harness, cam["id"], "Seats", "seating", SQUARE)
    consumer = IngestConsumer(harness.ctx)
    base = {"store_id": str(world.store_a), "device_id": device["device_id"]}
    now = datetime.now(UTC)
    msgs = {
        "event": event_message(world.store_a, uuid.uuid4(), device_id=device["device_id"]),
        "visits": {**base, "kind": "visits", "visits": [{"zone_id": zone["id"], "zone_version": 1, "camera_id": cam["id"], "track_id": "c:1", "role": "customer", "entered_at": (now - timedelta(minutes=5)).isoformat(), "exited_at": now.isoformat(), "duration_seconds": 300}]},
        "segments": {**base, "kind": "segments", "segments": [{"track_id": "e:1", "camera_id": cam["id"], "role": "employee", "state": "using_phone", "started_at": (now - timedelta(minutes=3)).isoformat(), "ended_at": now.isoformat()}]},
        "crossings": {**base, "kind": "crossings", "crossings": [{"line_id": zone["id"], "zone_version": 1, "camera_id": cam["id"], "direction": "in", "ts": now.isoformat(), "track_id": "c:1", "role": "customer"}]},
        "heatmap": {**base, "kind": "heatmap", "grids": [{"bucket_start": now.isoformat(), "space": "image", "camera_id": cam["id"], "cell_size": 0.1, "grid_w": 10, "grid_h": 10, "role": "customer", "cells": [{"ix": 1, "iy": 2, "value": 30.0, "speed_sum": 6.0}]}]},
        "tables": {**base, "kind": "tables", "sessions": [{"zone_id": zone["id"], "zone_version": 1, "camera_id": cam["id"], "occupied_at": (now - timedelta(minutes=30)).isoformat(), "vacated_at": now.isoformat(), "duration_seconds": 1800, "max_people": 2}]},
    }
    for kind, m in msgs.items():
        assert await consumer.handle(FakeJsMsg(f"cctv.ingest.{world.store_a}.{kind}", json.dumps(m).encode())) == "accepted", kind
    owner = await harness.headers(world.users["owner"])
    frm, to = (now - timedelta(hours=1)).isoformat(), (now + timedelta(minutes=1)).isoformat()
    heat = (await harness.client.get("/api/v1/analytics/heatmap", params={"camera_id": cam["id"], "from": frm, "to": to}, headers=owner)).json()
    assert heat["space"] == "image" and heat["cells"] == [{"ix": 1, "iy": 2, "value": 30.0, "avg_speed": 0.2}]
    dwell = (await harness.client.get("/api/v1/analytics/dwell", params={"store_id": str(world.store_a), "from": frm, "to": to}, headers=owner)).json()
    assert dwell["zones"][0]["visits"] == 1 and dwell["zones"][0]["median_seconds"] == 300.0
