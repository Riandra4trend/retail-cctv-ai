"""Summaries (template / mocked Gemini / cache), chat (tools, RBAC, fallback), gateway gates."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.llm.gateway import LLMGateway, LLMPrivacyError, LLMUnavailable, privacy_check
from app.llm.summaries import run_due_summaries
from app.models import LLMCache, LLMUsage, Store, Summary

from .conftest import Harness, World

OWNER = "owner@demo.local"


def _resp(content: str | None = None, tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"content": content, "tool_calls": None}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc.get("arguments", {}))}}
            for i, tc in enumerate(tool_calls)
        ]
    return {"choices": [{"message": msg}], "model": "gemini/gemini-3.8-flash", "usage": {"prompt_tokens": 50, "completion_tokens": 20}}


async def _kemang(h: Harness) -> Store:
    async with h.ctx.db.session() as s:
        return (await s.execute(select(Store).where(Store.code == "JKT-KMG"))).scalar_one()


# ------------------------------------------------------------------ summaries
async def test_summary_template_without_key(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = await _kemang(seeded)
    r = await seeded.client.post("/api/v1/reports/summaries/generate", json={"store_id": str(kmg.id), "period": "daily", "date": "2026-10-04", "locale": "en"}, headers=h)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["source"] == "template" and s["model"] is None and s["locale"] == "en"
    assert s["period_start"] == s["period_end"] == "2026-10-04"
    assert "visitor entries" in s["headline"] and 1 <= len(s["highlights"]) <= 5
    assert s["metrics"]["traffic"]["entries"] > 0 and "entries_change_pct" in s["metrics"]["traffic"]
    weekly = (await seeded.client.post("/api/v1/reports/summaries/generate", json={"store_id": str(kmg.id), "period": "weekly", "date": "2026-10-04"}, headers=h)).json()
    assert weekly["period_start"] == "2026-09-28" and weekly["period_end"] == "2026-10-04" and weekly["locale"] == "en"
    idw = (await seeded.client.post("/api/v1/reports/summaries/generate", json={"store_id": str(kmg.id), "period": "daily", "date": "2026-10-04"}, headers={**h, "Accept-Language": "id"})).json()
    assert idw["locale"] == "id" and "pengunjung" in idw["headline"]
    analyst = await seeded.headers("analyst@demo.local")
    assert (await seeded.client.post("/api/v1/reports/summaries/generate", json={"store_id": str(kmg.id), "period": "daily"}, headers=analyst)).status_code == 200
    hr = await seeded.headers("hr@demo.local")
    assert (await seeded.client.post("/api/v1/reports/summaries/generate", json={"store_id": str(kmg.id), "period": "daily"}, headers=hr)).status_code == 403


async def test_summary_with_mocked_gemini_and_cache(seeded: Harness) -> None:
    h = await seeded.headers(OWNER)
    kmg = await _kemang(seeded)
    seeded.ctx.settings.gemini_api_key = SecretStr("k")  # type: ignore[misc]
    calls: list[dict[str, Any]] = []

    async def fake(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        calls.append({"alias": alias, "messages": messages, "kw": kw})
        body = {"headline": "Busy Sunday", "highlights": ["Peak at noon"], "concerns": [], "recommendations": ["Add a barista at 12:00"]}
        return _resp(json.dumps(body))

    seeded.ctx.llm._acompletion = fake  # type: ignore[method-assign]
    body = {"store_id": str(kmg.id), "period": "daily", "date": "2026-10-04", "locale": "en"}
    s = (await seeded.client.post("/api/v1/reports/summaries/generate", json=body, headers=h)).json()
    assert s["source"] == "gemini" and s["headline"] == "Busy Sunday" and s["model"] == "gemini/gemini-3.8-flash"
    assert calls[0]["alias"] == "summary" and calls[0]["kw"]["response_format"]["type"] == "json_schema"
    sent = calls[0]["messages"][1]["content"]
    assert "entries" in sent and "base64" not in sent
    again = (await seeded.client.post("/api/v1/reports/summaries/generate", json=body, headers=h)).json()
    assert again["headline"] == "Busy Sunday" and len(calls) == 1  # served from the LLM cache
    async with seeded.ctx.db.session() as sess:
        assert (await sess.execute(select(func.count()).select_from(LLMCache))).scalar_one() == 1
        usage = (await sess.execute(select(LLMUsage))).scalars().all()
        assert sum(u.requests for u in usage) == 1 and usage[0].input_tokens == 50
        rows = (await sess.execute(select(Summary).where(Summary.store_id == kmg.id, Summary.period == "daily", Summary.locale == "en"))).scalars().all()
        assert len(rows) == 1  # upserted per (store, period, start, locale)

    async def broken(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        return _resp("{not valid json")

    seeded.ctx.llm._acompletion = broken  # type: ignore[method-assign]
    s = (await seeded.client.post("/api/v1/reports/summaries/generate", json={**body, "date": "2026-10-03"}, headers=h)).json()
    assert s["source"] == "template"


async def test_due_summaries_job(harness: Harness, world: World) -> None:
    # 06:30 local in Asia/Jakarta, Monday -> daily for yesterday + weekly for last week.
    now = datetime.fromisoformat("2026-10-04T23:30:00+00:00")
    assert await run_due_summaries(harness.ctx, now=now) == 4  # 2 stores x (daily + weekly)
    assert await run_due_summaries(harness.ctx, now=now) == 0  # idempotent
    early = datetime.fromisoformat("2026-10-05T22:30:00+00:00")  # 05:30 local next day: before summary time
    assert await run_due_summaries(harness.ctx, now=early) == 0
    async with harness.ctx.db.session() as s:
        rows = (await s.execute(select(Summary).order_by(Summary.period))).scalars().all()
    assert {(r.period, r.period_start.isoformat()) for r in rows} == {("daily", "2026-10-04"), ("weekly", "2026-09-28")}


# ------------------------------------------------------------------ chat
async def test_chat_fallback_answers(seeded: Harness) -> None:
    h = await seeded.headers("manager.kemang@demo.local", locale="id")
    kmg = await _kemang(seeded)
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "Jam berapa paling ramai minggu ini?"}]}, headers=h)
    body = r.json()
    assert r.status_code == 200 and body["source"] == "fallback" and body["model"] is None
    assert body["tool_calls"][0]["name"] == "get_peak_hours"
    assert body["answer"].startswith("Jam paling ramai") or "Belum ada data" in body["answer"]
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "How many visitors today?"}], "locale": "en"}, headers=h)
    assert "today" in r.json()["answer"] and r.json()["tool_calls"][0]["name"] == "get_traffic"
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "Write me a poem"}]}, headers={**h, "Accept-Language": "en"})
    assert "unavailable" in r.json()["answer"] and r.json()["tool_calls"] == []


async def test_chat_fallback_covers_common_questions(seeded: Harness) -> None:
    owner = await seeded.headers(OWNER)
    kmg = await _kemang(seeded)

    async def ask(*questions: str, locale: str = "id", headers: dict[str, str] = owner) -> dict[str, Any]:
        messages = [{"role": "user", "content": q} for q in questions]
        r = await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": messages, "locale": locale}, headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["source"] == "fallback"
        return body

    def tools(body: dict[str, Any]) -> list[str]:
        return [c["name"] for c in body["tool_calls"]]

    body = await ask("Berapa rata-rata waktu antre kemarin?")
    assert tools(body) == ["get_queue_stats"] and body["tool_calls"][0]["arguments"] == {"period": "yesterday"}
    assert "antre" in body["answer"].lower() and "tidak tersedia" not in body["answer"]
    body = await ask("Zona mana yang waktu tinggalnya paling lama hari ini?")
    assert tools(body) == ["get_dwell"]
    body = await ask("Berapa pelanggan yang datang hari ini dibanding minggu lalu?")
    assert tools(body) == ["get_traffic"] and "minggu lalu" in body["answer"]
    body = await ask("How many visitors yesterday compared to the day before?", locale="en")
    assert tools(body) == ["get_traffic"] and "the day before" in body["answer"]
    body = await ask("Bagaimana performa staf kemarin?")
    assert tools(body) == ["get_workforce_summary"] and "agregat" in body["answer"]
    body = await ask("Bagaimana performa staf kemarin?", headers=await seeded.headers("analyst@demo.local"))
    assert tools(body) == [] and "izin" in body["answer"]  # analyst lacks reports.workforce
    body = await ask("Ada kejadian apa saja minggu ini?")
    assert tools(body) == ["get_events_summary"]
    body = await ask("Berapa okupansi puncak hari ini?")
    assert tools(body) == ["get_occupancy"]
    body = await ask("Jam buka toko?")
    assert tools(body) == ["get_store_info"] and "07:00" in body["answer"]
    body = await ask("Berapa pengunjung dan antrean kemarin?")
    assert tools(body) == ["get_queue_stats", "get_traffic"]
    body = await ask("Berapa rata-rata waktu antre kemarin?", "kalau minggu lalu?")
    assert tools(body) == ["get_queue_stats"] and body["tool_calls"][0]["arguments"] == {"period": "last_week"}
    body = await ask("halo")
    assert tools(body) == [] and "Contoh" in body["answer"]


async def test_chat_rbac(seeded: Harness) -> None:
    async with seeded.ctx.db.session() as s:
        snp = (await s.execute(select(Store).where(Store.code == "JKT-SNP"))).scalar_one()
    mk = await seeded.headers("manager.kemang@demo.local")
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(snp.id), "messages": [{"role": "user", "content": "hi"}]}, headers=mk)
    assert r.status_code == 403 and r.json()["error"]["code"] == "store_forbidden"
    hr = await seeded.headers("hr@demo.local")
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(snp.id), "messages": [{"role": "user", "content": "hi"}]}, headers=hr)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(snp.id), "messages": [{"role": "user", "content": "x"}] * 21}, headers=await seeded.headers(OWNER))
    assert r.status_code == 422


async def test_chat_with_mocked_tool_calls(seeded: Harness) -> None:
    kmg = await _kemang(seeded)
    seeded.ctx.settings.gemini_api_key = SecretStr("k")  # type: ignore[misc]
    seen: list[dict[str, Any]] = []
    script = iter(
        [
            _resp(tool_calls=[{"name": "get_traffic", "arguments": {"period": "yesterday", "bucket": "1h", "store_id": "someone-else"}}]),
            _resp(tool_calls=[{"name": "get_workforce_summary", "arguments": {"period": "yesterday"}}]),
            _resp(content="Kemarin ada banyak pengunjung."),
        ]
    )

    async def fake(alias: str, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        seen.append({"messages": messages, "kw": kw})
        return next(script)

    seeded.ctx.llm._acompletion = fake  # type: ignore[method-assign]
    analyst = await seeded.headers("analyst@demo.local")
    r = await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "Berapa pengunjung kemarin?"}], "locale": "id"}, headers=analyst)
    body = r.json()
    assert body["source"] == "gemini" and body["answer"] == "Kemarin ada banyak pengunjung."
    assert [t["name"] for t in body["tool_calls"]] == ["get_traffic", "get_workforce_summary"]
    assert "entries=" in body["tool_calls"][0]["result_summary"]
    assert body["tool_calls"][1]["result_summary"] == "tool get_workforce_summary is not available"  # analyst lacks reports.workforce
    tools = [t["function"]["name"] for t in seen[0]["kw"]["tools"]]
    assert "get_workforce_summary" not in tools and "get_traffic" in tools
    system = seen[0]["messages"][0]["content"]
    assert "Kopi Senja - Kemang" in system and "Asia/Jakarta" in system and "Bahasa Indonesia" in system
    tool_msg = next(m for m in seen[1]["messages"] if m["role"] == "tool")
    data = json.loads(tool_msg["content"])
    assert data["period"] == "yesterday" and data["entries"] > 0  # bound to Kemang regardless of arguments
    owner = await seeded.headers(OWNER)
    script = iter([_resp(content="ok")])
    seen.clear()
    await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "staff?"}]}, headers=owner)
    assert "get_workforce_summary" in [t["function"]["name"] for t in seen[0]["kw"]["tools"]]


async def test_chat_falls_back_when_budget_exhausted(seeded: Harness) -> None:
    kmg = await _kemang(seeded)
    seeded.ctx.settings.gemini_api_key = SecretStr("k")  # type: ignore[misc]
    seeded.ctx.settings.llm_daily_request_budget = 0  # type: ignore[misc]

    async def never(*a: Any, **k: Any) -> dict[str, Any]:
        raise AssertionError("must not be called")

    seeded.ctx.llm._acompletion = never  # type: ignore[method-assign]
    h = await seeded.headers(OWNER)
    body = (await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "busiest hour this week?"}], "locale": "en"}, headers=h)).json()
    assert body["source"] == "fallback" and body["answer"].startswith("The busiest hour")


async def test_chat_provider_error_falls_back(seeded: Harness) -> None:
    kmg = await _kemang(seeded)
    seeded.ctx.settings.gemini_api_key = SecretStr("k")  # type: ignore[misc]

    async def boom(*a: Any, **k: Any) -> dict[str, Any]:
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    seeded.ctx.llm._acompletion = boom  # type: ignore[method-assign]
    h = await seeded.headers(OWNER)
    body = (await seeded.client.post("/api/v1/chat", json={"store_id": str(kmg.id), "messages": [{"role": "user", "content": "anything"}], "locale": "en"}, headers=h)).json()
    assert body["source"] == "fallback" and "unavailable" in body["answer"]


# ------------------------------------------------------------------ gateway gates
def test_privacy_gate() -> None:
    privacy_check([{"role": "user", "content": json.dumps({"entries": 120, "zones": ["Bar"]})}])
    for bad in (
        [{"role": "user", "content": "data:image/jpeg;base64,/9j/4AAQSkZJRg=="}],
        [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://x/y.jpg"}}]}],
        [{"role": "user", "content": "A" * 400}],
        [{"role": "user", "content": {"jpeg_b64": "abc"}}],
        [{"role": "user", "content": b"\xff\xd8"}],
    ):
        with pytest.raises(LLMPrivacyError):
            privacy_check(bad)


async def test_gateway_refuses_without_key_and_blocks_media(harness: Harness) -> None:
    gw: LLMGateway = harness.ctx.llm
    with pytest.raises(LLMUnavailable):
        await gw.complete("chat", [{"role": "user", "content": "hi"}])
    harness.ctx.settings.gemini_api_key = SecretStr("k")  # type: ignore[misc]

    async def never(*a: Any, **k: Any) -> dict[str, Any]:
        raise AssertionError("privacy gate must stop the call")

    gw._acompletion = never  # type: ignore[method-assign]
    with pytest.raises(LLMPrivacyError):
        await gw.complete("chat", [{"role": "user", "content": "data:image/png;base64,iVBORw0KGgo="}])
    with pytest.raises(LLMUnavailable):
        await gw.complete("chat", [{"role": "user", "content": "hi"}], gemini_enabled=False)
    cfg = gw.router_config()
    assert {m["model_name"] for m in cfg["model_list"]} == {"summary", "rules", "chat", "fallback"}
    assert cfg["fallbacks"] == [{"summary": ["fallback"]}, {"rules": ["fallback"]}, {"chat": ["fallback"]}]
    assert {m["model_name"]: m["litellm_params"]["model"] for m in cfg["model_list"]}["fallback"] == "gemini/gemini-2.5-flash"
