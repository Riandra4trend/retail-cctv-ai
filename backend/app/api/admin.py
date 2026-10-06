"""Administration: users & assignments, audit log, retention, notification channels
(CV-FR-100..102; docs/api.md section 11)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from cctv_contracts.rules import RuleAction

from app.auth.permissions import Perm
from app.auth.principal import Principal
from app.errors import BadRequest, Conflict, Duplicate, NotFound, ValidationFailed
from app.models import AuditLog, NotificationChannel, Organization, Region, RoleAssignment, Store, User
from app.schemas.admin import (
    AssignmentIn,
    AssignmentsIn,
    AuditLogOut,
    ChannelTestOut,
    NotificationChannelCreate,
    NotificationChannelOut,
    NotificationChannelUpdate,
    RetentionSettingsModel,
    UserCreate,
    UserPatch,
    UserWithAssignments,
)
from app.schemas.common import Page
from app.services import audit, retention, secrets
from app.services.views import assignment_view, scope_names, user_view

from .deps import CtxDep, LocaleDep, PrincipalDep, SessionDep, csv_values, decode_cursor, encode_cursor, load_store, resolve_range

router = APIRouter(tags=["admin"])


# ------------------------------------------------------------------ users
async def _users_out(session: SessionDep, org: Organization | None, users: list[User]) -> list[dict[str, Any]]:
    ids = [u.id for u in users]
    assignments: dict[uuid.UUID, list[RoleAssignment]] = {i: [] for i in ids}
    if ids:
        for a in (await session.execute(select(RoleAssignment).where(RoleAssignment.user_id.in_(ids)).order_by(RoleAssignment.created_at))).scalars():
            assignments[a.user_id].append(a)
    all_assignments = [a for v in assignments.values() for a in v]
    names = await scope_names(session, all_assignments, org.name if org else None)
    return [{**user_view(u), "assignments": [assignment_view(a, names) for a in assignments[u.id]]} for u in users]


async def _validate_assignments(session: SessionDep, org_id: uuid.UUID, items: list[AssignmentIn]) -> list[tuple[str, str, uuid.UUID]]:
    out: list[tuple[str, str, uuid.UUID]] = []
    for i, a in enumerate(items):
        if a.scope_type == "org":
            ok = a.scope_id == org_id
        elif a.scope_type == "region":
            region = await session.get(Region, a.scope_id)
            ok = region is not None and region.org_id == org_id
        else:
            store = await session.get(Store, a.scope_id)
            ok = store is not None and store.org_id == org_id and store.deleted_at is None
        if not ok:
            raise ValidationFailed(
                f"assignment {i + 1}: unknown {a.scope_type} {a.scope_id}",
                details=[{"loc": ["body", "assignments", i, "scope_id"], "msg": f"unknown {a.scope_type}"}],
            )
        key = (a.role, a.scope_type, a.scope_id)
        if key not in out:
            out.append(key)
    return out


async def _org_owner_count(session: SessionDep, org_id: uuid.UUID, exclude_user: uuid.UUID | None = None) -> int:
    stmt = (
        select(func.count(func.distinct(RoleAssignment.user_id)))
        .join(User, User.id == RoleAssignment.user_id)
        .where(RoleAssignment.role == "owner", RoleAssignment.scope_type == "org", RoleAssignment.scope_id == org_id, User.is_active.is_(True))
    )
    if exclude_user is not None:
        stmt = stmt.where(RoleAssignment.user_id != exclude_user)
    return int((await session.execute(stmt)).scalar_one())


async def _user(session: SessionDep, principal: Principal, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or user.org_id != principal.org_id:
        raise NotFound("user not found")
    return user


@router.get("/users", response_model=list[UserWithAssignments])
async def list_users(session: SessionDep, principal: PrincipalDep, q: str | None = None) -> list[dict[str, Any]]:
    principal.require_org(Perm.USERS_MANAGE)
    stmt = select(User).where(User.org_id == principal.org_id)
    if q and q.strip():
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(pattern), func.lower(User.name).like(pattern)))
    users = list((await session.execute(stmt.order_by(User.email))).scalars())
    org = await session.get(Organization, principal.org_id)
    return await _users_out(session, org, users)


@router.post("/users", response_model=UserWithAssignments, status_code=201)
async def create_user(body: UserCreate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.USERS_MANAGE)
    existing = (await session.execute(select(User.id).where(func.lower(User.email) == body.email))).first()
    if existing is not None:
        raise Duplicate("a user with this e-mail already exists")
    user = User(
        id=uuid.uuid4(),
        org_id=principal.org_id,
        email=body.email,
        name=body.name.strip(),
        locale=body.locale,
        is_active=True,
        invited=True,
        invited_by=principal.user.email,
    )
    session.add(user)
    keys = await _validate_assignments(session, principal.org_id, body.assignments)  # type: ignore[arg-type]
    await session.flush()
    for role, scope_type, scope_id in keys:
        session.add(RoleAssignment(id=uuid.uuid4(), user_id=user.id, role=role, scope_type=scope_type, scope_id=scope_id))
    audit.record(
        session,
        principal=principal,
        action="user.create",
        resource_type="user",
        resource_id=user.id,
        details={"email": user.email, "assignments": [{"role": r, "scope_type": t, "scope_id": str(s)} for r, t, s in keys]},
        request=request,
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise Duplicate("a user with this e-mail already exists") from exc
    org = await session.get(Organization, principal.org_id)
    return (await _users_out(session, org, [user]))[0]


@router.patch("/users/{user_id}", response_model=UserWithAssignments)
async def update_user(user_id: uuid.UUID, body: UserPatch, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.USERS_MANAGE)
    user = await _user(session, principal, user_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("is_active") is False and user.is_active:
        is_owner = (
            await session.execute(
                select(RoleAssignment.id).where(
                    RoleAssignment.user_id == user.id, RoleAssignment.role == "owner", RoleAssignment.scope_type == "org"
                )
            )
        ).first()
        if is_owner and await _org_owner_count(session, principal.org_id, exclude_user=user.id) == 0:  # type: ignore[arg-type]
            raise Conflict("cannot deactivate the last organization owner")
    for key in ("name", "locale", "is_active"):
        if data.get(key) is not None:
            setattr(user, key, data[key].strip() if key == "name" else data[key])
    audit.record(session, principal=principal, action="user.update", resource_type="user", resource_id=user.id, details={k: v for k, v in data.items()}, request=request)
    await session.commit()
    org = await session.get(Organization, principal.org_id)
    return (await _users_out(session, org, [user]))[0]


@router.put("/users/{user_id}/assignments", response_model=UserWithAssignments)
async def put_assignments(user_id: uuid.UUID, body: AssignmentsIn, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_org(Perm.USERS_MANAGE)
    user = await _user(session, principal, user_id)
    keys = await _validate_assignments(session, principal.org_id, body.assignments)  # type: ignore[arg-type]
    current = list((await session.execute(select(RoleAssignment).where(RoleAssignment.user_id == user.id))).scalars())
    was_owner = any(a.role == "owner" and a.scope_type == "org" for a in current)
    stays_owner = any(r == "owner" and t == "org" for r, t, _ in keys)
    if was_owner and not stays_owner and await _org_owner_count(session, principal.org_id, exclude_user=user.id) == 0:  # type: ignore[arg-type]
        raise Conflict("cannot remove the last organization owner")
    before = [{"role": a.role, "scope_type": a.scope_type, "scope_id": str(a.scope_id)} for a in current]
    wanted = set(keys)
    for a in current:
        if (a.role, a.scope_type, a.scope_id) not in wanted:
            await session.delete(a)
    have = {(a.role, a.scope_type, a.scope_id) for a in current}
    for role, scope_type, scope_id in keys:
        if (role, scope_type, scope_id) not in have:
            session.add(RoleAssignment(id=uuid.uuid4(), user_id=user.id, role=role, scope_type=scope_type, scope_id=scope_id))
    audit.record(
        session,
        principal=principal,
        action="assignments.update",
        resource_type="user",
        resource_id=user.id,
        details={"before": before, "after": [{"role": r, "scope_type": t, "scope_id": str(s)} for r, t, s in keys]},
        request=request,
    )
    await session.commit()
    org = await session.get(Organization, principal.org_id)
    return (await _users_out(session, org, [user]))[0]


# ------------------------------------------------------------------ audit log
@router.get("/audit-logs", response_model=Page[AuditLogOut])
async def audit_logs(
    session: SessionDep,
    principal: PrincipalDep,
    user_id: uuid.UUID | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    store_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
) -> dict[str, Any]:
    principal.require_any_store(Perm.AUDIT_VIEW)
    start, end = resolve_range(from_, to)
    stmt = select(AuditLog).where(AuditLog.org_id == principal.org_id, AuditLog.at >= start, AuditLog.at < end)
    if not principal.can(Perm.AUDIT_VIEW):
        stores = list(principal.stores_with(Perm.AUDIT_VIEW))
        stmt = stmt.where(AuditLog.store_id.in_(stores))
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if actions := csv_values(action):
        stmt = stmt.where(AuditLog.action.in_(actions))
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
    if store_id:
        stmt = stmt.where(AuditLog.store_id == store_id)
    if (cur := decode_cursor(cursor)) is not None:
        ts, last_id = cur
        stmt = stmt.where(or_(AuditLog.at < ts, and_(AuditLog.at == ts, AuditLog.id < last_id)))
    rows = list((await session.execute(stmt.order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(limit + 1))).scalars())
    next_cursor = encode_cursor(rows[limit - 1].at, rows[limit - 1].id) if len(rows) > limit else None
    items = [
        {
            "id": r.id,
            "at": r.at,
            "user_id": r.user_id,
            "user_email": r.user_email,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "store_id": r.store_id,
            "ip": r.ip,
            "user_agent": r.user_agent,
            "details": r.details or {},
        }
        for r in rows[:limit]
    ]
    return {"items": items, "next_cursor": next_cursor}


# ------------------------------------------------------------------ retention
@router.get("/retention", response_model=RetentionSettingsModel)
async def get_retention(session: SessionDep, principal: PrincipalDep) -> dict[str, int]:
    principal.require_org(Perm.AUDIT_VIEW, Perm.RETENTION_MANAGE)
    row = await retention.get_or_create(session, principal.org_id)
    await session.commit()
    return retention.settings_view(row)


@router.put("/retention", response_model=RetentionSettingsModel)
async def put_retention(body: RetentionSettingsModel, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, int]:
    principal.require_org(Perm.RETENTION_MANAGE)
    errors = retention.validate_bounds(body.model_dump())
    if errors:
        raise ValidationFailed(errors[0], details=[{"loc": ["body"], "msg": e} for e in errors])
    row = await retention.get_or_create(session, principal.org_id)
    before = retention.settings_view(row)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    row.updated_by = principal.user.email
    audit.record(session, principal=principal, action="retention.update", resource_type="retention", resource_id=principal.org_id, details={"before": before, "after": body.model_dump()}, request=request)
    await session.commit()
    return retention.settings_view(row)


# ------------------------------------------------------------------ notification channels
def channel_view(c: NotificationChannel) -> dict[str, Any]:
    return {"id": c.id, "store_id": c.store_id, "channel": c.channel, "name": c.name, "target_masked": c.target_masked, "enabled": c.enabled, "created_at": c.created_at}


def _validate_target(channel: str, target: str) -> str:
    from pydantic import ValidationError

    try:
        action = RuleAction(channel=channel, target=target)  # type: ignore[arg-type]
    except ValidationError as exc:
        msg = exc.errors()[0]["msg"].removeprefix("Value error, ") if exc.errors() else "invalid target"
        raise ValidationFailed(msg, details=[{"loc": ["body", "target"], "msg": msg}]) from exc
    return action.target or target.strip()


def _require_channel_perm(principal: Principal, store_id: uuid.UUID | None) -> None:
    if store_id is None:
        principal.require_org(Perm.NOTIFICATIONS_MANAGE)
    else:
        principal.require_store(store_id, Perm.NOTIFICATIONS_MANAGE)


@router.get("/notification-channels", response_model=list[NotificationChannelOut])
async def list_channels(session: SessionDep, principal: PrincipalDep, store_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    principal.require_any_store(Perm.NOTIFICATIONS_MANAGE)
    stmt = select(NotificationChannel).where(NotificationChannel.org_id == principal.org_id)
    if store_id is not None:
        await load_store(session, principal, store_id, Perm.NOTIFICATIONS_MANAGE)
        stmt = stmt.where(or_(NotificationChannel.store_id == store_id, NotificationChannel.store_id.is_(None)))
    rows = (await session.execute(stmt.order_by(NotificationChannel.created_at))).scalars()
    allowed = principal.stores_with(Perm.NOTIFICATIONS_MANAGE)
    return [channel_view(c) for c in rows if (c.store_id is None and (principal.can(Perm.NOTIFICATIONS_MANAGE) or store_id is not None)) or c.store_id in allowed]


@router.post("/notification-channels", response_model=NotificationChannelOut, status_code=201)
async def create_channel(body: NotificationChannelCreate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    if body.store_id is not None:
        await load_store(session, principal, body.store_id, Perm.NOTIFICATIONS_MANAGE)
    _require_channel_perm(principal, body.store_id)
    target = _validate_target(body.channel, body.target)
    if body.secret and body.channel != "webhook":
        raise BadRequest("a secret only applies to webhook channels")
    ch = NotificationChannel(
        id=uuid.uuid4(),
        org_id=principal.org_id,
        store_id=body.store_id,
        channel=body.channel,
        name=body.name.strip(),
        target_enc=secrets.encrypt(target),
        target_masked=secrets.mask_target(body.channel, target) or "***",
        secret_enc=secrets.encrypt(body.secret) if body.secret else None,
        enabled=body.enabled,
    )
    session.add(ch)
    audit.record(session, principal=principal, action="channel.create", resource_type="notification_channel", resource_id=ch.id, store_id=ch.store_id, details={"channel": ch.channel, "target": ch.target_masked}, request=request)
    await session.commit()
    return channel_view(ch)


async def _channel(session: SessionDep, principal: Principal, channel_id: uuid.UUID) -> NotificationChannel:
    ch = await session.get(NotificationChannel, channel_id)
    if ch is None or ch.org_id != principal.org_id:
        raise NotFound("notification channel not found")
    if ch.store_id is not None:
        await load_store(session, principal, ch.store_id, Perm.NOTIFICATIONS_MANAGE)
    _require_channel_perm(principal, ch.store_id)
    return ch


@router.patch("/notification-channels/{channel_id}", response_model=NotificationChannelOut)
async def update_channel(channel_id: uuid.UUID, body: NotificationChannelUpdate, request: Request, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ch = await _channel(session, principal, channel_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("name"):
        ch.name = data["name"].strip()
    if data.get("target"):
        target = _validate_target(ch.channel, data["target"])
        ch.target_enc = secrets.encrypt(target)
        ch.target_masked = secrets.mask_target(ch.channel, target) or "***"
    if data.get("enabled") is not None:
        ch.enabled = data["enabled"]
    if "secret" in data:
        if data["secret"] and ch.channel != "webhook":
            raise BadRequest("a secret only applies to webhook channels")
        ch.secret_enc = secrets.encrypt(data["secret"]) if data["secret"] else None
    audit.record(session, principal=principal, action="channel.update", resource_type="notification_channel", resource_id=ch.id, store_id=ch.store_id, details={"fields": sorted(data)}, request=request)
    await session.commit()
    return channel_view(ch)


@router.delete("/notification-channels/{channel_id}", status_code=204)
async def delete_channel(channel_id: uuid.UUID, request: Request, session: SessionDep, principal: PrincipalDep) -> Response:
    ch = await _channel(session, principal, channel_id)
    await session.delete(ch)
    audit.record(session, principal=principal, action="channel.delete", resource_type="notification_channel", resource_id=channel_id, store_id=ch.store_id, request=request)
    await session.commit()
    return Response(status_code=204)


@router.post("/notification-channels/{channel_id}/test", response_model=ChannelTestOut)
async def test_channel(channel_id: uuid.UUID, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    ch = await _channel(session, principal, channel_id)
    from app.services.alerts.dispatcher import AlertDispatcher

    dispatcher: AlertDispatcher = ctx.extras.get("dispatcher") or AlertDispatcher(ctx)
    if "dispatcher" not in ctx.extras:
        ctx.extras["dispatcher"] = dispatcher
    result = await dispatcher.send_test(
        ch.channel, secrets.decrypt(ch.target_enc), secrets.decrypt(ch.secret_enc) if ch.secret_enc else None, locale
    )
    return {"ok": result.ok, "error": result.error}

