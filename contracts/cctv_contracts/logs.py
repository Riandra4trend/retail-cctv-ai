"""One log line schema for every service, plus the helpers that keep log lines safe and quiet.

* :class:`JsonLineFormatter` writes one JSON object per line: ``ts``, ``level`` (lower case),
  ``service``, ``version``, ``env``, ``logger``, ``msg``, then every ``extra=`` field and ``exc`` /
  ``stack`` when present. The backend and the edge agent both use it, so their lines share a schema
* :class:`ScrubFilter` applies a service's ``scrub`` function to the message and to every extra
  field (nested values included) and masks whole values under sensitive keys (``password``,
  ``token``, ``api_key``, ``authorization``, ``cookie``, ...) before a line is formatted; the
  formatters scrub tracebacks
* :mod:`cctv_contracts.log_throttle` lets a repeating line out once per key and interval and
  counts the rest, for failures inside hot loops (a pipeline tick, a frame, a reconnect loop)
* :func:`normalize_level` / :func:`default_level` implement ``LOG_LEVEL``: stdlib or pino names,
  ``info`` in production and ``debug`` everywhere else when unset
"""

from __future__ import annotations

import itertools
import json
import logging
import re
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

Scrub = Callable[[str], str]

MASK = "***"
SENSITIVE_WORDS = frozenset(
    {"password", "passwd", "pwd", "secret", "token", "apikey", "authorization", "cookie", "credential", "credentials", "dsn"}
)
SENSITIVE_PAIRS = frozenset({("api", "key"), ("private", "key"), ("access", "key"), ("connection", "string"), ("database", "url")})
PRODUCTION_ENV = "production"
PRODUCTION_LEVEL = "INFO"
DEVELOPMENT_LEVEL = "DEBUG"
LEVEL_NAMES = {
    "trace": "DEBUG",
    "debug": "DEBUG",
    "info": "INFO",
    "warn": "WARNING",
    "warning": "WARNING",
    "error": "ERROR",
    "fatal": "CRITICAL",
    "critical": "CRITICAL",
}
FIELD_TS = "ts"
FIELD_LEVEL = "level"
FIELD_SERVICE = "service"
FIELD_VERSION = "version"
FIELD_ENV = "env"
FIELD_LOGGER = "logger"
FIELD_MSG = "msg"
FIELD_EXC = "exc"
FIELD_STACK = "stack"
TEXT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
TEXT_DATE_FORMAT = "%H:%M:%S"

_RECORD_ATTRS = frozenset(logging.LogRecord("", logging.INFO, "", 0, "", None, None).__dict__) | {"message", "asctime"}
_KEY_WORDS = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def normalize_level(value: str | None) -> str | None:
    """A stdlib level name for a stdlib or pino level name (``warn`` -> ``WARNING``); ``None`` when unset."""
    if value is None or not value.strip():
        return None
    name = LEVEL_NAMES.get(value.strip().lower())
    if name is None:
        raise ValueError("log level must be one of trace, debug, info, warn, error or fatal")
    return name


def default_level(env: str) -> str:
    return PRODUCTION_LEVEL if env == PRODUCTION_ENV else DEVELOPMENT_LEVEL


def service_fields(service: str, version: str, env: str) -> dict[str, str]:
    return {FIELD_SERVICE: service, FIELD_VERSION: version, FIELD_ENV: env}


def record_extras(record: logging.LogRecord) -> dict[str, Any]:
    """The ``extra=`` fields of a record (everything that is not a standard ``LogRecord`` attribute)."""
    return {k: v for k, v in record.__dict__.items() if k not in _RECORD_ATTRS and not k.startswith("_")}


def is_sensitive_key(key: object) -> bool:
    """``password``, ``nats_password``, ``apiKey``, ``x-api-key``, ``connectionString``: yes; ``prompt_tokens``: no."""
    if not isinstance(key, str):
        return False
    words = [word.lower() for word in _KEY_WORDS.findall(key)]
    return any(word in SENSITIVE_WORDS for word in words) or any(pair in SENSITIVE_PAIRS for pair in itertools.pairwise(words))


def scrub_value(value: Any, scrub: Scrub, key: object = None) -> Any:
    """Mask values under sensitive keys and scrub strings everywhere else; non-JSON values are scrubbed as text."""
    if value is None:
        return value
    if is_sensitive_key(key):
        return MASK
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {k: scrub_value(v, scrub, k) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [scrub_value(v, scrub) for v in value]
    return scrub(str(value))


def _timestamp(record: logging.LogRecord) -> str:
    return datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ScrubFilter(logging.Filter):
    """Applies ``scrub`` to the message (arguments included) and to every extra field."""

    def __init__(self, scrub: Scrub) -> None:
        super().__init__()
        self._scrub = scrub

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a filter that raised would break the caller's log call; keep the raw template
            message = str(record.msg)
        record.msg = self._scrub(message)
        record.args = None
        for key, value in record_extras(record).items():
            record.__dict__[key] = scrub_value(value, self._scrub, key)
        return True


class JsonLineFormatter(logging.Formatter):
    def __init__(self, fields: dict[str, str], scrub: Scrub) -> None:
        super().__init__()
        self._fields = dict(fields)
        self._scrub = scrub

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            FIELD_TS: _timestamp(record),
            FIELD_LEVEL: record.levelname.lower(),
            **self._fields,
            FIELD_LOGGER: record.name,
            FIELD_MSG: record.getMessage(),
        }
        for key, value in record_extras(record).items():
            payload.setdefault(key, value)
        if record.exc_info:
            payload[FIELD_EXC] = self._scrub("".join(traceback.format_exception(*record.exc_info)))
        if record.stack_info:
            payload[FIELD_STACK] = self._scrub(record.stack_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


class TextLineFormatter(logging.Formatter):
    """Readable development lines with the extras appended: ``12:00:01 INFO    app.main: API started auth_mode=dev``."""

    def __init__(self, scrub: Scrub) -> None:
        super().__init__(TEXT_FORMAT, TEXT_DATE_FORMAT)
        self._scrub = scrub

    def formatMessage(self, record: logging.LogRecord) -> str:
        line = super().formatMessage(record)
        extras = " ".join(f"{key}={value}" for key, value in record_extras(record).items())
        return f"{line} {extras}" if extras else line

    def format(self, record: logging.LogRecord) -> str:
        return self._scrub(super().format(record))
