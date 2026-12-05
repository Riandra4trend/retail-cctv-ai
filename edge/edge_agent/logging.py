"""Structured JSON logging that never leaks credentials.

* ``run`` writes one JSON object per line to stdout, in the schema every service shares
  (:mod:`cctv_contracts.logs`: ``ts``, ``level``, ``service``, ``version``, ``env``, ``logger``,
  ``msg`` plus any ``extra=`` fields), which is what the container log collector reads
* The interactive commands (``simulate``, ``probe``, ``discover``, ``benchmark``) print their
  result on stdout, so their readable text logs go to stderr and never mix with it
* Stream URLs routinely contain ``user:password@``: :func:`mask_url` replaces the credentials
  and the :class:`SecretScrubber` filter applies the same masking (plus every registered secret
  value, ``Bearer`` tokens and ``key=value`` secrets) to every message and extra field, and masks
  values under sensitive keys, before a line is formatted
"""

from __future__ import annotations

import logging
import re
import sys
import threading
from typing import Any

from cctv_contracts.logs import JsonLineFormatter, ScrubFilter, TextLineFormatter, service_fields

from . import __version__

SERVICE = "cctv-edge"
DEFAULT_ENV = "development"
QUIET_LOGGERS = ("httpx", "httpcore", "nats", "aiohttp.access", "asyncio")

_URL_CREDENTIALS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)(?P<cred>[^/@\s:]+(?::[^/@\s]*)?)@")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_KEY_VALUE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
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


class SecretScrubber(ScrubFilter):
    """Masks credentials in the message, its arguments and extra fields."""

    def __init__(self) -> None:
        super().__init__(scrub)


class JsonFormatter(JsonLineFormatter):
    def __init__(self, env: str = DEFAULT_ENV) -> None:
        super().__init__(service_fields(SERVICE, __version__, env), scrub)


def setup_logging(level: str = "INFO", *, json_output: bool = True, stream: Any = None, env: str = DEFAULT_ENV) -> None:
    """Configure the root logger once (idempotent): JSON on stdout, or readable text on stderr."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_edge_handler", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(stream or (sys.stdout if json_output else sys.stderr))
    handler._edge_handler = True  # type: ignore[attr-defined]
    handler.addFilter(SecretScrubber())
    handler.setFormatter(JsonFormatter(env) if json_output else TextLineFormatter(scrub))
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Third-party chatter.
    for noisy in QUIET_LOGGERS:
        logging.getLogger(noisy).setLevel(max(logging.WARNING, root.level))


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
