"""Shared fixtures: SQLite + local storage + SQL analytics + fake NATS, dev-mode auth."""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import get_settings, reset_settings_cache

from .fakes import FakeBus

TEST_SECRET = "test-secret-key-0123456789abcdef0123456789"
FIXED_NOW = datetime(2026, 10, 5, 10, 0, tzinfo=UTC)  # 17:00 in Asia/Jakarta


def base_env(tmp: Path, db_file: Path | None = None) -> dict[str, str]:
    db = db_file or (tmp / "test.db")
    return {
        "CCTV_ENV": "test",
        "CCTV_DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}",
        "CCTV_STORAGE_BACKEND": "local",
        "CCTV_STORAGE_LOCAL_PATH": str(tmp / "media"),
        "CCTV_AUTH_MODE": "dev",
        "CCTV_ANALYTICS_BACKEND": "sql",
        "CCTV_SECRET_KEY": TEST_SECRET,
        "CCTV_CONFIG_CHANGED_DEBOUNCE_SECONDS": "0.05",
        "CCTV_PUBLIC_WEB_URL": "http://web.test",
        "CCTV_LOG_LEVEL": "WARNING",
        "CCTV_NATS_URL": "",
        "CCTV_GEMINI_API_KEY": "",
        "CCTV_BOOTSTRAP_ADMIN_EMAIL": "",
        "CCTV_LIVE_RENEW_SECONDS": "0.2",
        "CCTV_DISPATCHER_POLL_SECONDS": "0.05",
    }


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    values = base_env(tmp_path)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in ("CCTV_TELEGRAM_BOT_TOKEN", "CCTV_SMTP_HOST", "CCTV_WHATSAPP_TOKEN", "CCTV_OIDC_ISSUER", "CCTV_OIDC_JWKS_URL"):
        monkeypatch.delenv(key, raising=False)
    reset_settings_cache()
    yield values
    reset_settings_cache()


@pytest.fixture
def bus() -> FakeBus:
    return FakeBus()


@dataclass
class Harness:
    app: Any
    ctx: Any
    bus: FakeBus
    client: httpx.AsyncClient
    tokens: dict[str, str] = field(default_factory=dict)

    async def headers(self, email: str, locale: str = "en") -> dict[str, str]:
        if email not in self.tokens:
            r = await self.client.post("/api/v1/auth/dev-login", json={"email": email})
            assert r.status_code == 200, r.text
            self.tokens[email] = r.json()["access_token"]
        return {"Authorization": f"Bearer {self.tokens[email]}", "Accept-Language": locale}


@pytest.fixture
async def harness(env: dict[str, str], bus: FakeBus) -> AsyncIterator[Harness]:
    from app.main import create_app

    app = create_app(bus=bus)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield Harness(app=app, ctx=app.state.ctx, bus=bus, client=client)


# ------------------------------------------------------------------ data factories
@dataclass
class World:
    """Org with two stores (A, B in region R) and users for every role."""

    org_id: uuid.UUID
    region_id: uuid.UUID
    store_a: uuid.UUID
    store_b: uuid.UUID
    users: dict[str, str]


async def make_world(h: Harness) -> World:
    from app.models import Organization, Region, RoleAssignment, Store, User
    from app.services.org_settings import default_org_settings
    from app.services.rule_store import add_template_rules

    async with h.ctx.db.session() as s:
        org = Organization(id=uuid.uuid4(), name="Test Org", default_locale="id", settings=default_org_settings())
        s.add(org)
        await s.flush()
        region = Region(id=uuid.uuid4(), org_id=org.id, name="Region 1")
        s.add(region)
        await s.flush()
        stores = []
        for name, code in (("Store A", "A"), ("Store B", "B")):
            st = Store(
                id=uuid.uuid4(), org_id=org.id, region_id=region.id, name=name, code=code, timezone="Asia/Jakarta",
                opening_hours=[{"days": [0, 1, 2, 3, 4, 5, 6], "start": "07:00", "end": "22:00"}], capacity=40,
            )
            s.add(st)
            stores.append(st)
        await s.flush()
        for st in stores:
            add_template_rules(s, org_id=org.id, store_id=st.id, locale="en")
        users = {
            "owner": ("owner@t.local", "owner", "org", org.id),
            "area": ("area@t.local", "area_manager", "region", region.id),
            "manager_a": ("manager.a@t.local", "store_manager", "store", stores[0].id),
            "manager_b": ("manager.b@t.local", "store_manager", "store", stores[1].id),
            "hr": ("hr@t.local", "hr_viewer", "org", org.id),
            "analyst": ("analyst@t.local", "analyst", "org", org.id),
            "admin": ("admin@t.local", "admin", "org", org.id),
        }
        for _, (email, role, scope_type, scope_id) in users.items():
            u = User(id=uuid.uuid4(), org_id=org.id, email=email, name=email.split("@")[0], locale="en", is_active=True, invited=True)
            s.add(u)
            await s.flush()
            s.add(RoleAssignment(id=uuid.uuid4(), user_id=u.id, role=role, scope_type=scope_type, scope_id=scope_id))
        await s.commit()
        return World(org.id, region.id, stores[0].id, stores[1].id, {k: v[0] for k, v in users.items()})


@pytest.fixture
async def world(harness: Harness) -> World:
    return await make_world(harness)


async def make_device(h: Harness, store_id: uuid.UUID, name: str = "edge") -> tuple[str, dict[str, Any]]:
    owner = await h.headers("owner@t.local")
    r = await h.client.post(f"/api/v1/stores/{store_id}/edge-devices", json={"name": name}, headers=owner)
    assert r.status_code == 201, r.text
    body = r.json()
    return body["token"], body


async def make_camera(h: Harness, store_id: uuid.UUID, name: str = "CAM-1", url: str = "rtsp://admin:secret@10.0.0.5/stream1") -> dict[str, Any]:
    owner = await h.headers("owner@t.local")
    r = await h.client.post("/api/v1/cameras", json={"store_id": str(store_id), "name": name, "stream_url": url}, headers=owner)
    assert r.status_code == 201, r.text
    return r.json()


async def make_zone(h: Harness, camera_id: str, name: str, ztype: str, points: list[list[float]], **extra: Any) -> dict[str, Any]:
    owner = await h.headers("owner@t.local")
    body = {"camera_id": camera_id, "name": name, "type": ztype, "points": points, **extra}
    r = await h.client.post("/api/v1/zones", json=body, headers=owner)
    assert r.status_code == 201, r.text
    return r.json()


SQUARE = [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]]


def event_message(store_id: Any, event_id: Any, action: str = "opened", device_id: str = "edge-x", **overrides: Any) -> dict[str, Any]:
    started = overrides.pop("started_at", (datetime.now(UTC) - timedelta(minutes=5)).isoformat())
    triggered = overrides.pop("triggered_at", (datetime.now(UTC) - timedelta(minutes=2)).isoformat())
    ev = {
        "event_id": str(event_id),
        "action": action,
        "type": "phone_use",
        "severity": "medium",
        "subject": "employee",
        "track_id": "bar:7",
        "started_at": started,
        "triggered_at": triggered,
        "confidence": 0.9,
    }
    if action == "closed":
        ev.setdefault("ended_at", datetime.now(UTC).isoformat())
        ev.setdefault("duration_seconds", 300)
    ev.update(overrides)
    return {"kind": "event", "msg_id": str(uuid.uuid4()), "store_id": str(store_id), "device_id": device_id, "event": ev}


# ------------------------------------------------------------------ seeded demo database (session template)
@pytest.fixture(scope="session")
def seeded_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("seeded")
    values = base_env(tmp, tmp / "seeded.db")
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    reset_settings_cache()
    try:
        from app.context import build_context
        from app.seed.demo import seed_demo

        async def run() -> None:
            ctx = await build_context(get_settings(), bus=FakeBus(connected=False))
            await ctx.db.create_all(include_analytics=True)
            await ctx.storage.start()
            await seed_demo(ctx, history_days=2, now=FIXED_NOW, out=lambda _m: None)
            await ctx.db.dispose()

        asyncio.run(run())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        reset_settings_cache()
    con = sqlite3.connect(tmp / "seeded.db")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return tmp


@pytest.fixture
async def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seeded_template: Path, bus: FakeBus) -> AsyncIterator[Harness]:
    shutil.copyfile(seeded_template / "seeded.db", tmp_path / "test.db")
    shutil.copytree(seeded_template / "media", tmp_path / "media")
    values = base_env(tmp_path)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    reset_settings_cache()
    from app.main import create_app

    app = create_app(bus=bus)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield Harness(app=app, ctx=app.state.ctx, bus=bus, client=client)
    reset_settings_cache()
