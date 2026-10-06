from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.llm.fallback_parser import ZoneRef, parse_rule_text
from app.models import AuditLog

from .conftest import SQUARE, Harness, World, make_camera, make_zone

PHONE_RULE = {
    "name": "Phone > 4 min",
    "subject": "employee",
    "metric": "phone_use",
    "operator": "==",
    "threshold": True,
    "duration_seconds": 240,
    "schedule": {"mode": "shift"},
    "severity": "high",
    "actions": [{"channel": "in_app"}, {"channel": "telegram", "target": "-1001234567890"}],
}


async def test_catalog(harness: Harness, world: World) -> None:
    h = await harness.headers(world.users["analyst"])
    cat = (await harness.client.get("/api/v1/rules/catalog", headers=h)).json()
    assert "employee" in cat["subjects"] and {"value": ">", "label_en": "above", "label_id": "lebih dari"} in cat["operators"]
    assert {m["key"] for m in cat["metrics"]} >= {"phone_use", "queue_length", "occupancy_pct"}
    assert any(t["key"] == "employee_phone_use" and t["starter"] for t in cat["templates"])
    assert cat["channels"] == ["in_app", "telegram", "whatsapp", "email", "webhook"]
    assert cat["schedule_modes"] == ["always", "opening_hours", "shift", "custom"]
    assert "break_room" in cat["zone_types"] and cat["feature_flags"]["outside_food"] is False


async def test_rule_crud_versioning_audit_and_descriptions(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "store_id": str(world.store_a)}, headers=owner)
    assert r.status_code == 201, r.text
    rule = r.json()
    assert rule["version"] == 1 and rule["threshold"] is True and rule["store_id"] == str(world.store_a)
    assert rule["description_text"] == "Employee: using phone for more than 4 min during shift"
    assert rule["stats"] == {"events_7d": 0, "precision_30d": None}
    assert rule["actions"][1]["target"] == "-1001234567890"
    id_desc = (await harness.client.get(f"/api/v1/rules/{rule['id']}", headers={**owner, "Accept-Language": "id"})).json()["description_text"]
    assert id_desc == "Karyawan: menggunakan ponsel selama lebih dari 4 mnt selama shift"
    r = await harness.client.patch(f"/api/v1/rules/{rule['id']}", json={"duration_seconds": 300, "severity": "medium"}, headers=owner)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["duration_seconds"] == 300
    r = await harness.client.patch(f"/api/v1/rules/{rule['id']}", json={"operator": ">"}, headers=owner)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert "operator" in r.json()["error"]["message"]
    assert (await harness.client.get(f"/api/v1/rules/{rule['id']}", headers=owner)).json()["version"] == 2
    r = await harness.client.patch(f"/api/v1/rules/{rule['id']}", json={}, headers=owner)
    assert r.json()["version"] == 2  # no changes, no bump
    assert (await harness.client.delete(f"/api/v1/rules/{rule['id']}", headers=owner)).status_code == 204
    assert (await harness.client.get(f"/api/v1/rules/{rule['id']}", headers=owner)).status_code == 404
    async with harness.ctx.db.session() as s:
        actions = [a.action for a in (await s.execute(select(AuditLog).where(AuditLog.resource_id == rule["id"]).order_by(AuditLog.at))).scalars()]
    assert actions == ["rule.create", "rule.update", "rule.update", "rule.delete"]


async def test_rule_validation_errors(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "subject": "store", "store_id": str(world.store_a)}, headers=owner)
    assert r.status_code == 422 and "does not apply to subject" in r.json()["error"]["message"]
    r = await harness.client.post("/api/v1/rules/validate", json={"rule": {**PHONE_RULE, "operator": ">"}}, headers=owner)
    assert r.status_code == 200 and r.json()["valid"] is False and r.json()["errors"] and r.json()["description"] is None
    r = await harness.client.post("/api/v1/rules/validate", json={"rule": PHONE_RULE}, headers={**owner, "Accept-Language": "id"})
    assert r.json() == {"valid": True, "errors": [], "description": "Karyawan: menggunakan ponsel selama lebih dari 4 mnt selama shift"}
    other_cam = await make_camera(harness, world.store_b)
    zone_b = await make_zone(harness, other_cam["id"], "Q", "queue", SQUARE)
    queue_rule = {"name": "Q", "subject": "zone", "metric": "queue_length", "operator": ">", "threshold": 5, "scope": {"zone_ids": [zone_b["id"]]}, "store_id": str(world.store_a)}
    r = await harness.client.post("/api/v1/rules", json=queue_rule, headers=owner)
    assert r.status_code == 400 and "do not belong" in r.json()["error"]["message"]


async def test_org_wide_rules_and_permissions(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    manager = await harness.headers(world.users["manager_a"])
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "store_id": None}, headers=manager)
    assert r.status_code == 403
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "name": "Org phone", "store_id": None, "scope": {"store_ids": [str(world.store_b)]}}, headers=owner)
    assert r.status_code == 201
    org_rule = r.json()
    a_rules = {x["name"] for x in (await harness.client.get(f"/api/v1/rules?store_id={world.store_a}", headers=owner)).json()}
    b_rules = {x["name"] for x in (await harness.client.get(f"/api/v1/rules?store_id={world.store_b}", headers=owner)).json()}
    assert "Org phone" in b_rules and "Org phone" not in a_rules
    assert (await harness.client.patch(f"/api/v1/rules/{org_rule['id']}", json={"enabled": False}, headers=manager)).status_code in (403,)
    # store managers manage their own store's rules
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "store_id": str(world.store_a)}, headers=manager)
    assert r.status_code == 201
    r = await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "store_id": str(world.store_b)}, headers=manager)
    assert r.status_code == 403 and r.json()["error"]["code"] == "store_forbidden"
    hr = await harness.headers(world.users["hr"])
    assert (await harness.client.get(f"/api/v1/rules?store_id={world.store_a}", headers=hr)).status_code == 403


async def test_rule_write_schedules_config_changed(harness: Harness, world: World) -> None:
    from .fakes import wait_for

    seen = harness.bus.edge_ok(world.store_a)
    owner = await harness.headers(world.users["owner"])
    await harness.client.post("/api/v1/rules", json={**PHONE_RULE, "store_id": str(world.store_a)}, headers=owner)
    assert await wait_for(lambda: any(c.type == "config_changed" for c in seen))
    cmd = next(c for c in seen if c.type == "config_changed")
    assert len(cmd.payload["version"]) == 32


# ------------------------------------------------------------------ natural language rules
ZONES = [
    ZoneRef(uuid.uuid4(), "Bar", "work"),
    ZoneRef(uuid.uuid4(), "Cashier counter", "counter"),
    ZoneRef(uuid.uuid4(), "Order queue", "queue"),
    ZoneRef(uuid.uuid4(), "Main entrance", "entrance_line"),
    ZoneRef(uuid.uuid4(), "Table 1", "seating"),
]
NAMES = {z.id: z.name for z in ZONES}

SENTENCES: list[tuple[str, str, dict[str, Any]]] = [
    ("Alert me if an employee uses their phone for more than 3 minutes during shift", "en", {"metric": "phone_use", "subject": "employee", "duration_seconds": 180, "mode": "shift"}),
    ("Beri tahu jika karyawan main HP lebih dari 5 menit", "id", {"metric": "phone_use", "duration_seconds": 300, "zones": []}),
    ("Karyawan di luar zona lebih dari 10 menit selama shift, kirim ke telegram", "id", {"metric": "outside_assigned_zone", "duration_seconds": 600, "channels": ["in_app", "telegram"]}),
    ("Notify when occupancy is above 90% for 2 minutes", "en", {"metric": "occupancy_pct", "subject": "store", "threshold": 90.0, "duration_seconds": 120}),
    ("Okupansi lebih dari 75 persen selama jam buka", "id", {"metric": "occupancy_pct", "threshold": 75.0, "mode": "opening_hours"}),
    ("Antrean lebih dari 8 orang selama 3 menit, penting", "id", {"metric": "queue_length", "threshold": 8.0, "duration_seconds": 180, "severity": "high", "zones": ["Order queue"]}),
    ("Queue longer than 5 people for 1 min", "en", {"metric": "queue_length", "operator": ">", "threshold": 5.0, "duration_seconds": 60}),
    ("Bar kosong lebih dari 5 menit", "id", {"metric": "staff_count", "threshold": 0.0, "zones": ["Bar"]}),
    ("Kamera mati lebih dari 2 menit kirim whatsapp", "id", {"metric": "camera_offline", "subject": "camera", "duration_seconds": 120, "channels": ["in_app", "whatsapp"]}),
    ("Camera blocked for 30 seconds", "en", {"metric": "camera_blocked", "duration_seconds": 30}),
    ("Pelanggan masuk area khusus staf", "id", {"metric": "in_zone", "subject": "customer", "zone_types": ["staff_only", "restricted"]}),
    ("Kasir tidak ada staf selama 1 jam antara 07:00-15:00, urgent", "id", {"metric": "staff_count", "duration_seconds": 3600, "mode": "custom", "severity": "critical", "zones": ["Cashier counter"]}),
    ("Waiting time in queue over 5 minutes", "en", {"metric": "queue_wait_seconds", "threshold": 300.0}),
    ("barista outside their zone for five minutes, email me", "en", {"metric": "outside_assigned_zone", "duration_seconds": 300, "roles": ["barista"], "channels": ["in_app", "email"]}),
    ("Karyawan main hp setengah jam", "id", {"metric": "phone_use", "duration_seconds": 1800}),
]


@pytest.mark.parametrize("text,locale,expected", SENTENCES)
def test_fallback_parser(text: str, locale: str, expected: dict[str, Any]) -> None:
    result = parse_rule_text(text, ZONES, ["barista", "cashier"], locale)
    assert result.rule is not None, result.warnings
    d = result.rule.model_dump(mode="json")
    for key, value in expected.items():
        if key == "mode":
            assert d["schedule"]["mode"] == value
        elif key == "channels":
            assert [a["channel"] for a in d["actions"]] == value
        elif key == "zones":
            assert [NAMES[uuid.UUID(z)] for z in d["scope"]["zone_ids"]] == value
        elif key in ("zone_types", "roles"):
            assert d["scope"][key] == value
        else:
            assert d[key] == value, (key, d[key])
    assert result.rule.name and len(result.rule.name) <= 120


def test_fallback_parser_rejects_non_rules() -> None:
    result = parse_rule_text("Tolong buatkan kopi susu", ZONES, [], "id")
    assert result.rule is None and result.warnings


def _llm_response(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content, "tool_calls": None}}], "model": "gemini/gemini-3.8-flash", "usage": {"prompt_tokens": 100, "completion_tokens": 50}}


async def test_from_text_uses_fallback_without_key(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post("/api/v1/rules/from-text", json={"text": "Karyawan main HP lebih dari 4 menit", "store_id": str(world.store_a), "locale": "id"}, headers=owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "fallback" and body["rule"]["metric"] == "phone_use" and body["rule"]["duration_seconds"] == 240
    assert body["description"].startswith("Karyawan:")
    async with harness.ctx.db.session() as s:
        from app.models import Rule

        assert all(r.name != body["rule"]["name"] for r in (await s.execute(select(Rule))).scalars())  # never saved


async def test_from_text_with_gemini_valid(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)
    queue = await make_zone(harness, cam["id"], "Order queue", "queue", SQUARE)
    harness.ctx.settings.gemini_api_key = SecretStr("test-key")  # type: ignore[misc]
    calls: list[dict[str, Any]] = []

    async def fake(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        calls.append({"alias": alias, "messages": messages, "kw": kw})
        draft = {
            "understood": True, "name": "Antrean panjang", "subject": "zone", "metric": "queue_length", "operator": ">", "threshold": "7",
            "duration_seconds": 120, "schedule_mode": "opening_hours", "zone_ids": [queue["id"], str(uuid.uuid4())], "severity": "high", "channels": ["telegram"],
        }
        return _llm_response(json.dumps(draft))

    harness.ctx.llm._acompletion = fake  # type: ignore[method-assign]
    r = await harness.client.post("/api/v1/rules/from-text", json={"text": "antrean lebih dari 7 orang", "store_id": str(world.store_a)}, headers=owner)
    body = r.json()
    assert body["source"] == "gemini", body
    assert body["rule"]["threshold"] == 7.0 and body["rule"]["scope"]["zone_ids"] == [queue["id"]]
    assert [a["channel"] for a in body["rule"]["actions"]] == ["in_app", "telegram"]
    assert any("unknown zone" in w for w in body["warnings"])
    assert calls[0]["alias"] == "rules" and "response_format" in calls[0]["kw"]
    system = calls[0]["messages"][0]["content"]
    assert "Order queue" in system and "queue_length" in system


async def test_from_text_gemini_invalid_then_repair_then_fallback(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    harness.ctx.settings.gemini_api_key = SecretStr("test-key")  # type: ignore[misc]
    replies = iter([
        _llm_response(json.dumps({"understood": True, "name": "x", "subject": "store", "metric": "phone_use", "operator": "==", "threshold": "true"})),
        _llm_response(json.dumps({"understood": True, "name": "x", "subject": "employee", "metric": "phone_use", "operator": ">", "threshold": "true"})),
    ])
    calls: list[list[dict[str, Any]]] = []

    async def fake(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        calls.append(messages)
        return next(replies)

    harness.ctx.llm._acompletion = fake  # type: ignore[method-assign]
    r = await harness.client.post("/api/v1/rules/from-text", json={"text": "Employee on phone more than 3 minutes", "store_id": str(world.store_a), "locale": "en"}, headers=owner)
    body = r.json()
    assert len(calls) == 2
    assert "rejected by the validator" in calls[1][-1]["content"]
    assert body["source"] == "fallback" and body["rule"]["metric"] == "phone_use"

    # Repair succeeds on the second round.
    replies2 = iter([
        _llm_response("not json at all"),
        _llm_response(json.dumps({"understood": True, "name": "Phone", "subject": "employee", "metric": "phone_use", "operator": "==", "threshold": "true", "duration_seconds": 200, "schedule_mode": "shift"})),
    ])

    async def fake2(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        return next(replies2)

    harness.ctx.llm._acompletion = fake2  # type: ignore[method-assign]
    body = (await harness.client.post("/api/v1/rules/from-text", json={"text": "Phone over 200 s please", "store_id": str(world.store_a)}, headers=owner)).json()
    assert body["source"] == "gemini" and body["rule"]["duration_seconds"] == 200


async def test_from_text_rate_limited(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    harness.ctx.settings.llm_user_rate_per_minute = 2  # type: ignore[misc]
    from app.api.ratelimit import limiter

    limiter._hits.clear()
    body = {"text": "Karyawan main HP 3 menit", "store_id": str(world.store_a)}
    assert (await harness.client.post("/api/v1/rules/from-text", json=body, headers=owner)).status_code == 200
    assert (await harness.client.post("/api/v1/rules/from-text", json=body, headers=owner)).status_code == 200
    r = await harness.client.post("/api/v1/rules/from-text", json=body, headers=owner)
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited" and "retry-after" in r.headers
    limiter._hits.clear()
