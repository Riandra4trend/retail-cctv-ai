"""Logging setup: one JSON line per record on stdout in production, readable text in development.

* Every line follows the shared schema of :mod:`cctv_contracts.logs` (``ts``, ``level``,
  ``service``, ``version``, ``env``, ``logger``, ``msg`` plus ``extra=`` fields) and carries the
  ``request_id`` of the HTTP request or WebSocket it was written for
* :func:`scrub` masks credentials in URLs, bearer/basic/edge/bot tokens, ``key=value`` secrets,
  cookies, API keys, JWTs, e-mail addresses and phone numbers, in the message and in every extra
* uvicorn's loggers are routed through the same handler; the paths they log lose their query
  string (browsers send the WebSocket access token there) and the access log is left to the
  request middleware, which logs route templates instead of raw paths
"""

from __future__ import annotations

import logging
import re
import sys
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from cctv_contracts.logs import JsonLineFormatter, TextLineFormatter, service_fields
from cctv_contracts.logs import ScrubFilter as SharedScrubFilter

from . import __version__

if TYPE_CHECKING:
    from .config import Settings

SERVICE_API = "cctv-api"
SERVICE_WORKER = "cctv-worker"
SERVICE_CLI = "cctv-cli"
SERVICE_MIGRATE = "cctv-migrate"
DEFAULT_ENV = "development"
MASK = "***"
REQUEST_ID_FIELD = "request_id"
REQUEST_ID: ContextVar[str | None] = ContextVar(REQUEST_ID_FIELD, default=None)
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")
UVICORN_ACCESS_LOGGER = "uvicorn.access"
UVICORN_COLOR_FIELD = "color_message"
QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "hpack",
    "botocore",
    "boto3",
    "s3transfer",
    "urllib3",
    "LiteLLM",
    "litellm",
    "aiosqlite",
    "nats",
    "apscheduler",
    "websockets",
    "multipart",
    "python_multipart",
    "watchfiles",
    "asyncio",
)

_SECRET_KEYS = r"[\w-]*?(?:api[_-]?key|token|passw(?:or)?d|pwd|secret|credentials?)(?:[_-][\w-]*)?"
_SCRUBBERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^\s/?#@:]+:[^\s/?#]*@"), r"\1***:***@"),
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^\s/?#@:]+@"), r"\1***@"),
    (re.compile(r"cctv_edge_[a-z0-9]{8}_[A-Za-z0-9_\-]+"), "cctv_edge_***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-_.=~+/]+"), r"\1***"),
    (re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?basic\s+)[A-Za-z0-9+/=]+"), r"\1***"),
    (re.compile(r"(?i)(bot)\d{5,}:[A-Za-z0-9_\-]{20,}"), r"\1***"),
    (re.compile(r"(?i)(\b(?:set-)?cookie[\"']?\s*[:=]\s*)[^\n]+"), r"\1***"),
    (re.compile(rf"(?i)(\b{_SECRET_KEYS}[\"']?\s*[:=]\s*[\"']?)[^\s\"',;&}}]+"), r"\1***"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "AIza***"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), MASK),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***@***"),
    (re.compile(r"(?<![\w+])\+\d[\d \-]{6,16}\d(?![\w-])"), MASK),
    (re.compile(r"(?<![\w-])(?:62|0)8\d{8,11}(?![\w-])"), MASK),
)


def scrub(text: str) -> str:
    for pattern, repl in _SCRUBBERS:
        text = pattern.sub(repl, text)
    return text


def redact_url(url: str | None) -> str:
    """``nats://user:pass@host:4222/x?t=1`` -> ``nats://***@host:4222/x``; a non-URL is censored."""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return MASK
    if not parts.scheme or not host:
        return MASK
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    if parts.username is not None or parts.password is not None:
        netloc = f"{MASK}@{netloc}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


class ScrubFilter(SharedScrubFilter):
    """Masks secrets and personal data in the message, its arguments and every extra field."""

    def __init__(self) -> None:
        super().__init__(scrub)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        request_id = REQUEST_ID.get()
        if request_id and not hasattr(record, REQUEST_ID_FIELD):
            setattr(record, REQUEST_ID_FIELD, request_id)
        return True


class DropQueryStrings(logging.Filter):
    """uvicorn passes request paths as arguments (``/api/v1/ws?token=...``); keep only the path.

    uvicorn's ANSI-coloured copy of the template (the ``color_message`` extra) is dropped too, so it never
    becomes a field of the JSON line.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_without_query(arg) for arg in record.args)
        record.__dict__.pop(UVICORN_COLOR_FIELD, None)
        return True


def _without_query(value: Any) -> Any:
    if isinstance(value, str) and value.startswith("/") and "?" in value:
        return value.split("?", 1)[0]
    return value


def build_handler(json_format: bool, *, service: str, env: str) -> logging.Handler:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    handler.addFilter(ScrubFilter())
    if json_format:
        handler.setFormatter(JsonLineFormatter(service_fields(service, __version__, env), scrub))
    else:
        handler.setFormatter(TextLineFormatter(scrub))
    return handler


def route_uvicorn_logs() -> None:
    """Send uvicorn's records to the root handler (JSON + scrubbing) instead of its own handlers."""
    for name in (*UVICORN_LOGGERS, UVICORN_ACCESS_LOGGER):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        if not any(isinstance(f, DropQueryStrings) for f in logger.filters):
            logger.addFilter(DropQueryStrings())
    for name in UVICORN_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    logging.getLogger(UVICORN_ACCESS_LOGGER).setLevel(logging.WARNING)


_configured = False


def setup_logging(level: str = "INFO", json_format: bool = False, *, service: str = SERVICE_API, env: str = DEFAULT_ENV) -> None:
    global _configured
    root = logging.getLogger()
    if not _configured:
        root.handlers = [build_handler(json_format, service=service, env=env)]
        _configured = True
    root.setLevel(level.upper())
    route_uvicorn_logs()
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))


def configure_logging(settings: Settings, service: str) -> None:
    setup_logging(settings.logging_level, settings.logging_json, service=service, env=settings.env)
