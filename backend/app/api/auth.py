"""Auth & identity (docs/api.md section 2)."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.auth.permissions import sorted_perms
from app.auth.tokens import DevTokenVerifier
from app.errors import BadRequest, NotFound
from app.models import Organization, Store
from app.schemas.auth import AuthConfig, DevLoginIn, MeOut, MePatch, TokenOut
from app.services.views import assignment_view, org_view, scope_names, store_summary, user_view

from .deps import CtxDep, PrincipalDep, SessionDep

router = APIRouter(tags=["auth"])


@router.get("/auth/config", response_model=AuthConfig)
async def auth_config(ctx: CtxDep) -> dict[str, object]:
    s = ctx.settings
    if s.auth_mode == "dev":
        return {"mode": "dev", "issuer": None, "client_id": None, "audience": None}
    return {"mode": "oidc", "issuer": s.oidc_issuer, "client_id": s.oidc_client_id, "audience": s.oidc_audience}


@router.post("/auth/dev-login", response_model=TokenOut)
async def dev_login(body: DevLoginIn, ctx: CtxDep) -> dict[str, object]:
    verifier = ctx.verifier
    if ctx.settings.auth_mode != "dev" or not isinstance(verifier, DevTokenVerifier):
        raise NotFound()
    email = body.email.strip().lower()
    if "@" not in email:
        raise BadRequest("a valid e-mail address is required")
    token, ttl = verifier.issue(email)
    return {"access_token": token, "token_type": "bearer", "expires_in": ttl}


async def build_me(session: SessionDep, principal: PrincipalDep) -> dict[str, object]:
    org = await session.get(Organization, principal.org_id) if principal.org_id else None
    names = await scope_names(session, principal.assignments, org.name if org else None)
    stores = []
    if principal.store_ids:
        stores = list(
            (
                await session.execute(
                    select(Store).where(Store.id.in_(principal.store_ids), Store.deleted_at.is_(None)).order_by(Store.name)
                )
            ).scalars()
        )
    return {
        "user": user_view(principal.user),
        "org": org_view(org) if org else None,
        "assignments": [assignment_view(a, names) for a in principal.assignments],
        "org_permissions": sorted_perms(principal.org_permissions),
        "store_permissions": {sid: sorted_perms(perms) for sid, perms in principal.store_permissions.items()},
        "stores": [store_summary(s) for s in stores],
    }


@router.get("/me", response_model=MeOut)
async def get_me(session: SessionDep, principal: PrincipalDep) -> dict[str, object]:
    return await build_me(session, principal)


@router.patch("/me", response_model=MeOut)
async def patch_me(body: MePatch, session: SessionDep, principal: PrincipalDep) -> dict[str, object]:
    data = body.model_dump(exclude_unset=True)
    user = principal.user
    if data.get("name") is not None:
        user.name = data["name"].strip()
    if data.get("locale") is not None:
        user.locale = data["locale"]
        principal.locale = data["locale"]
    await session.commit()
    return await build_me(session, principal)
