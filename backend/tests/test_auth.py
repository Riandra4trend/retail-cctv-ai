from __future__ import annotations

import time
import uuid

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa

from app.auth.tokens import OIDCTokenVerifier
from app.config import Settings, reset_settings_cache
from app.errors import TokenExpired, Unauthenticated

from .conftest import Harness, World




async def test_auth_config_and_dev_login(harness: Harness) -> None:
    r = await harness.client.get("/api/v1/auth/config")
    assert r.json() == {"mode": "dev", "issuer": None, "client_id": None, "audience": None}
    r = await harness.client.post("/api/v1/auth/dev-login", json={"email": "Someone@Example.com"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    decoded = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert decoded["email"] == "someone@example.com"


async def test_unauthenticated_and_bad_tokens(harness: Harness) -> None:
    r = await harness.client.get("/api/v1/me", headers={"X-Request-ID": "req-test-1"})
    assert r.status_code == 401
    assert r.json() == {"error": {"code": "unauthenticated", "message": "authentication required", "details": None, "request_id": "req-test-1"}}
    assert r.headers["x-request-id"] == "req-test-1"
    r = await harness.client.get("/api/v1/me", headers={"Authorization": "Bearer nonsense"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated"


async def test_expired_dev_token(harness: Harness) -> None:
    key = harness.ctx.settings.derive_key("dev-jwt")
    now = int(time.time())
    token = jwt.encode({"iss": "cctv-dev", "aud": "cctv-api", "sub": "dev:x@y.z", "email": "x@y.z", "iat": now - 7200, "exp": now - 3600}, key, algorithm="HS256")
    r = await harness.client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "token_expired"


async def test_me_permissions_and_patch(harness: Harness, world: World) -> None:
    h = await harness.headers(world.users["manager_a"])
    r = await harness.client.get("/api/v1/me", headers=h)
    assert r.status_code == 200
    me = r.json()
    assert me["org"]["name"] == "Test Org"
    assert me["org_permissions"] == []
    assert list(me["store_permissions"]) == [str(world.store_a)]
    perms = me["store_permissions"][str(world.store_a)]
    assert "zones.manage" in perms and "clips.view" in perms and "cameras.manage" not in perms
    assert [s["code"] for s in me["stores"]] == ["A"]
    assert me["assignments"][0]["scope_name"] == "Store A"
    r = await harness.client.patch("/api/v1/me", json={"name": "Budi", "locale": "id"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["name"] == "Budi" and r.json()["user"]["locale"] == "id"

    owner = await harness.client.get("/api/v1/me", headers=await harness.headers(world.users["owner"]))
    o = owner.json()
    assert "org.manage" in o["org_permissions"] and len(o["store_permissions"]) == 2
    assert [s["code"] for s in o["stores"]] == ["A", "B"]
    area = (await harness.client.get("/api/v1/me", headers=await harness.headers(world.users["area"]))).json()
    assert area["org_permissions"] == [] and len(area["store_permissions"]) == 2
    assert area["assignments"][0]["scope_type"] == "region" and area["assignments"][0]["scope_name"] == "Region 1"


async def test_unknown_user_gets_empty_permissions(harness: Harness, world: World) -> None:
    h = await harness.headers("stranger@t.local")
    r = await harness.client.get("/api/v1/me", headers=h)
    assert r.status_code == 200
    me = r.json()
    assert me["org_permissions"] == [] and me["store_permissions"] == {} and me["stores"] == []
    r = await harness.client.get("/api/v1/stores", headers=h)
    assert r.json() == []
    r = await harness.client.get(f"/api/v1/stores/{world.store_a}", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "store_forbidden"


async def test_deactivated_user_forbidden(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    users = (await harness.client.get("/api/v1/users", headers=owner)).json()
    analyst = next(u for u in users if u["email"] == world.users["analyst"])
    h = await harness.headers(world.users["analyst"])
    assert (await harness.client.get("/api/v1/me", headers=h)).status_code == 200
    r = await harness.client.patch(f"/api/v1/users/{analyst['id']}", json={"is_active": False}, headers=owner)
    assert r.status_code == 200 and r.json()["is_active"] is False
    r = await harness.client.get("/api/v1/me", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


async def test_invited_user_activated_on_first_login(harness: Harness, world: World) -> None:
    owner = await harness.headers(world.users["owner"])
    r = await harness.client.post(
        "/api/v1/users",
        json={"email": "new.manager@t.local", "name": "New", "assignments": [{"role": "store_manager", "scope_type": "store", "scope_id": str(world.store_b)}]},
        headers=owner,
    )
    assert r.status_code == 201
    assert r.json()["last_login_at"] is None
    h = await harness.headers("new.manager@t.local")
    me = (await harness.client.get("/api/v1/me", headers=h)).json()
    assert list(me["store_permissions"]) == [str(world.store_b)]
    assert me["user"]["last_login_at"] is not None


async def test_bootstrap_admin_creates_org(env: dict[str, str], monkeypatch: pytest.MonkeyPatch, bus) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("CCTV_BOOTSTRAP_ADMIN_EMAIL", "boss@corp.test")
    monkeypatch.setenv("CCTV_BOOTSTRAP_ORG_NAME", "Corp")
    reset_settings_cache()
    from app.main import create_app

    app = create_app(bus=bus)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            tok = (await c.post("/api/v1/auth/dev-login", json={"email": "boss@corp.test"})).json()["access_token"]
            me = (await c.get("/api/v1/me", headers={"Authorization": f"Bearer {tok}"})).json()
            assert me["org"]["name"] == "Corp"
            assert "org.manage" in me["org_permissions"]
            assert me["assignments"][0]["role"] == "owner"


@pytest.mark.filterwarnings("ignore::pytest.PytestWarning")
def test_production_refuses_dev_auth(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    monkeypatch.setenv("CCTV_ENV", "production")
    reset_settings_cache()
    from app.main import create_app

    with pytest.raises(RuntimeError, match="CCTV_AUTH_MODE=dev"):
        create_app()


async def test_dev_login_disabled_in_oidc_mode(harness: Harness) -> None:
    harness.ctx.settings.auth_mode = "oidc"  # type: ignore[misc]
    try:
        r = await harness.client.post("/api/v1/auth/dev-login", json={"email": "a@b.c"})
        assert r.status_code == 404
    finally:
        harness.ctx.settings.auth_mode = "dev"  # type: ignore[misc]


# ------------------------------------------------------------------ OIDC
ISSUER = "http://localhost:8080/realms/cctv"  # browser-facing
JWKS_URL = "http://keycloak:8080/realms/cctv/protocol/openid-connect/certs"  # in-cluster


def _rsa() -> tuple[rsa.RSAPrivateKey, dict[str, object]]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return key, jwk


def _token(key: rsa.RSAPrivateKey, kid: str, **claims: object) -> str:
    now = int(time.time())
    payload = {"iss": ISSUER, "sub": str(uuid.uuid4()), "email": "kc@corp.test", "name": "KC User", "aud": "account", "azp": "cctv-web", "iat": now, "exp": now + 300}
    payload.update(claims)
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": kid})


def _oidc_settings(**kw: object) -> Settings:
    return Settings(auth_mode="oidc", oidc_issuer=ISSUER, oidc_jwks_url=JWKS_URL, oidc_audience=kw.pop("aud", "cctv-web"), secret_key="x" * 40, **kw)  # type: ignore[arg-type]


@respx.mock
async def test_oidc_valid_token_issuer_jwks_split() -> None:
    key, jwk = _rsa()
    jwk["kid"] = "k1"
    route = respx.get(JWKS_URL).mock(return_value=httpx.Response(200, json={"keys": [jwk]}))
    v = OIDCTokenVerifier(_oidc_settings())
    claims = await v.verify(_token(key, "k1"))
    assert claims.email == "kc@corp.test" and claims.name == "KC User"
    assert route.call_count == 1
    await v.verify(_token(key, "k1"))
    assert route.call_count == 1  # cached
    await v.close()


@respx.mock
async def test_oidc_rejections() -> None:
    key, jwk = _rsa()
    jwk["kid"] = "k1"
    respx.get(JWKS_URL).mock(return_value=httpx.Response(200, json={"keys": [jwk]}))
    v = OIDCTokenVerifier(_oidc_settings())
    with pytest.raises(TokenExpired):
        await v.verify(_token(key, "k1", exp=int(time.time()) - 120, iat=int(time.time()) - 600))
    with pytest.raises(Unauthenticated, match="issuer"):
        await v.verify(_token(key, "k1", iss=JWKS_URL.rsplit("/protocol", 1)[0]))
    with pytest.raises(Unauthenticated, match="audience"):
        await v.verify(_token(key, "k1", aud="other", azp="other-client"))
    other_key, _ = _rsa()
    with pytest.raises(Unauthenticated):
        await v.verify(_token(other_key, "k1"))
    await v.close()


@respx.mock
async def test_oidc_key_rotation_refetches_jwks() -> None:
    key1, jwk1 = _rsa()
    key2, jwk2 = _rsa()
    jwk1["kid"], jwk2["kid"] = "old", "new"
    route = respx.get(JWKS_URL).mock(side_effect=[httpx.Response(200, json={"keys": [jwk1]}), httpx.Response(200, json={"keys": [jwk1, jwk2]})])
    v = OIDCTokenVerifier(_oidc_settings())
    v._MIN_REFRESH_INTERVAL = 0.0
    await v.verify(_token(key1, "old"))
    claims = await v.verify(_token(key2, "new"))
    assert claims.sub and route.call_count == 2
    await v.close()


@respx.mock
async def test_oidc_mode_end_to_end(env: dict[str, str], monkeypatch: pytest.MonkeyPatch, bus) -> None:  # type: ignore[no-untyped-def]
    key, jwk = _rsa()
    jwk["kid"] = "k1"
    respx.get(JWKS_URL).mock(return_value=httpx.Response(200, json={"keys": [jwk]}))
    monkeypatch.setenv("CCTV_AUTH_MODE", "oidc")
    monkeypatch.setenv("CCTV_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("CCTV_OIDC_JWKS_URL", JWKS_URL)
    monkeypatch.setenv("CCTV_OIDC_AUDIENCE", "cctv-web")
    reset_settings_cache()
    from app.main import create_app

    app = create_app(bus=bus)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            cfg = (await c.get("/api/v1/auth/config")).json()
            assert cfg == {"mode": "oidc", "issuer": ISSUER, "client_id": "cctv-web", "audience": "cctv-web"}
            assert (await c.post("/api/v1/auth/dev-login", json={"email": "a@b.c"})).status_code == 404
            r = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {_token(key, 'k1')}"})
            assert r.status_code == 200 and r.json()["user"]["email"] == "kc@corp.test"
            r = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {_token(key, 'k1', exp=int(time.time()) - 100, iat=int(time.time()) - 500)}"})
            assert r.status_code == 401 and r.json()["error"]["code"] == "token_expired"
