import json
import logging
import sys
import uuid
from pathlib import Path

import pytest

from cctv_contracts import version
from cctv_contracts.commands import CommandReply
from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.logs import (
    JsonLineFormatter,
    ScrubFilter,
    TextLineFormatter,
    default_level,
    is_sensitive_key,
    normalize_level,
    service_fields,
)

FIELDS = service_fields("cctv-test", "1.2.3", "production")


def _mask(text: str) -> str:
    return text.replace("hunter2", "***")


def _record(msg: str, *args: object, exc_info: object = None) -> logging.LogRecord:
    return logging.LogRecord("app.test", logging.WARNING, __file__, 1, msg, args, exc_info)  # type: ignore[arg-type]


def test_json_line_has_the_shared_schema_and_scrubs_everything() -> None:
    try:
        raise RuntimeError("login with hunter2 failed")
    except RuntimeError:
        rec = _record("password %s rejected", "hunter2", exc_info=sys.exc_info())
    rec.store_id = uuid.UUID(int=7)
    rec.detail = {"nested": ["hunter2", 3, None], "flag": True}
    rec.cause = ValueError("hunter2")
    ScrubFilter(_mask).filter(rec)
    out = json.loads(JsonLineFormatter(FIELDS, _mask).format(rec))
    assert list(out)[:7] == ["ts", "level", "service", "version", "env", "logger", "msg"]
    assert out["level"] == "warning" and out["service"] == "cctv-test" and out["version"] == "1.2.3"
    assert out["env"] == "production" and out["logger"] == "app.test" and out["ts"].endswith("Z")
    assert out["msg"] == "password *** rejected"
    assert out["store_id"] == str(uuid.UUID(int=7))
    assert out["detail"] == {"nested": ["***", 3, None], "flag": True}
    assert out["cause"] == "***"
    assert "hunter2" not in out["exc"] and "RuntimeError" in out["exc"]


def test_values_under_sensitive_keys_are_masked() -> None:
    for key in ("password", "nats_password", "apiKey", "x-api-key", "access_token", "Authorization", "connectionString", "set-cookie"):
        assert is_sensitive_key(key), key
    for key in ("prompt_tokens", "max_tokens", "camera_id", "url", "edge_error", "request_id", None, 3):
        assert not is_sensitive_key(key), key
    rec = _record("ok")
    rec.password = "plain"
    rec.cfg = {"apiKey": "k-123", "port": 4222, "servers": [{"token": "t"}], "count_tokens": 7}
    ScrubFilter(_mask).filter(rec)
    assert rec.password == "***"  # type: ignore[attr-defined]
    assert rec.cfg == {"apiKey": "***", "port": 4222, "servers": [{"token": "***"}], "count_tokens": 7}  # type: ignore[attr-defined]


def test_text_line_is_readable_and_scrubbed() -> None:
    rec = _record("connect %s", "hunter2")
    rec.camera_id = "cam-1"
    line = TextLineFormatter(_mask).format(rec)
    assert line.endswith("WARNING app.test: connect *** camera_id=cam-1")


def test_level_names_and_defaults() -> None:
    assert normalize_level("warn") == "WARNING" and normalize_level(" Debug ") == "DEBUG"
    assert normalize_level("fatal") == "CRITICAL" and normalize_level("trace") == "DEBUG"
    assert normalize_level(None) is None and normalize_level("  ") is None
    with pytest.raises(ValueError):
        normalize_level("loud")
    assert default_level("production") == "INFO"
    assert default_level("development") == "DEBUG" and default_level("test") == "DEBUG"


def test_throttled_logger_counts_repeats(caplog: pytest.LogCaptureFixture) -> None:
    now = [100.0]
    throttled = ThrottledLogger(logging.getLogger("throttle.test"), interval=60.0, clock=lambda: now[0])
    with caplog.at_level(logging.WARNING, logger="throttle.test"):
        assert throttled.warning("frame failed on %s", "cam-1", key="cam-1")
        assert not throttled.warning("frame failed on %s", "cam-1", key="cam-1")
        assert not throttled.warning("frame failed on %s", "cam-1", key="cam-1")
        assert throttled.warning("frame failed on %s", "cam-2", key="cam-2")
        assert throttled.warning("reconnect failed")
        assert not throttled.warning("reconnect failed")
        now[0] += 61.0
        assert throttled.warning("frame failed on %s", "cam-1", key="cam-1", extra={"camera_id": "cam-1"})
    lines = [(r.getMessage(), getattr(r, "suppressed", 0)) for r in caplog.records]
    assert lines == [("frame failed on cam-1", 0), ("frame failed on cam-2", 0), ("reconnect failed", 0), ("frame failed on cam-1", 2)]
    assert caplog.records[-1].camera_id == "cam-1"  # type: ignore[attr-defined]


def test_app_version_prefers_package_json_then_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"name": "x", "version": " 2.4.0 "}), encoding="utf-8")
    assert version.package_version(package) == "2.4.0"
    assert version.package_version(tmp_path / "missing.json") is None
    package.write_text("[1, 2]", encoding="utf-8")
    assert version.package_version(package) is None

    monkeypatch.setattr(version, "WORKSPACE_ROOT", tmp_path)
    monkeypatch.setenv(version.VERSION_ENV, "3.0.1")
    version.app_version.cache_clear()
    try:
        assert version.app_version() == "3.0.1"
        package.write_text(json.dumps({"version": "2.5.0"}), encoding="utf-8")
        version.app_version.cache_clear()
        assert version.app_version() == "2.5.0"
        package.unlink()
        monkeypatch.delenv(version.VERSION_ENV)
        version.app_version.cache_clear()
        assert version.app_version() == version.UNKNOWN_VERSION
    finally:
        version.app_version.cache_clear()


def test_command_reply_code_is_optional_and_open_ended() -> None:
    rid = uuid.uuid4()
    assert CommandReply.model_validate({"request_id": str(rid), "ok": False, "error": "x"}).code is None
    reply = CommandReply.model_validate({"request_id": str(rid), "ok": False, "code": "a_future_code"})
    assert reply.code == "a_future_code"
