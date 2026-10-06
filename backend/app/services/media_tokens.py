"""Short-lived HMAC-signed media capabilities (``GET /media/stream/{token}``)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import Settings
from app.errors import Forbidden


@dataclass(frozen=True)
class MediaToken:
    key: str
    content_type: str
    exp: int
    uid: str | None
    purpose: str
    disposition: str  # "inline" | "attachment"
    filename: str | None

    @property
    def expires_at(self) -> datetime:
        return datetime.fromtimestamp(self.exp, UTC)


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class MediaSigner:
    def __init__(self, settings: Settings) -> None:
        self._key = settings.derive_key("media-token")
        self.settings = settings

    def issue(
        self,
        key: str,
        *,
        content_type: str,
        ttl_seconds: int | None = None,
        uid: str | None = None,
        purpose: str = "media",
        disposition: str = "inline",
        filename: str | None = None,
    ) -> tuple[str, MediaToken]:
        ttl = ttl_seconds if ttl_seconds is not None else self.settings.media_token_ttl_seconds
        tok = MediaToken(
            key=key,
            content_type=content_type,
            exp=int(time.time()) + int(ttl),
            uid=uid,
            purpose=purpose,
            disposition=disposition,
            filename=filename,
        )
        payload = {
            "k": tok.key,
            "ct": tok.content_type,
            "exp": tok.exp,
            "uid": tok.uid,
            "p": tok.purpose,
            "d": tok.disposition,
            "fn": tok.filename,
        }
        body = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        sig = _b64e(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
        return f"{body}.{sig}", tok

    def verify(self, token: str, *, now: float | None = None) -> MediaToken:
        try:
            body, sig = token.split(".", 1)
            expected = _b64e(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
            if not hmac.compare_digest(expected, sig):
                raise Forbidden("invalid media token")
            data = json.loads(_b64d(body))
            tok = MediaToken(
                key=str(data["k"]),
                content_type=str(data["ct"]),
                exp=int(data["exp"]),
                uid=data.get("uid"),
                purpose=str(data.get("p", "media")),
                disposition=str(data.get("d", "inline")),
                filename=data.get("fn"),
            )
        except Forbidden:
            raise
        except Exception as exc:
            raise Forbidden("invalid media token") from exc
        if tok.exp < (now if now is not None else time.time()):
            raise Forbidden("the media link has expired")
        return tok

    def url_for(self, token: str) -> str:
        base = self.settings.public_api_url.rstrip("/")
        return f"{base}{self.settings.api_prefix}/media/stream/{token}"
