from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import respx
from pydantic import SecretStr
from sqlalchemy import select, update

from app.models import AlertDelivery, Rule
from app.services.alerts.channels.webhook import sign, verify
from app.services.alerts.dispatcher import AlertDispatcher, RateLimiter, backoff_seconds

from .conftest import Harness, World, event_message, make_device

TG = "https://api.telegram.org/bot123:ABC/sendMessage"


async def _rule(h: Harness, store_id: uuid.UUID, actions: list[dict[str, Any]]) -> str:
    owner = await h.headers("owner@t.local")
    body = {"name": "Phone", "subject": "employee", "metric": "phone_use", "operator": "==", "threshold": True, "duration_seconds": 180, "actions": actions, "store_id": str(store_id)}
    r = await h.client.post("/api/v1/rules", json=body, headers=owner)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _fire(h: Harness, store_id: uuid.UUID, rule_id: str, action: str = "opened", eid: uuid.UUID | None = None, token: str | None = None) -> uuid.UUID:
    if token is None:
        token, _ = await make_device(h, store_id)
    eid = eid or uuid.uuid4()
    triggered = (datetime.now(UTC) - timedelta(seconds=2)).isoformat()
    msg = event_message(store_id, eid, action, rule_id=rule_id, triggered_at=triggered, started_at=(datetime.now(UTC) - timedelta(minutes=3)).isoformat())
    r = await h.client.post("/api/v1/edge/ingest", json={"messages": [msg]}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and not r.json()["rejected"], r.text
    return eid


async def _deliveries(h: Harness, eid: uuid.UUID) -> list[AlertDelivery]:
    async with h.ctx.db.session() as s:
        return list((await s.execute(select(AlertDelivery).where(AlertDelivery.event_id == eid).order_by(AlertDelivery.created_at))).scalars())


async def _make_due(h: Harness, eid: uuid.UUID) -> None:
    async with h.ctx.db.session() as s:
        await s.execute(update(AlertDelivery).where(AlertDelivery.event_id == eid, AlertDelivery.status == "retrying").values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()


def test_backoff_and_rate_limiter() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3, 8, 9, 20)] == [2, 4, 8, 256, 300, 300]
    rl = RateLimiter(2)
    assert rl.allow("t", 0.0) == 0 and rl.allow("t", 1.0) == 0
    assert rl.allow("t", 2.0) > 0
    assert rl.allow("t", 61.0) == 0


def test_webhook_signature_helpers() -> None:
    sig = sign("secret", "1700000000", b'{"a":1}')
    assert sig.startswith("sha256=") and verify("secret", "1700000000", b'{"a":1}', sig)
    assert not verify("other", "1700000000", b'{"a":1}', sig)


async def test_default_channels_and_telegram_success(harness: Harness, world: World) -> None:
    harness.ctx.settings.telegram_bot_token = SecretStr("123:ABC")  # type: ignore[misc]
    owner = await harness.headers(world.users["owner"])
    store_ch = (await harness.client.post("/api/v1/notification-channels", json={"store_id": str(world.store_a), "channel": "telegram", "name": "Kemang group", "target": "-1001111111111"}, headers=owner)).json()
    await harness.client.post("/api/v1/notification-channels", json={"channel": "telegram", "name": "HQ", "target": "-1002222222222"}, headers=owner)
    assert store_ch["target_masked"] == "-10*******1111"
    rule_id = await _rule(harness, world.store_a, [{"channel": "in_app"}, {"channel": "telegram"}])
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(TG).mock(return_value=httpx.Response(200, json={"ok": True, "result": {}}))
        eid = await _fire(harness, world.store_a, rule_id)
        ds = await _deliveries(harness, eid)
        tg = [d for d in ds if d.channel == "telegram"]
        assert len(tg) == 1 and tg[0].status == "pending" and tg[0].target_masked == "-10*******1111"  # store default wins over org default
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        assert await dispatcher.process_due() >= 1
        await dispatcher.close()
        sent = json.loads(route.calls[0].request.content)
    assert sent["chat_id"] == "-1001111111111" and sent["parse_mode"] == "HTML"
    assert f"http://web.test/events/{eid}" in sent["text"] and "<b>" in sent["text"]
    d = next(d for d in await _deliveries(harness, eid) if d.channel == "telegram")
    assert d.status == "sent" and d.attempts == 1 and d.sent_at is not None
    assert 1500 <= (d.latency_ms or 0) < 60_000  # sent_at - triggered_at (event triggered 2 s ago)


async def test_telegram_429_retry_after_and_permanent_failure(harness: Harness, world: World) -> None:
    harness.ctx.settings.telegram_bot_token = SecretStr("123:ABC")  # type: ignore[misc]
    rule_id = await _rule(harness, world.store_a, [{"channel": "telegram", "target": "-1003333333333"}])
    with respx.mock(assert_all_called=False) as mock:
        mock.post(TG).mock(return_value=httpx.Response(429, json={"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 7", "parameters": {"retry_after": 7}}))
        eid = await _fire(harness, world.store_a, rule_id)
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        before = datetime.now(UTC)
        await dispatcher.process_due()
        d = (await _deliveries(harness, eid))[0]
        assert d.status == "retrying" and d.attempts == 1 and "rate limited" in (d.last_error or "")
        assert d.next_attempt_at is not None and timedelta(seconds=6) <= d.next_attempt_at - before <= timedelta(seconds=9)
        # Not due yet: nothing is processed.
        assert await dispatcher.process_due() == 0
        mock.post(TG).mock(return_value=httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}))
        await _make_due(harness, eid)
        await dispatcher.process_due()
        await dispatcher.close()
    d = (await _deliveries(harness, eid))[0]
    assert d.status == "failed" and d.attempts == 2 and "chat not found" in (d.last_error or "")


async def test_webhook_retries_with_backoff_until_failed(harness: Harness, world: World) -> None:
    rule_id = await _rule(harness, world.store_a, [{"channel": "webhook", "target": "https://hooks.test/cctv"}])
    harness.ctx.settings.alert_max_attempts = 3  # type: ignore[misc]
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://hooks.test/cctv").mock(return_value=httpx.Response(503))
        eid = await _fire(harness, world.store_a, rule_id)
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        await dispatcher.process_due()
        d = (await _deliveries(harness, eid))[0]
        assert d.status == "retrying" and d.attempts == 1
        assert d.next_attempt_at is not None and d.next_attempt_at - datetime.now(UTC) <= timedelta(seconds=2.5)
        await _make_due(harness, eid)
        await dispatcher.process_due()
        d = (await _deliveries(harness, eid))[0]
        assert d.attempts == 2 and d.status == "retrying"
        await _make_due(harness, eid)
        await dispatcher.process_due()
        await dispatcher.close()
        assert route.call_count == 3
    d = (await _deliveries(harness, eid))[0]
    assert d.status == "failed" and d.attempts == 3 and "503" in (d.last_error or "")


async def test_webhook_signature_with_channel_secret(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    await harness.client.post(
        "/api/v1/notification-channels",
        json={"store_id": str(world.store_a), "channel": "webhook", "name": "Ops", "target": "https://ops.test/hook", "secret": "s3cret-value"},
        headers=owner,
    )
    rule_id = await _rule(harness, world.store_a, [{"channel": "webhook"}])
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://ops.test/hook").mock(return_value=httpx.Response(204))
        eid = await _fire(harness, world.store_a, rule_id)
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        await dispatcher.process_due()
        await dispatcher.close()
        req = route.calls[0].request
    ts, sig = req.headers["x-cctv-timestamp"], req.headers["x-cctv-signature"]
    assert verify("s3cret-value", ts, req.content, sig)
    doc = json.loads(req.content)
    assert doc["type"] == "event.opened" and doc["event_id"] == str(eid) and doc["event"]["type"] == "phone_use"
    assert (await _deliveries(harness, eid))[0].status == "sent"


async def test_unconfigured_channels_are_skipped(harness: Harness, world: World) -> None:
    rule_id = await _rule(harness, world.store_a, [{"channel": "whatsapp", "target": "+6281234567890"}, {"channel": "email", "target": "ops@t.local"}, {"channel": "telegram"}])
    eid = await _fire(harness, world.store_a, rule_id)
    ds = {d.channel: d for d in await _deliveries(harness, eid)}
    assert {k: v.status for k, v in ds.items()} == {"whatsapp": "skipped", "email": "skipped", "telegram": "skipped"}


async def test_notify_on_resolve(harness: Harness, world: World) -> None:
    rule_id = await _rule(harness, world.store_a, [{"channel": "in_app", "notify_on_resolve": True}, {"channel": "webhook", "target": "https://hooks.test/r", "notify_on_resolve": True}])
    token, _ = await make_device(harness, world.store_a)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://hooks.test/r").mock(return_value=httpx.Response(200))
        eid = await _fire(harness, world.store_a, rule_id, token=token)
        await _fire(harness, world.store_a, rule_id, action="closed", eid=eid, token=token)
        await _fire(harness, world.store_a, rule_id, action="closed", eid=eid, token=token)  # duplicate close
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        await dispatcher.process_due()
        await dispatcher.close()
        bodies = [json.loads(c.request.content) for c in route.calls]
    kinds = sorted((d.kind, d.channel) for d in await _deliveries(harness, eid))
    assert kinds == [("opened", "in_app"), ("opened", "webhook"), ("resolved", "in_app"), ("resolved", "webhook")]
    assert sorted(b["type"] for b in bodies) == ["event.opened", "event.resolved"]
    resolved = next(b for b in bodies if b["type"] == "event.resolved")
    assert resolved["title"].startswith("Selesai: ")  # org default locale is Indonesian
    owner = await harness.headers(world.users["owner"])
    notes = (await harness.client.get("/api/v1/notifications", headers=owner)).json()["items"]
    assert any(n["body"].startswith("Resolved:") for n in notes) and any(not n["body"].startswith("Resolved:") for n in notes)


async def test_rate_limit_postpones_without_spending_attempts(harness: Harness, world: World) -> None:
    harness.ctx.settings.alert_rate_limit_per_minute = 1  # type: ignore[misc]
    rule_id = await _rule(harness, world.store_a, [{"channel": "webhook", "target": "https://hooks.test/rl"}])
    token, _ = await make_device(harness, world.store_a)
    with respx.mock(assert_all_called=False) as mock:
        mock.post("https://hooks.test/rl").mock(return_value=httpx.Response(200))
        e1 = await _fire(harness, world.store_a, rule_id, token=token)
        e2 = await _fire(harness, world.store_a, rule_id, token=token)
        dispatcher = AlertDispatcher(harness.ctx, http=httpx.AsyncClient())
        await dispatcher.process_due()
        await dispatcher.close()
    statuses = sorted([(await _deliveries(harness, e))[0].status for e in (e1, e2)])
    assert statuses == ["pending", "sent"]
    all_ds = [d for e in (e1, e2) for d in await _deliveries(harness, e)]
    pending = next(d for d in all_ds if d.status == "pending")
    assert pending.attempts == 0 and pending.next_attempt_at is not None and pending.next_attempt_at > datetime.now(UTC)


async def test_channel_crud_and_test_endpoint(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    manager = await harness.headers(world.users["manager_a"])
    r = await harness.client.post("/api/v1/notification-channels", json={"channel": "email", "name": "x", "target": "not-an-email"}, headers=owner)
    assert r.status_code == 422
    r = await harness.client.post("/api/v1/notification-channels", json={"channel": "telegram", "name": "org", "target": "-1009"}, headers=manager)
    assert r.status_code == 403  # org-wide channels need org scope
    r = await harness.client.post("/api/v1/notification-channels", json={"store_id": str(world.store_a), "channel": "webhook", "name": "a", "target": "https://a.test/x"}, headers=manager)
    assert r.status_code == 201
    ch = r.json()
    assert ch["target_masked"] == "https://a.test/***"
    r = await harness.client.post("/api/v1/notification-channels", json={"store_id": str(world.store_b), "channel": "webhook", "name": "b", "target": "https://b.test/x"}, headers=manager)
    assert r.status_code == 403
    listed = (await harness.client.get(f"/api/v1/notification-channels?store_id={world.store_a}", headers=manager)).json()
    assert [c["id"] for c in listed] == [ch["id"]]
    assert (await harness.client.patch(f"/api/v1/notification-channels/{ch['id']}", json={"enabled": False, "name": "a2"}, headers=manager)).json()["enabled"] is False
    with respx.mock(assert_all_called=False) as mock:
        mock.post("https://a.test/x").mock(return_value=httpx.Response(200))
        r = await harness.client.post(f"/api/v1/notification-channels/{ch['id']}/test", headers=manager)
    assert r.json() == {"ok": True, "error": None}
    tg = (await harness.client.post("/api/v1/notification-channels", json={"store_id": str(world.store_a), "channel": "telegram", "name": "t", "target": "-1001"}, headers=manager)).json()
    r = await harness.client.post(f"/api/v1/notification-channels/{tg['id']}/test", headers=manager)
    assert r.json()["ok"] is False and "not configured" in r.json()["error"]
    assert (await harness.client.delete(f"/api/v1/notification-channels/{ch['id']}", headers=manager)).status_code == 204
    hr = await harness.headers(world.users["hr"])
    assert (await harness.client.get("/api/v1/notification-channels", headers=hr)).status_code == 403
