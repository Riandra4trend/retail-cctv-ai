"""Encryption of secrets at rest (camera stream URLs, channel targets/secrets) and masking."""

from __future__ import annotations

import base64
import hashlib
import re
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings, get_settings

_SENSITIVE_QUERY_KEYS = {"user", "username", "usr", "password", "pass", "pwd", "passwd", "token", "auth", "key", "secret", "apikey", "api_key"}


@lru_cache(maxsize=4)
def _fernet(secret_fingerprint: str, key: bytes) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(key))


def fernet(settings: Settings | None = None) -> Fernet:
    s = settings or get_settings()
    key = s.derive_key("fernet")
    return _fernet(hashlib.sha256(key).hexdigest(), key)


def encrypt(value: str, settings: Settings | None = None) -> str:
    return fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(token: str, settings: Settings | None = None) -> str:
    try:
        return fernet(settings).decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:  # wrong CCTV_SECRET_KEY or corrupted value
        raise ValueError("unable to decrypt secret (was CCTV_SECRET_KEY changed?)") from exc


def target_hash(value: str | None) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def mask_url(url: str) -> str:
    """Hide credentials: ``rtsp://user:pass@host/x`` -> ``rtsp://***:***@host/x``."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return re.sub(r"//[^/@]*@", "//***:***@", url)
    netloc = parts.netloc
    if "@" in netloc:
        creds, host = netloc.rsplit("@", 1)
        netloc = ("***:***@" if ":" in creds else "***@") + host
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        query = urlencode([(k, "***" if k.lower() in _SENSITIVE_QUERY_KEYS else v) for k, v in pairs], safe="*")
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def mask_target(channel: str, target: str | None) -> str | None:
    """Mask a notification target for display (chat ids, phone numbers, e-mails, URLs)."""
    if not target:
        return None
    t = target.strip()
    if channel == "email" and "@" in t:
        local, domain = t.split("@", 1)
        return (local[:2] + "***@" + domain) if len(local) > 2 else ("***@" + domain)
    if channel == "webhook":
        try:
            parts = urlsplit(t)
            return f"{parts.scheme}://{parts.hostname or ''}/***"
        except ValueError:
            return "***"
    if channel == "telegram" and t.startswith("@"):
        return t[:3] + "***" if len(t) > 4 else "@***"
    if len(t) <= 4:
        return "***"
    keep_head = 3 if t.startswith(("+", "-")) else 2
    return t[:keep_head] + "*" * max(3, len(t) - keep_head - 4) + t[-4:]
