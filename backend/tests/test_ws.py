"""WebSockets: realtime hub (/ws) and live view relay (/live/{camera_id}) with a fake NATS bus."""

from __future__ import annotations

import json
import struct
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from cctv_contracts.commands import CommandReply
from cctv_contracts.subjects import LIVE_META_HEADER, live_subject

from app.models import AuditLog

from .conftest import event_message
from .fakes import FakeBus


@pytest.fixture
def tc(env: dict[str, str], bus: FakeBus) -> Iterator[tuple[TestClient, FakeBus, Any]]:
    from app.main import create_app

    from .conftest import Harness, make_world

    app = create_app(bus=bus)
    with TestClient(app) as client:
        h = Harness(app=app, ctx=app.state.ctx, bus=bus, client=None)  # type: ignore[arg-type]
        world = client.portal.call(make_world, h)
        yield client, bus, world


def _token(client: TestClient, email: str) -> str:
    return client.post("/api/v1/auth/dev-login", json={"email": email}).json()["access_token"]


def _auth(client: TestClient, email: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(client, email)}"}


def _receive_until(ws: Any, pred: Any, limit: int = 20) -> list[dict[str, Any]]:
    got: list[dict[str, Any]] = []
    for _ in range(limit):
        msg = json.loads(ws.receive_text())
        got.append(msg)
        if pred(msg, got):
            return got
    raise AssertionError(f"condition not met; received {got}")


def test_ws_rejects_bad_token(tc: tuple[TestClient, FakeBus, Any]) -> None:
    client, _, _ = tc
    with client.websocket_connect("/api/v1/ws?token=nope") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 4401


def test_ws_subscribe_notifications_events_dashboard(tc: tuple[TestClient, FakeBus, Any]) -> None:
    client, bus, world = tc
    owner = _auth(client, world.users["owner"])
    dev = client.post(f"/api/v1/stores/{world.store_a}/edge-devices", json={"name": "e"}, headers=owner).json()
    token = _token(client, world.users["manager_a"])
    with client.websocket_connect(f"/api/v1/ws?token={token}") as ws:
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text()) == {"type": "pong"}
        ws.send_text(json.dumps({"type": "subscribe", "store_ids": [str(world.store_a), str(world.store_b), "junk"]}))
        sub = json.loads(ws.receive_text())
        assert sub == {"type": "subscribed", "store_ids": [str(world.store_a)]}  # store B is not accessible
        dash = json.loads(ws.receive_text())
        assert dash["type"] == "dashboard" and dash["store_id"] == str(world.store_a) and "occupancy" in dash["data"]
        eid = uuid.uuid4()
        r = client.post("/api/v1/edge/ingest", json={"messages": [event_message(world.store_a, eid, device_id=dev["device_id"])]}, headers={"Authorization": f"Bearer {dev['token']}"})
        assert r.json()["accepted"] == 1
        got = _receive_until(ws, lambda m, all_: {x["type"] for x in all_} >= {"notification", "event"})
        note = next(m for m in got if m["type"] == "notification")["data"]
        event = next(m for m in got if m["type"] == "event")["data"]
        assert note["event_id"] == str(eid) and event["id"] == str(eid)
        assert event["title"].startswith("Using phone")  # the user's locale (en)
        ws.send_text("not json")
        assert json.loads(ws.receive_text()) == {"type": "error", "code": "invalid_json", "message": "the message is not valid JSON"}
        ws.send_text(json.dumps({"type": "dance"}))
        assert json.loads(ws.receive_text())["code"] == "unknown_message_type"
    # Events of other stores never reach this client.
    assert all(json.loads(p.data).get("store_id") in (None, str(world.store_a)) for p in bus.published if p.subject == "cctv.app.events" and json.loads(p.data)["type"] == "event")


def _live_setup(client: TestClient, world: Any) -> tuple[str, dict[str, str]]:
    owner = _auth(client, world.users["owner"])
    cam = client.post("/api/v1/cameras", json={"store_id": str(world.store_a), "name": "Live", "stream_url": "sim://cam_bar"}, headers=owner).json()
    return cam["id"], owner


def _wait(pred: Any, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_live_edge_offline_status(tc: tuple[TestClient, FakeBus, Any]) -> None:
    client, bus, world = tc
    cam_id, _ = _live_setup(client, world)
    token = _token(client, world.users["manager_a"])
    with client.websocket_connect(f"/api/v1/live/{cam_id}?token={token}") as ws:
        got = _receive_until(ws, lambda m, _: m.get("state") == "edge_offline")
    assert got[0] == {"type": "status", "state": "connecting", "message": None, "code": None}
    assert got[-1]["code"] == "edge_unavailable" and got[-1]["message"]


def test_live_relays_binary_frames_and_stops(tc: tuple[TestClient, FakeBus, Any]) -> None:
    client, bus, world = tc
    cam_id, _ = _live_setup(client, world)

    def reply(cmd: Any) -> CommandReply:
        return CommandReply(request_id=cmd.request_id, ok=True)

    bus.respond(f"cctv.cmd.{world.store_a}", reply)
    token = _token(client, world.users["manager_a"])
    meta = {"camera_id": cam_id, "ts": "2026-10-05T03:00:00Z", "width": 960, "height": 540, "seq": 7, "tracks": [], "zone_counts": {}}
    jpeg = b"\xff\xd8\xff\xe0" + b"x" * 50
    with client.websocket_connect(f"/api/v1/live/{cam_id}?token={token}") as ws:
        assert json.loads(ws.receive_text())["state"] == "connecting"
        assert _wait(lambda: any(d["type"] == "live_start" for d in bus.commands()))
        start = next(d for d in bus.commands() if d["type"] == "live_start")
        assert start["payload"]["camera_id"] == cam_id and start["payload"]["ttl_seconds"] >= 5
        ws.send_text(json.dumps({"type": "settings", "fps": 2, "width": 640}))
        assert _wait(lambda: any(d["type"] == "live_start" and d["payload"]["width"] == 640 for d in bus.commands()))
        client.portal.call(bus.publish, live_subject(world.store_a, cam_id), jpeg, {LIVE_META_HEADER: json.dumps(meta)})
        status = json.loads(ws.receive_text())
        assert status == {"type": "status", "state": "live", "message": None, "code": None}
        frame = ws.receive_bytes()
        (n,) = struct.unpack(">I", frame[:4])
        assert json.loads(frame[4 : 4 + n]) == meta and frame[4 + n :] == jpeg
    assert _wait(lambda: any(d["type"] == "live_stop" for d in bus.commands()))
    assert not any(s.subject.startswith("cctv.live.") for s in bus.subs)  # unsubscribed with the last viewer

    async def audits() -> list[str]:
        async with client.app.state.ctx.db.session() as s:  # type: ignore[attr-defined]
            return [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_id == cam_id))).scalars()]

    assert client.portal.call(audits).count("live.view") == 1


def test_live_permission_denied(tc: tuple[TestClient, FakeBus, Any]) -> None:
    client, _, world = tc
    cam_id, _ = _live_setup(client, world)
    for email, code in ((world.users["analyst"], 4403), (world.users["manager_b"], 4403)):
        with client.websocket_connect(f"/api/v1/live/{cam_id}?token={_token(client, email)}") as ws:
            err = json.loads(ws.receive_text())
            assert err["type"] == "error" and err["code"] in ("forbidden", "store_forbidden") and err["message"]
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_text()
            assert exc.value.code == code
    with client.websocket_connect(f"/api/v1/live/{uuid.uuid4()}?token={_token(client, world.users['owner'])}") as ws:
        assert json.loads(ws.receive_text()) == {"type": "error", "code": "not_found", "message": "camera not found"}
