"""Request ids, access lines, the 500 envelope, log line schema and scrubbing, edge error text."""

from __future__ import annotations

import io
import json
import logging
import uuid
from typing import Any

import pytest

from cctv_contracts.commands import CommandReply, EdgeCommand

from .conftest import Harness, World, make_camera, make_device

LEAK = "password=hunter2 at rtsp://admin:hunter2@10.0.0.5/stream1"


async def test_request_id_is_echoed_generated_and_logged(harness: Harness, world: World, caplog: pytest.LogCaptureFixture) -> None:
    owner = await harness.headers(world.users["owner"])
    caplog.set_level(logging.INFO, logger="app.access")
    r = await harness.client.get("/api/v1/me", params={"token": "secret-in-query"}, headers={**owner, "X-Request-ID": "abc-123"})
    assert r.status_code == 200 and r.headers["x-request-id"] == "abc-123"
    line = next(rec for rec in caplog.records if rec.name == "app.access" and getattr(rec, "route", None) == "/api/v1/me")
    assert line.getMessage() == "GET /api/v1/me 200"
    assert line.request_id == "abc-123" and line.status == 200 and line.duration_ms >= 0  # type: ignore[attr-defined]
    assert uuid.UUID(line.user_id)  # type: ignore[attr-defined]
    assert "secret-in-query" not in line.getMessage() and "secret-in-query" not in str(line.__dict__)

    ray = await harness.client.get("/health", headers={"cf-ray": "8a1b2c3d4e5f6789-SIN"})
    assert ray.headers["x-request-id"] == "8a1b2c3d4e5f6789-SIN"
    fresh = await harness.client.get("/health", headers={"X-Request-ID": "bad id <with> spaces"})
    assert len(fresh.headers["x-request-id"]) == 32 and " " not in fresh.headers["x-request-id"]


async def test_health_reports_the_build_version(harness: Harness) -> None:
    from app import __version__

    for path in ("/health", "/api/v1/health"):
        r = await harness.client.get(path)
        assert r.status_code == 200 and r.json() == {"status": "ok", "version": __version__}


async def test_unhandled_error_is_logged_once_and_answered_with_the_envelope(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    async def boom() -> None:
        raise RuntimeError(f"database exploded: {LEAK}")

    harness.app.add_api_route("/api/v1/test-boom", boom, methods=["GET"])
    caplog.set_level(logging.INFO, logger="app.access")
    r = await harness.client.get("/api/v1/test-boom", headers={"X-Request-ID": "req-boom"})
    assert r.status_code == 500 and r.headers["x-request-id"] == "req-boom"
    body = r.json()["error"]
    assert body["code"] == "internal_error" and body["request_id"] == "req-boom" and body["details"] is None
    assert "hunter2" not in r.text and "RuntimeError" not in r.text and "Traceback" not in r.text
    errors = [rec for rec in caplog.records if rec.levelno >= logging.ERROR]
    assert len(errors) == 1 and errors[0].exc_info is not None
    assert errors[0].getMessage() == "unhandled error on GET /api/v1/test-boom"
    access = [rec for rec in caplog.records if getattr(rec, "route", None) == "/api/v1/test-boom"]
    assert len(access) == 1 and access[0].status == 500 and access[0].levelno == logging.WARNING  # type: ignore[attr-defined]


async def test_edge_failures_never_reach_the_client_verbatim(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    cam = await make_camera(harness, world.store_a)

    def refuse(cmd: EdgeCommand) -> CommandReply:
        return CommandReply(request_id=cmd.request_id, ok=False, code="camera_offline", error=f"RuntimeError: {LEAK}")

    harness.bus.respond(f"cctv.cmd.{world.store_a}", refuse)
    r = await harness.client.get(f"/api/v1/cameras/{cam['id']}/snapshot", headers=owner)
    assert r.status_code == 502
    err = r.json()["error"]
    assert err["code"] == "edge_error" and err["details"] == {"edge_code": "camera_offline"}
    assert err["message"].startswith("the camera sent no picture")
    probe = await harness.client.post(f"/api/v1/stores/{world.store_a}/cameras/probe", json={"url": "rtsp://10.0.0.9/1"}, headers=owner)
    assert probe.status_code == 200 and probe.json()["ok"] is False
    for text in (r.text, probe.text):
        assert "hunter2" not in text and "RuntimeError" not in text and "rtsp://admin" not in text


async def test_media_upload_with_a_broken_event_part_is_a_field_error(harness: Harness, world: World) -> None:
    token, _ = await make_device(harness, world.store_a)
    eid = uuid.uuid4()
    auth = {"Authorization": f"Bearer {token}"}
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": "{not json"}, headers=auth)
    assert r.status_code == 422 and r.json()["error"]["details"] == [{"loc": ["body", "event"], "msg": "the event part is not valid JSON"}]
    r = await harness.client.post(f"/api/v1/edge/events/{eid}/media", data={"event": json.dumps({"kind": "event"})}, headers=auth)
    assert r.status_code == 422 and all(d["loc"][:2] == ["body", "event"] for d in r.json()["error"]["details"])


def _json_line(record_args: tuple[Any, ...], msg: str, **extra: Any) -> dict[str, Any]:
    from app.logging import REQUEST_ID, build_handler

    handler = build_handler(True, service="cctv-api", env="production")
    stream = io.StringIO()
    handler.setStream(stream)  # type: ignore[attr-defined]
    logger = logging.getLogger("tests.json_line")
    logger.handlers, logger.propagate = [handler], False
    token = REQUEST_ID.set("req-42")
    try:
        logger.warning(msg, *record_args, extra=extra)
    finally:
        REQUEST_ID.reset(token)
        logger.handlers, logger.propagate = [], True
    return json.loads(stream.getvalue())


def test_json_lines_follow_the_schema_and_scrub_extras() -> None:
    from app import __version__

    out = _json_line(("owner@demo.local", "nats://s3cret@nats:4222"), "user %s connected to %s", cfg={"password": "hunter2", "phone": "+62 812-3456-7890"})
    assert list(out)[:7] == ["ts", "level", "service", "version", "env", "logger", "msg"]
    assert out["level"] == "warning" and out["service"] == "cctv-api" and out["version"] == __version__ and out["env"] == "production"
    assert out["msg"] == "user ***@*** connected to nats://***@nats:4222"
    assert out["request_id"] == "req-42"
    assert out["cfg"] == {"password": "***", "phone": "***"}


def test_uvicorn_logs_are_routed_and_lose_query_strings() -> None:
    from app.logging import DropQueryStrings, route_uvicorn_logs

    noisy = logging.getLogger("uvicorn.error")
    noisy.addHandler(logging.StreamHandler(io.StringIO()))
    noisy.propagate = False
    route_uvicorn_logs()
    assert noisy.handlers == [] and noisy.propagate is True
    assert logging.getLogger("uvicorn.access").level == logging.WARNING
    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" [accepted]', ("1.2.3.4:5", "/api/v1/ws?token=eyJabc"), None)
    record.color_message = '%s - "WebSocket \x1b[1m%s\x1b[0m" [accepted]'  # type: ignore[attr-defined]
    assert all(f.filter(record) for f in noisy.filters if isinstance(f, DropQueryStrings))
    assert record.getMessage() == '1.2.3.4:5 - "WebSocket /api/v1/ws" [accepted]'
    assert not hasattr(record, "color_message")


def test_scrub_covers_tokens_personal_data_and_urls() -> None:
    from app.logging import redact_url, scrub

    assert scrub("connect nats://mytoken@nats:4222") == "connect nats://***@nats:4222"
    assert scrub("Authorization: Basic dXNlcjpwYXNz") == "Authorization: Basic ***"
    assert scrub("cookie: session=abc; theme=dark") == "cookie: ***"
    assert scrub("secret_key=abc client_secret: 'zzz' x-api-key: k1") == "secret_key=*** client_secret: '***' x-api-key: ***"
    assert scrub("usage prompt_tokens=50 reason=token_expired") == "usage prompt_tokens=50 reason=token_expired"
    assert scrub("call 081234567890 or +62 812-3456-7890 for owner@demo.local") == "call *** or *** for ***@***"
    assert scrub("event 1b9d6bcd-bbfd-4b2d-9b5d-081234567890 at 2026-10-12T10:00:00Z") == "event 1b9d6bcd-bbfd-4b2d-9b5d-081234567890 at 2026-10-12T10:00:00Z"
    assert redact_url("nats://user:pw@nats:4222/x?token=1") == "nats://***@nats:4222/x"
    assert redact_url("nats://nats:4222") == "nats://nats:4222"
    assert redact_url("not a url") == "***"


def test_log_level_and_format_follow_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.delenv("CCTV_LOG_LEVEL", raising=False)
    monkeypatch.delenv("CCTV_LOG_JSON", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    prod = Settings(_env_file=None, env="production")  # type: ignore[call-arg]
    dev = Settings(_env_file=None, env="development")  # type: ignore[call-arg]
    assert (prod.logging_level, prod.logging_json) == ("INFO", True)
    assert (dev.logging_level, dev.logging_json) == ("DEBUG", False)
    monkeypatch.setenv("LOG_LEVEL", "warn")
    assert Settings(_env_file=None, env="production").logging_level == "WARNING"  # type: ignore[call-arg]
    monkeypatch.setenv("CCTV_LOG_LEVEL", "error")
    assert Settings(_env_file=None).logging_level == "ERROR"  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        Settings(_env_file=None, log_level="loud")  # type: ignore[call-arg]
