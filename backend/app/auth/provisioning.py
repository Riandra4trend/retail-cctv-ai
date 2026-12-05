"""Map token claims to a user row.

Matching: by ``sub`` first, then by e-mail (invited users get their ``sub`` linked and are
activated on first login). ``CCTV_BOOTSTRAP_ADMIN_EMAIL`` becomes an org-scope owner on first
login (creating the organization ``CCTV_BOOTSTRAP_ORG_NAME`` when none exists). Anyone else gets a
user row without role assignments, i.e. ``/me`` with empty permissions until an admin grants
access. Deactivated users are refused with 403.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import Forbidden, Unauthenticated
from app.models import Organization, RoleAssignment, User, utcnow

from .tokens import TokenClaims

log = logging.getLogger(__name__)

_LOGIN_TOUCH_INTERVAL = timedelta(minutes=5)


async def ensure_org(session: AsyncSession, name: str) -> Organization:
    org = (await session.execute(select(Organization).order_by(Organization.created_at).limit(1))).scalar_one_or_none()
    if org is None:
        from app.services.org_settings import default_org_settings

        org = Organization(id=uuid.uuid4(), name=name, default_locale="id", settings=default_org_settings())
        session.add(org)
        await session.flush()
    return org


async def _sole_org_id(session: AsyncSession) -> uuid.UUID | None:
    ids = (await session.execute(select(Organization.id).limit(2))).scalars().all()
    return ids[0] if len(ids) == 1 else None


async def resolve_user(session: AsyncSession, claims: TokenClaims, settings: Settings) -> User:
    for attempt in range(2):
        try:
            user = await _resolve(session, claims, settings)
            if session.new or session.dirty:
                await session.commit()
            return user
        except IntegrityError:
            # Two first requests raced to create/link the same user; retry once.
            await session.rollback()
            if attempt:
                raise
    raise Unauthenticated()  # pragma: no cover


async def _resolve(session: AsyncSession, claims: TokenClaims, settings: Settings) -> User:
    now = utcnow()
    user = (await session.execute(select(User).where(User.sub == claims.sub))).scalar_one_or_none()
    email = (claims.email or "").lower() or None
    if user is None and email:
        user = (await session.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
        if user is not None:
            if user.sub and user.sub != claims.sub:
                log.warning("user %s logged in with a new subject; relinking", user.id)
            user.sub = claims.sub
            if user.activated_at is None:
                user.activated_at = now
            if not user.name and claims.name:
                user.name = claims.name
            await _bootstrap_owner(session, user, settings)
    if user is None:
        if not email:
            raise Unauthenticated("token has no e-mail claim")
        is_bootstrap = bool(settings.bootstrap_admin_email) and email == settings.bootstrap_admin_email.strip().lower()
        org_id: uuid.UUID | None
        if is_bootstrap:
            org_id = (await ensure_org(session, settings.bootstrap_org_name)).id
        else:
            org_id = await _sole_org_id(session)
        user = User(
            id=uuid.uuid4(),
            org_id=org_id,
            email=email,
            name=claims.name or email.split("@")[0],
            locale=claims.locale if claims.locale in ("id", "en") else "id",
            sub=claims.sub,
            is_active=True,
            invited=False,
            activated_at=now,
            last_login_at=now,
        )
        session.add(user)
        await session.flush()
        if is_bootstrap:
            await _bootstrap_owner(session, user, settings)
    if not user.is_active:
        raise Forbidden("this account has been deactivated")
    if user.last_login_at is None or now - user.last_login_at > _LOGIN_TOUCH_INTERVAL:
        user.last_login_at = now
    return user


async def _bootstrap_owner(session: AsyncSession, user: User, settings: Settings) -> None:
    if not settings.bootstrap_admin_email or user.email.lower() != settings.bootstrap_admin_email.strip().lower():
        return
    if user.org_id is None:
        user.org_id = (await ensure_org(session, settings.bootstrap_org_name)).id
    existing = (
        await session.execute(
            select(RoleAssignment.id).where(
                RoleAssignment.user_id == user.id,
                RoleAssignment.role == "owner",
                RoleAssignment.scope_type == "org",
            )
        )
    ).first()
    if existing is None:
        any_assignment = (await session.execute(select(RoleAssignment.id).where(RoleAssignment.user_id == user.id))).first()
        if any_assignment is None:
            session.add(RoleAssignment(id=uuid.uuid4(), user_id=user.id, role="owner", scope_type="org", scope_id=user.org_id))
            log.info("bootstrap admin granted owner at org scope", extra={"user_id": str(user.id)})
