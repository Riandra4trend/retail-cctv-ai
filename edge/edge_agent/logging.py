"""Structured JSON logging that never leaks credentials.

* Every record is one JSON object per line (``ts``, ``level``, ``logger``, ``msg`` plus any
  ``extra=`` fields), which is what the container log shipper expects.
* Stream URLs routinely contain ``user:password@`` – :func:`mask_url` replaces the credentials
  and the :class:`SecretScrubber` filter applies the same masking (plus every registered secret
  value and ``Bearer`` tokens) to every message and extra field before it is formatted.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import traceback
from datetime import UTC, datetime
from typing import Any

_URL_CREDENTIALS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)(?P<cred>[^/@\s:]+(?::[^/@\s]*)?)@")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_KEY_VALUE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)

_STANDARD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def mask_url(url: str | None) -> str:
    """Replace ``user:pass@`` in URLs with ``***@`` (keeps scheme, host and path)."""
    if not url:
        return ""
    return _URL_CREDENTIALS.sub(lambda m: f"{m.group('scheme')}***@", url)


class _SecretRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: tuple[str, ...] = ()

    def add(self, *values: str | None) -> None:
        with self._lock:
            current = set(self._secrets)
            for v in values:
                if v and len(v) >= 4:
                    current.add(v)
            # Longest first so overlapping secrets are fully replaced.
            self._secrets = tuple(sorted(current, key=len, reverse=True))

    def scrub(self, text: str) -> str:
        if not text:
            return text
        for s in self._secrets:
            if s in text:
                text = text.replace(s, "***")
        text = _URL_CREDENTIALS.sub(lambda m: f"{m.group('scheme')}***@", text)
        text = _BEARER.sub(lambda m: f"{m.group(1)}***", text)
        text = _KEY_VALUE_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
        return text


SECRETS = _SecretRegistry()


def register_secret(*values: str | None) -> None:
    """Register secret values that must never appear in logs."""
    SECRETS.add(*values)


def scrub(text: str) -> str:
    return SECRETS.scrub(text)


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        return SECRETS.scrub(value)
    if isinstance(value, dict):
        return {k: _scrub_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v) for v in value]
    return value


class SecretScrubber(logging.Filter):
    """Masks credentials in the message, its arguments and extra fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # malformed format args: keep the raw template
            message = str(record.msg)
        record.msg = SECRETS.scrub(message)
        record.args = None
        for key, value in list(record.__dict__.items()):
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                record.__dict__[key] = _scrub_value(value)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD_ATTRS or key.startswith("_") or key in payload:
                continue
            payload[key] = value
        if record.exc_info:
            payload["exc"] = SECRETS.scrub("".join(traceback.format_exception(*record.exc_info)))
        if record.stack_info:
            payload["stack"] = SECRETS.scrub(record.stack_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    """Human readable variant used by interactive CLI commands (still scrubbed)."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        return SECRETS.scrub(super().format(record))


def setup_logging(level: str = "INFO", *, json_output: bool = True, stream: Any = None) -> None:
    """Configure the root logger once (idempotent)."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_edge_handler", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler._edge_handler = True  # type: ignore[attr-defined]
    handler.addFilter(SecretScrubber())
    handler.setFormatter(JsonFormatter() if json_output else _TextFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Third-party chatter.
    for noisy in ("httpx", "httpcore", "nats", "aiohttp.access", "asyncio"):
        logging.getLogger(noisy).setLevel(max(logging.WARNING, root.level))


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
