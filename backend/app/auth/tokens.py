"""Access-token verification.

* ``oidc`` (production): Keycloak RS256 JWTs. Keys come from ``CCTV_OIDC_JWKS_URL`` (in-cluster
  URL) while the ``iss`` claim is checked against ``CCTV_OIDC_ISSUER`` (browser-facing URL); the
  two differ behind Docker/Kubernetes networking. Keys are cached and re-fetched on an unknown
  ``kid`` (key rotation), at most every 30 seconds.
* ``dev``: HS256 tokens issued by ``POST /auth/dev-login``; refused when ``CCTV_ENV=production``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from app.config import Settings
from app.errors import AppError, TokenExpired, Unauthenticated

log = logging.getLogger(__name__)

DEV_ISSUER = "cctv-dev"
DEV_AUDIENCE = "cctv-api"


@dataclass
class TokenClaims:
    sub: str
    email: str | None
    name: str | None
    locale: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def _claims_from(payload: dict[str, Any]) -> TokenClaims:
    sub = payload.get("sub")
    if not sub:
        raise Unauthenticated("token has no subject")
    email = payload.get("email") or (payload.get("preferred_username") if "@" in str(payload.get("preferred_username", "")) else None)
    name = payload.get("name") or " ".join(x for x in (payload.get("given_name"), payload.get("family_name")) if x) or None
    locale = payload.get("locale")
    return TokenClaims(sub=str(sub), email=str(email).lower() if email else None, name=name, locale=locale, raw=payload)


class TokenVerifier:
    mode = "base"

    async def verify(self, token: str) -> TokenClaims:  # pragma: no cover - interface
        raise NotImplementedError

    async def close(self) -> None:
        return None


class DevTokenVerifier(TokenVerifier):
    mode = "dev"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        secret = settings.dev_jwt_secret.get_secret_value() if settings.dev_jwt_secret else None
        self._key = secret.encode("utf-8") if secret else settings.derive_key("dev-jwt")

    def issue(self, email: str, name: str | None = None) -> tuple[str, int]:
        now = int(time.time())
        ttl = self.settings.dev_token_ttl_seconds
        email = email.strip().lower()
        payload = {
            "iss": DEV_ISSUER,
            "aud": DEV_AUDIENCE,
            "sub": f"dev:{email}",
            "email": email,
            "name": name or email.split("@")[0].replace(".", " ").title(),
            "iat": now,
            "nbf": now - 5,
            "exp": now + ttl,
        }
        return jwt.encode(payload, self._key, algorithm="HS256"), ttl

    async def verify(self, token: str) -> TokenClaims:
        try:
            payload = jwt.decode(
                token,
                self._key,
                algorithms=["HS256"],
                issuer=DEV_ISSUER,
                audience=DEV_AUDIENCE,
                leeway=self.settings.oidc_leeway_seconds,
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpired() from exc
        except jwt.PyJWTError as exc:
            raise Unauthenticated("invalid access token") from exc
        return _claims_from(payload)


class OIDCTokenVerifier(TokenVerifier):
    mode = "oidc"
    _MIN_REFRESH_INTERVAL = 10.0  # protects the IdP from floods of unknown kids

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        if not settings.oidc_issuer or not settings.oidc_jwks_url:
            raise ValueError("OIDC verifier needs CCTV_OIDC_ISSUER and CCTV_OIDC_JWKS_URL")
        self.settings = settings
        self.issuer = settings.oidc_issuer.rstrip("/")
        self.jwks_url = settings.oidc_jwks_url
        self.audience = settings.oidc_audience
        self._http = http
        self._own_http = http is None
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=5.0)
        return self._http

    async def _refresh(self, force: bool = False) -> None:
        async with self._lock:
            age = time.monotonic() - self._fetched_at
            if not force and self._keys and age < self.settings.oidc_jwks_cache_seconds:
                return
            if force and age < self._MIN_REFRESH_INTERVAL and self._keys:
                return
            client = await self._client()
            try:
                resp = await client.get(self.jwks_url)
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                log.warning("JWKS fetch from %s failed: %s", self.jwks_url, exc)
                if not self._keys:
                    raise AppError("identity provider unavailable", code="auth_unavailable", status_code=503) from exc
                return
            keys: dict[str, jwt.PyJWK] = {}
            for jwk in data.get("keys", []):
                if jwk.get("use", "sig") != "sig":
                    continue
                try:
                    keys[jwk.get("kid", "")] = jwt.PyJWK(jwk)
                except jwt.PyJWTError:
                    continue
            self._keys = keys
            self._fetched_at = time.monotonic()

    async def _key_for(self, kid: str | None) -> jwt.PyJWK:
        await self._refresh()
        key = self._keys.get(kid or "")
        if key is None and kid is None and len(self._keys) == 1:
            return next(iter(self._keys.values()))
        if key is None:
            await self._refresh(force=True)
            key = self._keys.get(kid or "")
        if key is None:
            raise Unauthenticated("token signed with an unknown key")
        return key

    async def verify(self, token: str) -> TokenClaims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise Unauthenticated("malformed access token") from exc
        if header.get("alg") != "RS256":
            raise Unauthenticated("unsupported token algorithm")
        key = await self._key_for(header.get("kid"))
        try:
            payload = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                options={"verify_aud": False, "require": ["exp", "iat", "sub"]},
                leeway=self.settings.oidc_leeway_seconds,
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpired() from exc
        except jwt.InvalidIssuerError as exc:
            raise Unauthenticated("token issuer mismatch") from exc
        except jwt.PyJWTError as exc:
            raise Unauthenticated("invalid access token") from exc
        if self.audience:
            aud = payload.get("aud")
            auds = set(aud) if isinstance(aud, list) else ({aud} if aud else set())
            if self.audience not in auds and payload.get("azp") != self.audience:
                raise Unauthenticated("token audience mismatch")
        return _claims_from(payload)

    async def close(self) -> None:
        if self._own_http and self._http is not None:
            await self._http.aclose()


def create_verifier(settings: Settings) -> TokenVerifier:
    if settings.auth_mode == "dev":
        return DevTokenVerifier(settings)
    return OIDCTokenVerifier(settings)
