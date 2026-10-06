"""The authenticated caller with effective permissions per store (scope resolution)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Forbidden, StoreForbidden
from app.models import RoleAssignment, Store, User

from .permissions import Perm, ScopeType, role_permissions


@dataclass
class Principal:
    user: User
    org_id: uuid.UUID | None
    assignments: list[RoleAssignment] = field(default_factory=list)
    org_permissions: set[str] = field(default_factory=set)
    store_permissions: dict[uuid.UUID, set[str]] = field(default_factory=dict)
    locale: str = "id"

    @property
    def id(self) -> uuid.UUID:
        return self.user.id

    @property
    def display_name(self) -> str:
        return self.user.name or self.user.email

    @property
    def store_ids(self) -> set[uuid.UUID]:
        return set(self.store_permissions)

    def can(self, perm: Perm | str, store_id: uuid.UUID | None = None) -> bool:
        p = str(perm)
        if store_id is None:
            return p in self.org_permissions
        return p in self.store_permissions.get(store_id, set())

    def can_any_store(self, perm: Perm | str) -> bool:
        p = str(perm)
        return p in self.org_permissions or any(p in perms for perms in self.store_permissions.values())

    def stores_with(self, *perms: Perm | str) -> set[uuid.UUID]:
        wanted = {str(p) for p in perms}
        return {sid for sid, granted in self.store_permissions.items() if granted & wanted}

    def require_org(self, *perms: Perm | str) -> None:
        """At least one of ``perms`` granted at organization scope."""
        if not any(str(p) in self.org_permissions for p in perms):
            raise Forbidden()

    def require_store(self, store_id: uuid.UUID, *perms: Perm | str) -> None:
        """Store accessible (else ``store_forbidden``) and at least one of ``perms`` granted there."""
        granted = self.store_permissions.get(store_id)
        if not granted:
            raise StoreForbidden()
        if perms and not any(str(p) in granted for p in perms):
            raise Forbidden()

    def can_region(self, perm: Perm | str, region_id: uuid.UUID) -> bool:
        p = str(perm)
        if p in self.org_permissions:
            return True
        return any(
            a.scope_type == ScopeType.REGION and a.scope_id == region_id and p in {x.value for x in role_permissions(a.role)}
            for a in self.assignments
        )

    def require_any_store(self, *perms: Perm | str) -> None:
        if not any(self.can_any_store(p) for p in perms):
            raise Forbidden()

    def filter_stores(self, store_ids: Iterable[uuid.UUID] | None, *perms: Perm | str) -> list[uuid.UUID]:
        """Requested stores the caller may use (silently dropping others); all permitted when ``None``."""
        allowed = self.stores_with(*perms)
        if store_ids is None:
            return sorted(allowed, key=str)
        return [s for s in dict.fromkeys(store_ids) if s in allowed]


async def build_principal(session: AsyncSession, user: User) -> Principal:
    assignments = list(
        (await session.execute(select(RoleAssignment).where(RoleAssignment.user_id == user.id))).scalars().all()
    )
    principal = Principal(user=user, org_id=user.org_id, assignments=assignments, locale=user.locale or "id")
    if user.org_id is None or not user.is_active:
        return principal
    stores = (
        await session.execute(
            select(Store.id, Store.region_id).where(Store.org_id == user.org_id, Store.deleted_at.is_(None))
        )
    ).all()
    perms: dict[uuid.UUID, set[str]] = {}
    for a in assignments:
        granted = {p.value for p in role_permissions(a.role)}
        if not granted:
            continue
        if a.scope_type == ScopeType.ORG:
            if a.scope_id != user.org_id:
                continue
            principal.org_permissions |= granted
            targets = [sid for sid, _ in stores]
        elif a.scope_type == ScopeType.REGION:
            targets = [sid for sid, region_id in stores if region_id == a.scope_id]
        else:
            targets = [sid for sid, _ in stores if sid == a.scope_id]
        for sid in targets:
            perms.setdefault(sid, set()).update(granted)
    principal.store_permissions = perms
    return principal
