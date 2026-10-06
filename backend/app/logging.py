"""Logging setup. Secrets (stream credentials, tokens, keys) are scrubbed from every record."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

_SCRUBBERS: tuple[tuple[re.Pattern[str], str], ...] = (
    # credentials inside URLs: rtsp://user:pass@host -> rtsp://***:***@host
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^\s/@:]+:[^\s/@]*@"), r"\1***:***@"),
    (re.compile(r"cctv_edge_[a-z0-9]{8}_[A-Za-z0-9_\-]+"), "cctv_edge_***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-_.=]+"), r"\1***"),
    (re.compile(r"(?i)(bot)\d{5,}:[A-Za-z0-9_\-]{20,}"), r"\1***"),
    (re.compile(r"(?i)((?:api[_-]?key|token|password|secret)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+"), r"\1***"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "AIza***"),
)


def scrub(text: str) -> str:
    for pattern, repl in _SCRUBBERS:
        text = pattern.sub(repl, text)
    return text


class ScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record
            return True
        cleaned = scrub(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = None
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            data["exc"] = scrub(self.formatException(record.exc_info))
        for key in ("store_id", "event_id", "request_id"):
            value = getattr(record, key, None)
            if value is not None:
                data[key] = str(value)
        return json.dumps(data, ensure_ascii=False)


class ScrubbingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return scrub(super().format(record))


_configured = False


def setup_logging(level: str = "INFO", json_format: bool = False) -> None:
    global _configured
    root = logging.getLogger()
    if _configured:
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(ScrubFilter())
    handler.setFormatter(
        JsonFormatter() if json_format else ScrubbingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.handlers = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "botocore", "boto3", "urllib3", "LiteLLM", "litellm", "aiosqlite", "nats"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True
