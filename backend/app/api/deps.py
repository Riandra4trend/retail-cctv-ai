"""FastAPI dependencies: context, DB session, caller identity, locale and query helpers."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal, build_principal
from app.auth.provisioning import resolve_user
from app.context import AppContext
from app.errors import BadRequest, NotFound, StoreForbidden, Unauthenticated, ValidationFailed
from app.models import EdgeDevice, Store, utcnow
from app.services import edge_tokens

MAX_RANGE_DAYS = 400


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


CtxDep = Annotated[AppContext, Depends(get_ctx)]


async def get_session(ctx: CtxDep) -> AsyncIterator[AsyncSession]:
    async with ctx.db.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def parse_locale(header: str | None) -> str:
    """``Accept-Language: id`` or ``en`` (default ``id``)."""
    if not header:
        return "id"
    for part in header.split(","):
        tag = part.split(";")[0].strip().lower()
        if tag.startswith("en"):
            return "en"
        if tag.startswith("id") or tag.startswith("in"):
            return "id"
    return "id"


def get_locale(request: Request) -> str:
    return parse_locale(request.headers.get("accept-language"))


LocaleDep = Annotated[str, Depends(get_locale)]


def bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization")
    if auth and auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        return token or None
    return None


async def principal_from_token(token: str | None, session: AsyncSession, ctx: AppContext) -> Principal:
    if not token:
        raise Unauthenticated()
    claims = await ctx.verifier.verify(token)
    user = await resolve_user(session, claims, ctx.settings)
    return await build_principal(session, user)


async def get_principal(request: Request, session: SessionDep, ctx: CtxDep) -> Principal:
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    principal = await principal_from_token(bearer_token(request), session, ctx)
    request.state.principal = principal
    request.state.user_id = str(principal.id)
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


# ------------------------------------------------------------------ edge device auth
@dataclass
class EdgeAuth:
    device: EdgeDevice
    store: Store


async def get_edge_auth(request: Request, session: SessionDep) -> EdgeAuth:
    token = bearer_token(request)
    parsed = edge_tokens.parse_token(token) if token else None
    if token is None or parsed is None:
        raise Unauthenticated("a valid edge device token is required")
    device = (await session.execute(select(EdgeDevice).where(EdgeDevice.token_prefix == parsed[0]))).scalar_one_or_none()
    if device is None or device.revoked_at is not None or not edge_tokens.verify_token(token, device.token_hash):
        raise Unauthenticated("invalid or revoked edge device token")
    request.state.edge_device_id = device.device_id
    store = await session.get(Store, device.store_id)
    if store is None or store.deleted_at is not None:
        raise Unauthenticated("the store of this edge device no longer exists")
    now = utcnow()
    if device.last_seen_at is None or (now - device.last_seen_at).total_seconds() > 5:
        device.last_seen_at = now
        device.offline_marked_at = None
        await session.commit()
    return EdgeAuth(device=device, store=store)


EdgeAuthDep = Annotated[EdgeAuth, Depends(get_edge_auth)]


# ------------------------------------------------------------------ query helpers
def resolve_range(
    start: datetime | None, end: datetime | None, *, default_hours: int = 24, max_days: int = MAX_RANGE_DAYS
) -> tuple[datetime, datetime]:
    now = utcnow()
    end = (end.replace(tzinfo=UTC) if end and end.tzinfo is None else end.astimezone(UTC) if end else None) or now
    start = (start.replace(tzinfo=UTC) if start and start.tzinfo is None else start.astimezone(UTC) if start else None) or (
        end - timedelta(hours=default_hours)
    )
    if start >= end:
        raise BadRequest("'from' must be before 'to'")
    if end - start > timedelta(days=max_days):
        raise BadRequest(f"the time range may span at most {max_days} days")
    return start, end


def csv_values(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [v.strip() for v in value.split(",") if v.strip()]
    return items or None


def csv_uuids(value: str | None, name: str) -> list[uuid.UUID] | None:
    items = csv_values(value)
    if items is None:
        return None
    out: list[uuid.UUID] = []
    for i, item in enumerate(items):
        try:
            out.append(uuid.UUID(item))
        except ValueError as exc:
            raise ValidationFailed(
                f"{name} must be a comma separated list of UUIDs", details=[{"loc": ["query", name, i], "msg": "invalid UUID"}]
            ) from exc
    return out


def encode_cursor(ts: datetime, item_id: uuid.UUID) -> str:
    raw = json.dumps({"t": ts.astimezone(UTC).isoformat(), "id": str(item_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[datetime, uuid.UUID] | None:
    if not cursor:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        return datetime.fromisoformat(data["t"]), uuid.UUID(data["id"])
    except (ValueError, KeyError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
        raise BadRequest("invalid cursor") from exc


async def load_store(session: AsyncSession, principal: Principal, store_id: uuid.UUID, *perms: str) -> Store:
    store = await session.get(Store, store_id)
    if store is None or store.deleted_at is not None:
        if store is not None or principal.org_permissions:
            raise NotFound("store not found")
        raise StoreForbidden()
    if store.org_id != principal.org_id:
        raise StoreForbidden()
    principal.require_store(store_id, *perms)
    return store
