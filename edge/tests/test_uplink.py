from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from cctv_contracts.config import EdgeConfig
from cctv_contracts.enums import MediaStatus
from cctv_contracts.messages import (
    EventMessage,
    HealthMessage,
    HeatmapMessage,
    LiveStateMessage,
    MetricsMessage,
    parse_message,
)

from edge_agent.config_sync import ConfigSync
from edge_agent.demo_config import build_demo_config
from edge_agent.outbox.forwarder import Forwarder
from edge_agent.outbox.store import BACKOFF_CAP, MediaFile, Outbox, backoff_delay
from edge_agent.outbox.transport import DeliveryStatus, HttpTransport, NullTransport
from edge_agent.sink import OutboxSink

STORE = uuid.uuid4()


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def event(event_id: uuid.UUID | None = None, action: str = "opened", **kw) -> EventMessage:
    ev = {
        "event_id": str(event_id or uuid.uuid4()),
        "action": action,
        "type": "phone_use",
        "severity": "medium",
        "subject": "employee",
        "started_at": "2026-10-05T03:00:00Z",
        "triggered_at": "2026-10-05T03:03:00Z",
    }
    if action == "closed":
        ev["ended_at"] = "2026-10-05T03:05:00Z"
    ev.update(kw)
    return EventMessage(store_id=STORE, device_id="edge-1", event=ev)


def health() -> HealthMessage:
    return HealthMessage(store_id=STORE, device_id="edge-1", device={"version": "0.1.0"})


def metrics() -> MetricsMessage:
    return MetricsMessage(store_id=STORE, device_id="edge-1")


def heatmap() -> HeatmapMessage:
    return HeatmapMessage(store_id=STORE, device_id="edge-1")


# ---------------------------------------------------------------------------------- outbox


def test_outbox_persists_across_reopen_and_dedupes_msg_id(tmp_path: Path):
    ob = Outbox(tmp_path / "outbox.db")
    m = health()
    assert ob.put(m, "s.health") and ob.put(m, "s.health")  # same msg_id: INSERT OR IGNORE
    ob.put(metrics(), "s.metrics")
    ob.close()
    ob2 = Outbox(tmp_path / "outbox.db")
    assert ob2.depth() == 2
    batch = ob2.next_batch(10)
    assert [i.kind for i in batch] == ["health", "metrics"]
    assert parse_message(batch[0].payload).msg_id == m.msg_id


def test_outbox_orders_by_priority_and_preserves_event_order(tmp_path: Path):
    clock = FakeClock()
    ob = Outbox(tmp_path / "o.db", clock=clock)
    eid = uuid.uuid4()
    ob.put(heatmap(), "h")
    ob.put(metrics(), "m")
    ob.put(event(eid, "opened"), "e")
    ob.put(health(), "hl")
    ob.put(event(eid, "updated"), "e")
    ob.put(event(eid, "closed"), "e")
    batch = ob.next_batch(10)
    # Only the first message of the event is due; later ones wait for it (ordering key).
    assert [i.kind for i in batch] == ["event", "health", "metrics", "heatmap"]
    first = batch[0]
    ob.nack([first.id], "boom")
    later = ob.next_batch(10)
    assert all(i.kind != "event" for i in later)  # opened is backing off: updated/closed held back
    ob.ack([first.id])
    nxt = ob.next_batch(10)
    actions = [json.loads(i.payload)["event"]["action"] for i in nxt if i.kind == "event"]
    assert actions == ["updated"]


def test_backoff_grows_with_jitter_and_is_capped(tmp_path: Path):
    import random

    rng = random.Random(1)
    delays = [backoff_delay(n, rng) for n in range(1, 15)]
    assert 0.8 <= delays[0] <= 1.2 and 1.6 <= delays[1] <= 2.4
    assert max(delays) <= BACKOFF_CAP and delays[-1] >= 0.8 * BACKOFF_CAP
    clock = FakeClock()
    ob = Outbox(tmp_path / "o.db", clock=clock)
    ob.put(health(), "h")
    item = ob.next_batch(1)[0]
    ob.nack([item.id], "x")
    assert ob.next_batch(1) == []
    clock.t += 2.5
    assert len(ob.next_batch(1)) == 1


def test_ephemeral_kinds_are_refused(tmp_path: Path):
    ob = Outbox(tmp_path / "o.db")
    msg = LiveStateMessage(store_id=STORE, device_id="d", ts=datetime.now(UTC))
    with pytest.raises(ValueError):
        ob.put(msg, "x")


def test_retention_drops_low_priority_first_and_counts(tmp_path: Path):
    clock = FakeClock()
    ob = Outbox(tmp_path / "o.db", clock=clock, max_hours=1.0)
    for _ in range(5):
        ob.put(event(), "e")
    ob.configure(max_hours=1.0, max_mb=(ob.total_bytes() + 600) / (1024 * 1024))  # room for the events only
    for _ in range(20):
        ob.put(heatmap(), "h")
        ob.put(metrics(), "m")
    dropped = ob.enforce_retention()
    kinds = ob.depth_by_kind()
    assert dropped > 0 and kinds.get("event") == 5 and kinds.get("heatmap", 0) == 0
    assert ob.dropped == dropped
    ob.close()
    assert Outbox(tmp_path / "o.db").dropped == dropped  # persisted counter


def test_retention_by_age_keeps_events(tmp_path: Path):
    clock = FakeClock()
    ob = Outbox(tmp_path / "o.db", clock=clock, max_hours=1.0)
    ob.put(event(), "e")
    ob.put(metrics(), "m")
    clock.t += 2 * 3600
    ob.enforce_retention()
    assert ob.depth_by_kind() == {"event": 1}


def test_corrupt_database_is_recreated(tmp_path: Path):
    path = tmp_path / "outbox.db"
    path.write_bytes(b"this is not sqlite" * 100)
    ob = Outbox(path)
    assert ob.depth() == 0 and ob.put(health(), "h")
    assert list(tmp_path.glob("outbox.db.corrupt-*"))


def test_patch_event_media_rewrites_queued_messages(tmp_path: Path):
    ob = Outbox(tmp_path / "o.db")
    eid = uuid.uuid4()
    ob.put(event(eid, "opened"), "e")
    ob.put(event(eid, "updated", clip_status="ready"), "e")
    assert ob.patch_event_media(str(eid), {"clip_status": "failed"}, "upload rejected") == 2
    payloads = [json.loads(i.payload) for i in ob.next_batch(10)]
    assert payloads[0]["event"]["clip_status"] == "failed"
    assert payloads[0]["event"]["attributes"]["media_error"] == "upload rejected"


# ---------------------------------------------------------------------------------- HTTP transport + forwarder


def _http(handler) -> HttpTransport:
    return HttpTransport("http://backend", "tok", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_http_ingest_success_duplicates_and_rejections(tmp_path: Path):
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/v1/edge/ingest" and req.headers["Authorization"] == "Bearer tok"
        body = json.loads(req.content)
        seen.append(body)
        return httpx.Response(200, json={"accepted": len(body["messages"]) - 1, "duplicates": 0, "rejected": [{"index": 1, "error": "bad"}]})

    ob = Outbox(tmp_path / "o.db")
    for _ in range(3):
        ob.put(metrics(), "m")
    fw = Forwarder(ob, _http(handler), store_id=str(STORE))
    assert await fw.step() == 3
    assert ob.depth() == 0 and ob.dropped == 1  # the rejected message is poison
    assert len(seen[0]["messages"]) == 3
    for m in seen[0]["messages"]:
        parse_message(m)


async def test_http_4xx_isolates_poison_and_never_retries_forever(tmp_path: Path):
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        msgs = json.loads(req.content)["messages"]
        if any(m["kind"] == "heatmap" for m in msgs):
            return httpx.Response(422, json={"error": {"code": "validation_error", "message": "no"}})
        return httpx.Response(200, json={"accepted": len(msgs)})

    ob = Outbox(tmp_path / "o.db")
    ob.put(metrics(), "m")
    ob.put(heatmap(), "h")
    fw = Forwarder(ob, _http(handler), store_id=str(STORE))
    await fw.step()
    assert ob.depth() == 0 and ob.dropped == 1 and fw.sent["metrics"] == 1


async def test_http_5xx_and_network_errors_retry_with_backoff(tmp_path: Path):
    clock = FakeClock()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    ob = Outbox(tmp_path / "o.db", clock=clock)
    ob.put(metrics(), "m")
    fw = Forwarder(ob, _http(handler), store_id=str(STORE), clock=clock)
    await fw.step()
    assert ob.depth() == 1 and not fw.online
    assert ob.next_batch(10, now=clock.t) == []  # backing off

    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    fw2 = Forwarder(ob, _http(boom), store_id=str(STORE), clock=clock)
    clock.t += 10
    await fw2.step()
    assert ob.depth() == 1 and not fw2.transport.connected


async def test_http_401_pauses_and_surfaces_auth_error(tmp_path: Path):
    clock = FakeClock()
    ob = Outbox(tmp_path / "o.db", clock=clock)
    ob.put(metrics(), "m")
    fw = Forwarder(ob, _http(lambda r: httpx.Response(401)), store_id=str(STORE), clock=clock)
    await fw.step()
    assert fw.auth_error and ob.depth() == 1
    clock.t += 5
    assert await fw.step() == 0  # paused


async def test_ephemeral_bypasses_outbox_and_is_dropped_offline(tmp_path: Path):
    got: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        got.append(json.loads(req.content))
        return httpx.Response(200, json={"accepted": 1})

    ob = Outbox(tmp_path / "o.db")
    fw = Forwarder(ob, _http(handler), store_id=str(STORE))
    msg = LiveStateMessage(store_id=STORE, device_id="d", ts=datetime.now(UTC))
    assert await fw.publish_ephemeral(msg)
    assert got[0]["messages"][0]["kind"] == "live_state" and ob.depth() == 0
    offline = Forwarder(ob, NullTransport(), store_id=str(STORE))
    assert not await offline.publish_ephemeral(msg) and offline.dropped_ephemeral == 1
    with pytest.raises(ValueError):
        await fw.publish_ephemeral(metrics())


async def test_sink_routes_durable_and_ephemeral(tmp_path: Path):
    ob = Outbox(tmp_path / "o.db")
    eph: list = []
    sink = OutboxSink(ob, str(STORE), ephemeral=eph.append)
    sink.emit(metrics())
    sink.emit(LiveStateMessage(store_id=STORE, device_id="d", ts=datetime.now(UTC)))
    assert ob.depth() == 1 and len(eph) == 1
    assert ob.next_batch(1)[0].subject == f"cctv.ingest.{STORE}.metrics"


async def test_media_upload_flow(tmp_path: Path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 100)
    snap = tmp_path / "snapshot.jpg"
    snap.write_bytes(b"\xff\xd8\xff" + b"1" * 50)
    received: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/media"):
            body = req.content
            received["path"] = req.url.path
            received["has_event"] = b'name="event"' in body and b'"kind":"event"' in body
            received["has_clip"] = b'name="clip"; filename="clip.mp4"' in body and b"video/mp4" in body
            received["has_snapshot"] = b'name="snapshot"' in body and b"image/jpeg" in body
            return httpx.Response(200, json={"clip_status": "ready", "snapshot_status": "ready"})
        return httpx.Response(200, json={"accepted": len(json.loads(req.content)["messages"])})

    ob = Outbox(tmp_path / "o.db")
    eid = uuid.uuid4()
    ob.put(event(eid, "opened"), "e")
    upd = event(eid, "updated", clip_status="ready", snapshot_status="ready")
    ob.put_media(upd, [MediaFile("clip", str(clip), "video/mp4"), MediaFile("snapshot", str(snap), "image/jpeg")])
    ob.put(upd, "e")
    fw = Forwarder(ob, _http(handler), store_id=str(STORE))
    for _ in range(4):
        await fw.step()
    assert received["path"] == f"/api/v1/edge/events/{eid}/media"
    assert received["has_event"] and received["has_clip"] and received["has_snapshot"]
    assert ob.depth() == 0 and not clip.exists() and not snap.exists()  # uploaded media is removed locally


async def test_media_413_reencodes_once_then_fails_and_patches_event(tmp_path: Path):
    import cv2
    import numpy as np

    snap = tmp_path / "snapshot.jpg"
    cv2.imwrite(str(snap), (np.random.default_rng(0).random((120, 160, 3)) * 255).astype("uint8"))
    attempts = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/media"):
            attempts["n"] += 1
            return httpx.Response(413)
        return httpx.Response(200, json={"accepted": len(json.loads(req.content)["messages"])})

    ob = Outbox(tmp_path / "o.db")
    eid = uuid.uuid4()
    upd = event(eid, "updated", snapshot_status="ready")
    ob.put_media(upd, [MediaFile("snapshot", str(snap), "image/jpeg")])
    ob.put(event(eid, "closed", snapshot_status="ready"), "e")
    sent: list[dict] = []
    transport = _http(lambda r: (sent.append(json.loads(r.content)) or httpx.Response(200, json={"accepted": 1})) if not r.url.path.endswith("/media") else handler(r))
    fw = Forwarder(ob, transport, store_id=str(STORE))
    for _ in range(3):
        await fw.step()
    assert attempts["n"] == 2  # original + one smaller re-encode
    assert ob.depth() == 0
    closed = sent[-1]["messages"][0]["event"]
    assert closed["action"] == "closed" and closed["snapshot_status"] == MediaStatus.FAILED.value
    assert "media_error" in closed["attributes"]


async def test_null_transport_keeps_everything(tmp_path: Path):
    ob = Outbox(tmp_path / "o.db")
    ob.put(metrics(), "m")
    t = NullTransport()
    res = await t.publish(ob.next_batch(5))
    assert res[0].status is DeliveryStatus.RETRY and not t.connected


# ---------------------------------------------------------------------------------- config sync


def _cfg() -> EdgeConfig:
    return build_demo_config("kemang", analysis_fps=2.0)


async def test_config_sync_200_writes_cache_and_304_is_noop(tmp_path: Path):
    cfg = _cfg()
    seen_headers: list[httpx.Headers] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.append(req.headers)
        if req.headers.get("If-None-Match") == f'"{cfg.version}"':
            return httpx.Response(304)
        return httpx.Response(200, content=cfg.model_dump_json(), headers={"ETag": f'"{cfg.version}"'})

    applied: list[EdgeConfig] = []
    sync = ConfigSync(backend_url="http://b", token="tok", data_dir=tmp_path, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), on_config=applied.append)
    assert await sync.poll_once() is True
    assert (tmp_path / "config_cache.json").exists() and applied[0].version == cfg.version
    assert seen_headers[0]["Authorization"] == "Bearer tok"
    assert await sync.poll_once() is False and len(applied) == 1
    assert seen_headers[1]["If-None-Match"] == f'"{cfg.version}"'


async def test_config_sync_invalid_keeps_old_and_reports(tmp_path: Path):
    cfg = _cfg()
    bad = json.loads(cfg.model_dump_json())
    bad["zones"][0]["camera_id"] = str(uuid.uuid4())  # dangling reference
    responses = [httpx.Response(200, content=cfg.model_dump_json()), httpx.Response(200, json=bad), httpx.Response(200, content=b"not json")]

    sync = ConfigSync(backend_url="http://b", token="t", data_dir=tmp_path, client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: responses.pop(0))))
    assert await sync.poll_once()
    assert not await sync.poll_once()
    assert sync.current is not None and sync.current.version == cfg.version
    assert sync.config_error and "invalid config" in sync.config_error
    assert not await sync.poll_once() and "not JSON" in (sync.config_error or "")


async def test_config_sync_offline_start_from_cache_and_401(tmp_path: Path):
    cfg = _cfg()
    (tmp_path / "config_cache.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    sync = ConfigSync(backend_url="http://b", token="t", data_dir=tmp_path, client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    loaded = sync.load_cache()
    assert loaded is not None and loaded.version == cfg.version and sync.etag == cfg.version
    assert await sync.poll_once() is False
    assert sync.auth_error and sync.config_error and "unauthorized" in sync.config_error
    assert sync.current is not None  # cache kept

    def down(req):
        raise httpx.ConnectError("offline")

    sync2 = ConfigSync(backend_url="http://b", token="t", data_dir=tmp_path, client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    sync2.load_cache()
    assert await sync2.poll_once() is False and sync2.current is not None


def test_corrupt_cache_is_reported(tmp_path: Path):
    (tmp_path / "config_cache.json").write_text("{broken", encoding="utf-8")
    sync = ConfigSync(backend_url="http://b", token="t", data_dir=tmp_path)
    assert sync.load_cache() is None and sync.config_error
