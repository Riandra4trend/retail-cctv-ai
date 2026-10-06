"""End-to-end: the real edge pipeline feeding the real backend.

1. Seed the demo café into a fresh in-process backend (SQLite, local storage, SQL analytics,
   dev auth, in-memory bus).
2. Fetch the edge configuration with the demo device token (ETag + 304 included).
3. Run the edge ``Runtime`` on that configuration (simulated cameras, detection, tracking, roles,
   activity, phone, zones, lines, rules, clips) with forced anomalies.
4. Deliver every message and media file through the edge's own durable outbox, ``Forwarder``
   and ``HttpTransport`` – exactly the production code path.
5. Verify the results through the public API, as a store owner would see them: events with
   blurred clips and snapshots, alert deliveries, signed media streaming, traffic, dwell,
   occupancy, heatmaps, workforce aggregates and camera health.

Run from the repo root with an environment that has contracts, edge and backend installed::

    .venv/Scripts/python -m pytest e2e -q          (Windows)
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
SIM_MINUTES = 12.0
TZ = ZoneInfo("Asia/Jakarta")


def _load_fake_bus() -> Any:
    spec = importlib.util.spec_from_file_location("backend_test_fakes", ROOT / "backend" / "tests" / "fakes.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.FakeBus


def _sim_start() -> float:
    """Yesterday 10:00 store-local: always in the past, inside opening hours and the morning shift."""
    day = (datetime.now(TZ) - timedelta(days=1)).date()
    return datetime.combine(day, time(10, 0), tzinfo=TZ).timestamp()


@pytest.fixture
def backend_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values = {
        "CCTV_ENV": "test",
        "CCTV_DATABASE_URL": f"sqlite+aiosqlite:///{(tmp_path / 'e2e.db').as_posix()}",
        "CCTV_STORAGE_BACKEND": "local",
        "CCTV_STORAGE_LOCAL_PATH": str(tmp_path / "media"),
        "CCTV_AUTH_MODE": "dev",
        "CCTV_ANALYTICS_BACKEND": "sql",
        "CCTV_SECRET_KEY": "e2e-secret-key-0123456789abcdef0123456789",
        "CCTV_NATS_URL": "",
        "CCTV_GEMINI_API_KEY": "",
        "CCTV_BOOTSTRAP_ADMIN_EMAIL": "",
        "CCTV_LOG_LEVEL": "WARNING",
        "CCTV_PUBLIC_WEB_URL": "http://web.test",
        "CCTV_DISPATCHER_POLL_SECONDS": "0.05",
    }
    for key in ("CCTV_TELEGRAM_BOT_TOKEN", "CCTV_SMTP_HOST", "CCTV_WHATSAPP_TOKEN", "CCTV_OIDC_ISSUER", "CCTV_OIDC_JWKS_URL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    from app.config import reset_settings_cache

    reset_settings_cache()
    yield values
    reset_settings_cache()


async def _seed(fake_bus_cls: Any) -> None:
    from app.config import get_settings
    from app.context import build_context
    from app.seed.demo import seed_demo

    ctx = await build_context(get_settings(), bus=fake_bus_cls(connected=False))
    await ctx.db.create_all(include_analytics=True)
    await ctx.storage.start()
    await seed_demo(ctx, history_days=0, out=lambda _m: None)
    await ctx.db.dispose()


async def test_edge_pipeline_feeds_backend(backend_env: dict[str, str], tmp_path: Path) -> None:
    from cctv_contracts.config import EdgeConfig
    from edge_agent.cli import anomaly_schedule
    from edge_agent.clock import ManualClock
    from edge_agent.outbox.forwarder import Forwarder
    from edge_agent.outbox.store import Outbox
    from edge_agent.outbox.transport import HttpTransport
    from edge_agent.runtime import Runtime
    from edge_agent.settings import Settings
    from edge_agent.sink import OutboxSink

    from app.config import get_settings
    from app.main import create_app

    fake_bus = _load_fake_bus()
    await _seed(fake_bus)
    token = get_settings().demo_edge_token_kemang.get_secret_value()

    app = create_app(bus=fake_bus())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=60) as client:
            # ---- edge configuration -------------------------------------------------------
            auth = {"Authorization": f"Bearer {token}"}
            r = await client.get("/api/v1/edge/config", headers=auth)
            assert r.status_code == 200, r.text
            etag = r.headers.get("ETag")
            assert etag
            assert (await client.get("/api/v1/edge/config", headers={**auth, "If-None-Match": etag})).status_code == 304
            assert (await client.get("/api/v1/edge/config", headers={"Authorization": "Bearer cctv_edge_00000000_wrong"})).status_code == 401
            cfg = EdgeConfig.model_validate(r.json())
            store_id = str(cfg.store.id)
            assert {c.stream_url for c in cfg.cameras} == {"sim://cam_entrance", "sim://cam_bar", "sim://cam_seating"}
            entrance = next(z for z in cfg.zones if z.type.value == "entrance_line")
            assert entrance.in_side == "left", "store interior is left of A->B as seen by cam_entrance"
            assert all(c.homography is not None for c in cfg.cameras), "demo cameras are calibrated"

            # ---- edge runtime wired to the production delivery path -----------------------
            t0 = _sim_start()
            clock = ManualClock(t0)
            settings = Settings(
                detector="sim",
                pose="sim",
                role="color",
                sim_seed=7,
                sim_render_width=640,
                data_dir=tmp_path / "edge",
                transport="http",
                token=token,
                backend_url="http://test",
                activity_model=None,
                reid_model=None,
                face_model=None,
            )
            outbox = Outbox(tmp_path / "edge" / "outbox.db", clock=clock.time)
            ephemeral: list[Any] = []
            sink = OutboxSink(outbox, store_id, ephemeral=ephemeral.append)
            transport = HttpTransport("http://test", token, client=client)
            forwarder = Forwarder(outbox, transport, store_id=store_id, clock=clock.time)
            runtime = Runtime(settings, clock, sink, inline_media=True, system_monitor=False)
            runtime.apply_config(cfg)

            duration = SIM_MINUTES * 60.0
            schedule = anomaly_schedule(duration)
            interval = runtime.tick_interval()
            next_flush = t0 + 30.0

            async def drain() -> None:
                for _ in range(1000):
                    if await forwarder.step() == 0:
                        return

            while clock.time() < t0 + duration:
                t = clock.time()
                while schedule and t - t0 >= schedule[0][0]:
                    _when, kind, kw = schedule.pop(0)
                    if runtime.sim_world is not None:
                        runtime.sim_world.force_anomaly(kind, **kw)
                runtime.tick(t)
                if t >= next_flush:
                    await drain()
                    next_flush += 30.0
                clock.advance(interval)
            runtime.shutdown("e2e_end")
            await drain()
            if ephemeral:
                assert await forwarder.publish_ephemeral(ephemeral[-1])

            stats = forwarder.stats()
            assert stats["auth_error"] is None, stats
            assert outbox.depth() == 0, f"undelivered items: {outbox.depth_by_kind()}"
            assert outbox.dropped == 0, "messages were dropped as undeliverable"
            for kind in ("event", "metrics", "visits", "segments", "crossings", "health", "media"):
                assert stats["sent"].get(kind, 0) > 0, f"no {kind} delivered: {stats['sent']}"

            # ---- what a store owner sees ---------------------------------------------------
            login = await client.post("/api/v1/auth/dev-login", json={"email": "owner@demo.local"})
            assert login.status_code == 200, login.text
            owner = {"Authorization": f"Bearer {login.json()['access_token']}", "Accept-Language": "en"}
            frm = datetime.fromtimestamp(t0 - 3600, TZ).isoformat()
            to = datetime.fromtimestamp(t0 + duration + 3600, TZ).isoformat()
            rng = {"from": frm, "to": to}

            r = await client.get("/api/v1/events", params={"store_ids": store_id, "limit": 200, **rng}, headers=owner)
            assert r.status_code == 200, r.text
            events = r.json()["items"]
            types = {e["type"] for e in events}
            assert {"phone_use", "outside_assigned_zone"} <= types, types
            for e in events:
                assert e["store_name"] and e["title"]
                assert e["camera_id"] is None or e["camera_name"], "event camera must resolve to a seeded camera"
            with_media = [e for e in events if e["clip_status"] == "ready" and e["snapshot_status"] == "ready"]
            assert with_media, [(e["type"], e["clip_status"], e["snapshot_status"]) for e in events]

            phone = next(e for e in events if e["type"] == "phone_use")
            assert phone["subject_role"] == "employee"
            assert phone["zone_id"] or phone["camera_id"]
            detail = (await client.get(f"/api/v1/events/{phone['id']}", headers=owner)).json()
            assert detail["alerts"], "rule actions must create alert deliveries"
            assert any(a["channel"] == "in_app" for a in detail["alerts"])

            ev = with_media[0]
            signed = await client.get(f"/api/v1/events/{ev['id']}/media/clip", headers=owner)
            assert signed.status_code == 200, signed.text
            url = signed.json()["url"]
            path = url.split("http://test", 1)[-1] if url.startswith("http") else url
            head = await client.get(path, headers={"Range": "bytes=0-1023"})
            assert head.status_code in (200, 206), head.text[:200]
            assert head.headers["content-type"].startswith("video/")
            assert len(head.content) > 0
            now = datetime.now(TZ)
            audit_rng = {"from": (now - timedelta(hours=1)).isoformat(), "to": (now + timedelta(hours=1)).isoformat()}
            audit = await client.get("/api/v1/audit-logs", params={"action": "clip.view", **audit_rng}, headers=owner)
            assert audit.status_code == 200 and audit.json()["items"], "clip views must be audit-logged"

            # Workflow round trip.
            ack = await client.post(f"/api/v1/events/{phone['id']}/transition", json={"to": "acknowledged"}, headers=owner)
            assert ack.status_code == 200, ack.text
            fp = await client.post(
                f"/api/v1/events/{phone['id']}/transition",
                json={"to": "false_positive", "false_positive_reason": "pos_tablet", "comment": "e2e"},
                headers=owner,
            )
            assert fp.status_code == 200, fp.text
            ds = await client.get("/api/v1/dataset/items", params={"store_id": store_id}, headers=owner)
            assert ds.status_code == 200 and any(i["event_id"] == phone["id"] for i in ds.json()["items"])

            # Analytics fed by the edge rollups / visits / crossings / heatmaps / segments.
            traffic = (await client.get("/api/v1/analytics/traffic", params={"store_ids": store_id, "bucket": "15m", **rng}, headers=owner)).json()
            entries = sum(t["entries"] for t in traffic["totals"])
            exits = sum(t["exits"] for t in traffic["totals"])
            # The simulated store starts empty, so a swapped line direction would show more exits.
            assert entries > 0 and entries > exits, traffic
            dwell = (await client.get("/api/v1/analytics/dwell", params={"store_id": store_id, **rng}, headers=owner)).json()
            assert any(z["visits"] > 0 and z["median_seconds"] is not None for z in dwell["zones"]), dwell
            occ = (await client.get("/api/v1/analytics/occupancy", params={"store_id": store_id, "bucket": "15m", **rng}, headers=owner)).json()
            assert occ["points"] and max(p["max"] for p in occ["points"]) > 0, occ
            floor_id = str(cfg.store.floors[0].id)
            heat = (await client.get("/api/v1/analytics/heatmap", params={"floor_id": floor_id, "role": "customer", **rng}, headers=owner)).json()
            assert heat["cells"] and heat["total_person_seconds"] > 0
            wf = await client.get("/api/v1/reports/workforce", params={"store_id": store_id, "group_by": "zone", **rng}, headers=owner)
            assert wf.status_code == 200, wf.text
            assert wf.json()["totals"]["employee_seconds"] > 0
            assert wf.json()["aggregate_only"] is True
            queues = (await client.get("/api/v1/analytics/queues", params={"store_id": store_id, "bucket": "15m", **rng}, headers=owner)).json()
            assert queues["zones"]

            health = (await client.get("/api/v1/health/cameras", params={"store_ids": store_id}, headers=owner)).json()
            assert len(health) == 3 and all(h["width"] for h in health), health
            dash = await client.get(f"/api/v1/stores/{store_id}/dashboard", headers=owner)
            assert dash.status_code == 200, dash.text
