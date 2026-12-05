"""Seeder idempotency, migrations, ClickHouse store (fake client) and unit-level helpers."""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cctv_contracts.messages import MetricPoint

from app.config import BACKEND_ROOT, Settings
from app.errors import Forbidden
from app.logging import ScrubFilter, scrub
from app.services import edge_tokens
from app.services.analytics.base import bucket_start, iter_buckets, merge_rollups, percentile, RollupRow
from app.services.analytics.clickhouse_ddl import ddl_statements, schema_sql
from app.services.analytics.clickhouse_store import ClickHouseAnalyticsStore
from app.services.event_text import event_title
from app.services.media_tokens import MediaSigner
from app.services.secrets import decrypt, encrypt, mask_target, mask_url

from .conftest import FIXED_NOW, Harness
from .fakes import FakeBus

TABLES = ("organizations", "stores", "cameras", "zones", "zone_versions", "shifts", "rules", "edge_devices", "users", "role_assignments", "events", "alert_deliveries", "metric_rollups", "zone_visits", "activity_segments", "line_crossings", "heatmap_cells", "table_sessions", "summaries", "manual_counts")


def _counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(db)
    try:
        return {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in TABLES}
    finally:
        con.close()


async def test_seed_demo_is_idempotent(env: dict[str, str], tmp_path: Path) -> None:
    from app.config import get_settings
    from app.context import build_context
    from app.seed.demo import seed_demo

    ctx = await build_context(get_settings(), bus=FakeBus(connected=False))
    await ctx.db.create_all(include_analytics=True)
    await ctx.storage.start()
    first = await seed_demo(ctx, history_days=1, now=FIXED_NOW, out=lambda _m: None)
    counts1 = _counts(tmp_path / "test.db")
    second = await seed_demo(ctx, history_days=1, now=FIXED_NOW, out=lambda _m: None)
    counts2 = _counts(tmp_path / "test.db")
    await ctx.db.dispose()
    assert first["stores"] == second["stores"]
    assert counts1 == counts2
    assert counts1["stores"] == 2 and counts1["cameras"] == 6 and counts1["users"] == 7 and counts1["edge_devices"] == 2
    assert counts1["zones"] == 26 and counts1["shifts"] == 8 and counts1["metric_rollups"] > 10_000 and counts1["events"] > 0
    con = sqlite3.connect(tmp_path / "test.db")
    rules = {r[0] for r in con.execute("select template from rules")}
    assert {"queue_long", "work_zone_unstaffed", "customer_in_staff_area", "employee_phone_use"} <= rules
    roles = {r[0] for r in con.execute("select role from role_assignments")}
    assert roles == {"owner", "area_manager", "store_manager", "hr_viewer", "analyst", "admin"}
    con.close()
    assert edge_tokens.parse_token("cctv_edge_demokmg0_kemang-dev-only-change-me") == ("demokmg0", "kemang-dev-only-change-me")


async def test_seed_demo_keeps_user_camera_and_zone_edits(env: dict[str, str], tmp_path: Path) -> None:
    """Re-running the seed (every `compose --profile demo up`) must not undo web-app changes; --reset does."""
    from sqlalchemy import select

    from cctv_contracts.demo import DEMO_SCENE

    from app.config import get_settings
    from app.context import build_context
    from app.models import Camera, Store, Zone
    from app.seed.demo import seed_demo

    phone_url = "rtsp://mediamtx:8554/kasir"
    masks = [[[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]]]
    dcam = DEMO_SCENE.cameras[1]
    ctx = await build_context(get_settings(), bus=FakeBus(connected=False))
    await ctx.db.create_all(include_analytics=True)
    await ctx.storage.start()
    try:
        first = await seed_demo(ctx, history_days=0, now=FIXED_NOW, out=lambda _m: None)
        kemang = uuid.UUID(first["stores"]["kemang"])

        async def camera() -> Camera:
            async with ctx.db.session() as s:
                return (await s.execute(select(Camera).where(Camera.store_id == kemang, Camera.name == dcam.name))).scalar_one()

        async def zones(cam_id: uuid.UUID) -> list[Zone]:
            async with ctx.db.session() as s:
                return list((await s.execute(select(Zone).where(Zone.camera_id == cam_id).order_by(Zone.name))).scalars())

        cam = await camera()
        zs = await zones(cam.id)
        assert len(zs) >= 2 and all(z.active for z in zs)
        deleted, edited = zs[0], zs[1]
        async with ctx.db.session() as s:
            row = await s.get(Camera, cam.id)
            assert row is not None
            row.stream_url_enc = encrypt(phone_url)
            row.stream_url_masked = mask_url(phone_url)
            row.enabled = False
            row.analysis_fps = 2.0
            row.privacy_masks = masks
            row.calibration = None
            z_del, z_edit = await s.get(Zone, deleted.id), await s.get(Zone, edited.id)
            assert z_del is not None and z_edit is not None
            z_del.active = False
            z_edit.points = [[0.0, 0.0], [0.5, 0.0], [0.5, 0.5]]
            z_edit.version = 2
            await s.commit()

        second = await seed_demo(ctx, history_days=0, now=FIXED_NOW, out=lambda _m: None)
        assert second["stores"] == first["stores"]
        kept = await camera()
        assert decrypt(kept.stream_url_enc) == phone_url and kept.stream_url_masked == phone_url
        assert kept.enabled is False and kept.analysis_fps == 2.0 and kept.privacy_masks == masks and kept.calibration is None
        after = {z.id: z for z in await zones(cam.id)}
        assert set(after) == {z.id for z in zs}  # the deleted zone was not re-created
        assert after[deleted.id].active is False
        assert after[edited.id].points == [[0.0, 0.0], [0.5, 0.0], [0.5, 0.5]] and after[edited.id].version == 2

        await seed_demo(ctx, history_days=0, reset=True, now=FIXED_NOW, out=lambda _m: None)
        async with ctx.db.session() as s:
            store = (await s.execute(select(Store).where(Store.name == "Kopi Senja - Kemang", Store.deleted_at.is_(None)))).scalar_one()
            fresh = (await s.execute(select(Camera).where(Camera.store_id == store.id, Camera.name == dcam.name))).scalar_one()
            assert decrypt(fresh.stream_url_enc) == f"sim://{dcam.key}"
            assert fresh.enabled is True and fresh.analysis_fps == 5.0 and fresh.privacy_masks == [] and fresh.calibration is not None
    finally:
        await ctx.db.dispose()


async def test_demo_edge_token_authenticates(seeded: Harness) -> None:
    r = await seeded.client.get("/api/v1/edge/config", headers={"Authorization": "Bearer cctv_edge_demokmg0_kemang-dev-only-change-me"})
    assert r.status_code == 200
    cfg = r.json()
    assert cfg["store"]["name"] == "Kopi Senja - Kemang" and {c["stream_url"] for c in cfg["cameras"]} == {"sim://cam_entrance", "sim://cam_bar", "sim://cam_seating"}
    assert all(c["homography"] for c in cfg["cameras"]) and len(cfg["shifts"]) == 4


def test_alembic_upgrade_matches_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.config import reset_settings_cache
    from app.models import Base
    from app.services.analytics.sql_tables import analytics_metadata

    db = tmp_path / "mig.db"
    monkeypatch.setenv("CCTV_DATABASE_URL", f"sqlite+aiosqlite:///{db.as_posix()}")
    monkeypatch.setenv("CCTV_ANALYTICS_BACKEND", "sql")
    reset_settings_cache()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), [Base.metadata, analytics_metadata])
    assert diff == []
    command.downgrade(cfg, "base")
    with engine.connect() as conn:
        names = {r[0] for r in conn.exec_driver_sql("select name from sqlite_master where type='table'")}
    assert names == {"alembic_version"}
    engine.dispose()
    reset_settings_cache()


def test_clickhouse_schema_file_in_sync() -> None:
    path = BACKEND_ROOT.parent / "infra" / "clickhouse" / "init" / "001_schema.sql"
    assert path.read_text(encoding="utf-8") == schema_sql("cctv")
    stmts = ddl_statements("cctv")
    assert stmts[0] == "CREATE DATABASE IF NOT EXISTS cctv"
    for table in ("metric_rollups", "zone_visits", "activity_segments", "line_crossings", "heatmap_cells", "table_sessions"):
        ddl = next(s for s in stmts if f"cctv.{table}" in s)
        assert "ENGINE = MergeTree" in ddl and "PARTITION BY toYYYYMM(" in ddl and "ORDER BY (store_id, " in ddl and "TTL " in ddl


class FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.result_rows = rows


class FakeCH:
    def __init__(self, rows: list[list[tuple[Any, ...]]] | None = None) -> None:
        self.commands: list[str] = []
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.inserts: list[dict[str, Any]] = []
        self.rows = list(rows or [])

    async def command(self, sql: str, parameters: Any = None, settings: Any = None) -> None:
        self.commands.append(sql)

    async def query(self, sql: str, parameters: dict[str, Any] | None = None) -> FakeResult:
        self.queries.append((sql, parameters or {}))
        return FakeResult(self.rows.pop(0) if self.rows else [])

    async def insert(self, table: str, data: list[list[Any]], column_names: list[str], settings: dict[str, Any] | None = None) -> None:
        self.inserts.append({"table": table, "data": data, "columns": column_names, "settings": settings})

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def _ch(fake: FakeCH) -> ClickHouseAnalyticsStore:
    return ClickHouseAnalyticsStore(host="ch", port=8123, username="u", password="p", database="cctv", client=fake)


async def test_clickhouse_store_ddl_inserts_and_queries() -> None:
    store_id, zone_id = uuid.uuid4(), uuid.uuid4()
    fake = FakeCH(rows=[[(store_id, None, "entries", 1759510800, 12.0, 12.0, 4, 5.0, 1.0)], [(zone_id, 10, [30.0, 90.0], 45.0)]])
    ch = _ch(fake)
    await ch.start()
    assert len(fake.commands) == 7 and fake.commands[0].startswith("CREATE DATABASE")
    msg_id = uuid.uuid4()
    point = MetricPoint(ts=datetime(2026, 10, 4, 3, 0, tzinfo=UTC), metric="entries", sum=3, avg=3, samples=60)
    assert await ch.insert_metrics(store_id, 60, [point], msg_id) == 1
    ins = fake.inserts[0]
    assert ins["table"] == "cctv.metric_rollups" and ins["settings"] == {"insert_deduplication_token": str(msg_id)}
    assert ins["columns"][:4] == ["store_id", "ts", "bucket_seconds", "metric"] and ins["data"][0][1].tzinfo is None
    rows = await ch.rollups(store_ids=[store_id], metrics=["entries"], start=datetime(2026, 10, 3, tzinfo=UTC), end=datetime(2026, 10, 5, tzinfo=UTC), bucket="1h", tz="Asia/Jakarta", store_level=True)
    sql, params = fake.queries[0]
    assert "toStartOfHour(toTimeZone(ts, 'Asia/Jakarta'))" in sql and "zone_id IS NULL" in sql and params["metrics"] == ["entries"]
    assert rows[0].ts == datetime.fromtimestamp(1759510800, UTC) and rows[0].sum == 12.0 and rows[0].avg == 3.0
    stats = await ch.visit_stats(store_id=store_id, start=datetime(2026, 10, 3, tzinfo=UTC), end=datetime(2026, 10, 4, tzinfo=UTC), zone_ids=[zone_id], role="customer")
    sql, params = fake.queries[1]
    assert "quantilesExactInclusive(0.5, 0.9)(duration_seconds)" in sql and "GROUP BY zone_id" in sql and params["role"] == "customer"
    assert stats[0].visits == 10 and stats[0].median_seconds == 30.0 and stats[0].p90_seconds == 90.0
    await ch.rollups(store_ids=[store_id], metrics=["entries"], start=datetime(2026, 10, 3, tzinfo=UTC), end=datetime(2026, 10, 5, tzinfo=UTC), bucket="1d", tz="Asia/Jakarta")
    assert "toStartOfDay(toTimeZone(ts, 'Asia/Jakarta'))" in fake.queries[2][0]
    with pytest.raises(ValueError):
        await ch.rollups(store_ids=[store_id], metrics=["entries"], start=datetime(2026, 10, 3, tzinfo=UTC), end=datetime(2026, 10, 5, tzinfo=UTC), bucket="1h", tz="Not/AZone'; DROP")
    await ch.purge_before(store_ids=[store_id], before=datetime(2026, 1, 1, tzinfo=UTC))
    assert len([q for q in fake.queries if q[0].startswith("SELECT count()")]) == 6


def test_clickhouse_settings_from_url() -> None:
    s = Settings(clickhouse_url="https://reader:pw@ch.example:9443/analytics", secret_key="x" * 40)
    assert (s.clickhouse_host, s.clickhouse_port, s.clickhouse_secure, s.clickhouse_user, s.clickhouse_database) == ("ch.example", 9443, True, "reader", "analytics")
    assert s.clickhouse_password is not None and s.clickhouse_password.get_secret_value() == "pw"


def test_config_aliases_and_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CCTV_CORS_ORIGINS", "http://localhost:5173, https://app.example.com")
    monkeypatch.setenv("CCTV_S3_ENDPOINT", "http://seaweedfs:8333")
    monkeypatch.setenv("CCTV_PUBLIC_BASE_URL", "https://api.example.com")
    monkeypatch.setenv("CCTV_WEBHOOK_SECRET", "whsec")
    monkeypatch.setenv("CCTV_DATABASE_URL", "postgresql://u:p@db:5432/cctv")
    monkeypatch.setenv("CCTV_TELEGRAM_BOT_TOKEN", "")
    s = Settings()
    assert s.cors_origins == ["http://localhost:5173", "https://app.example.com"]
    assert s.s3_endpoint_url == "http://seaweedfs:8333" and s.public_api_url == "https://api.example.com"
    assert s.webhook_signing_secret is not None and s.webhook_signing_secret.get_secret_value() == "whsec"
    assert s.database_url == "postgresql+asyncpg://u:p@db:5432/cctv" and s.telegram_bot_token is None
    signer = MediaSigner(s)
    token, _ = signer.issue("k", content_type="image/png")
    assert signer.url_for(token).startswith("https://api.example.com/api/v1/media/stream/")
    with pytest.raises(ValueError, match="OIDC"):
        Settings(auth_mode="oidc", secret_key="x" * 40)
    assert Settings(env="production", auth_mode="dev").production_problems()


# ------------------------------------------------------------------ helpers
def test_secrets_and_masking() -> None:
    settings = Settings(secret_key="k" * 40)
    token = encrypt("rtsp://u:p@h/x", settings)
    assert "p@h" not in token and decrypt(token, settings) == "rtsp://u:p@h/x"
    with pytest.raises(ValueError):
        decrypt(token, Settings(secret_key="other" * 10))
    assert mask_url("rtsp://admin:pw@10.0.0.1:554/s1") == "rtsp://***:***@10.0.0.1:554/s1"
    assert mask_url("rtsp://10.0.0.1/s1") == "rtsp://10.0.0.1/s1"
    assert mask_url("http://cam/snap?user=a&pwd=b&res=1") == "http://cam/snap?user=***&pwd=***&res=1"
    assert mask_target("telegram", "-1001234567890") == "-10*******7890"
    assert mask_target("email", "manager@demo.local") == "ma***@demo.local"
    assert mask_target("whatsapp", "+6281234567890") == "+62*******7890"
    assert mask_target("webhook", "https://hooks.x.io/a/b?c=1") == "https://hooks.x.io/***"
    assert mask_target("telegram", None) is None


def test_edge_tokens() -> None:
    tok = edge_tokens.generate_token()
    assert tok.token.startswith(f"cctv_edge_{tok.prefix}_") and len(tok.prefix) == 8
    assert edge_tokens.verify_token(tok.token, tok.token_hash) and not edge_tokens.verify_token(tok.token + "x", tok.token_hash)
    assert edge_tokens.parse_token("cctv_edge_short_x") is None and edge_tokens.parse_token("Bearer abc") is None


def test_media_tokens() -> None:
    signer = MediaSigner(Settings(secret_key="m" * 40))
    token, tok = signer.issue("events/a/clip.mp4", content_type="video/mp4", ttl_seconds=60, uid="u1", disposition="attachment", filename="c.mp4")
    v = signer.verify(token)
    assert (v.key, v.content_type, v.uid, v.disposition, v.filename) == ("events/a/clip.mp4", "video/mp4", "u1", "attachment", "c.mp4")
    with pytest.raises(Forbidden, match="expired"):
        signer.verify(token, now=time.time() + 120)
    body, sig = token.split(".")
    with pytest.raises(Forbidden):
        signer.verify(body[:-1] + ("A" if body[-1] != "A" else "B") + "." + sig)
    with pytest.raises(Forbidden):
        MediaSigner(Settings(secret_key="n" * 40)).verify(token)
    assert signer.url_for(token).startswith("/api/v1/media/stream/")


def test_time_bucketing_store_local() -> None:
    t = datetime(2026, 10, 4, 18, 30, tzinfo=UTC)  # 01:30 on Oct 5 in Jakarta
    assert bucket_start(t, "1d", "Asia/Jakarta") == datetime(2026, 10, 4, 17, 0, tzinfo=UTC)
    assert bucket_start(t, "1h", "Asia/Jakarta") == datetime(2026, 10, 4, 18, 0, tzinfo=UTC)
    assert bucket_start(t, "1h", "Asia/Kolkata") == datetime(2026, 10, 4, 18, 30, tzinfo=UTC)  # UTC+5:30
    assert bucket_start(datetime(2026, 10, 4, 18, 44, tzinfo=UTC), "15m", "Asia/Jakarta") == datetime(2026, 10, 4, 18, 30, tzinfo=UTC)
    # DST: Berlin's 2026-10-25 has 25 local hours.
    day = iter_buckets(datetime(2026, 10, 24, 22, 0, tzinfo=UTC), datetime(2026, 10, 25, 23, 0, tzinfo=UTC), "1h", "Europe/Berlin")
    assert len(day) == 25
    days = iter_buckets(datetime(2026, 10, 24, 22, 0, tzinfo=UTC), datetime(2026, 10, 26, 23, 0, tzinfo=UTC), "1d", "Europe/Berlin")
    assert days[1] - days[0] == timedelta(hours=25)
    sid = uuid.uuid4()
    rows = [RollupRow(sid, None, "entries", datetime(2026, 10, 4, 0, m, tzinfo=UTC), 2.0, 2.0, 1, 2.0, 2.0) for m in (0, 15, 30, 45)]
    merged = merge_rollups(rows, "1h", "Asia/Jakarta")
    assert len(merged) == 1 and merged[0].sum == 8.0 and merged[0].avg == 2.0 and merged[0].ts == datetime(2026, 10, 4, 0, 0, tzinfo=UTC)


def test_percentile() -> None:
    assert percentile([], 0.5) is None and percentile([4.0], 0.9) == 4.0
    assert percentile([1, 2, 3, 4], 0.5) == 2.5 and percentile([10, 20, 30, 40, 50], 0.9) == 46.0


def test_event_titles() -> None:
    base = datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    kw = {"started_at": base, "triggered_at": base + timedelta(minutes=3), "ended_at": None, "duration_seconds": None, "peak_value": None}
    assert event_title(ev_type="phone_use", value=True, place="Bar", locale="en", **kw) == "Using phone 3 min · Bar"
    assert event_title(ev_type="phone_use", value=True, place="Bar", locale="id", **kw) == "Menggunakan ponsel 3 mnt · Bar"
    assert event_title(ev_type="occupancy_pct", value=86.2, place="Toko", locale="id", **kw) == "Okupansi (% kapasitas) 86% · Toko"
    assert event_title(ev_type="queue_wait_seconds", value=320.0, place=None, locale="en", **kw) == "Estimated queue wait 5 min 20 s"
    assert event_title(ev_type="custom_thing", value=None, place="X", locale="en", **kw) == "Custom thing 3 min · X"


def test_log_scrubbing(caplog: pytest.LogCaptureFixture) -> None:
    assert scrub("connect rtsp://admin:hunter2@10.0.0.1/s") == "connect rtsp://***:***@10.0.0.1/s"
    assert "secretpart" not in scrub("token cctv_edge_abcd1234_secretpart-xyz used")
    assert scrub("Authorization: Bearer eyJhbGciOi.payload.sig") == "Authorization: Bearer ***"
    assert "123456789:" not in scrub("https://api.telegram.org/bot123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ/sendMessage")
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "url=%s", ("rtsp://a:b@h/p",), None)
    ScrubFilter().filter(record)
    assert record.getMessage() == "url=rtsp://***:***@h/p"


def test_every_api_md_operation_is_implemented(env: dict[str, str]) -> None:
    import re

    from app.main import create_app

    doc = (BACKEND_ROOT.parent / "docs" / "api.md").read_text(encoding="utf-8")
    spec = create_app().openapi()
    ops = {(m.upper(), re.sub(r"\{[^}]+\}", "{}", p)) for p, v in spec["paths"].items() for m in v}
    wanted = set()
    for line in doc.splitlines():
        m = re.match(r"\|\s*((?:GET|POST|PUT|PATCH|DELETE)(?:\s*/\s*(?:GET|POST|PUT|PATCH|DELETE))*)\s*\|\s*`([^`]+)`", line)
        if m:
            path = re.sub(r"\s*\(.*\)$", "", m.group(2).split("?")[0]).strip()
            for method in (x.strip() for x in m.group(1).split("/")):
                wanted.add((method, "/api/v1" + re.sub(r"\{[^}]+\}", "{}", path)))
    assert len(wanted) >= 110
    assert sorted(wanted - ops) == []
    assert set(spec["x-websockets"]) == {"/api/v1/ws", "/api/v1/live/{camera_id}"}
