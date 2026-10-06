"""Rules (CV-FR-80, 81, 86; docs/api.md section 6)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import ValidationError
from sqlalchemy import func, or_, select

from cctv_contracts.enums import AlertChannel, ZoneType
from cctv_contracts.rules import METRICS, RULE_TEMPLATES, Operator, RuleSpec, RuleSubject, ScheduleMode, describe_rule

from app.auth.permissions import Perm
from app.auth.principal import Principal
from app.errors import BadRequest, Forbidden, NotFound, pydantic_error_messages, validation_failed_from
from app.models import RULE_SPEC_FIELDS, Camera, Event, Organization, Rule, Store, Zone, utcnow
from app.schemas.rules import RuleCatalog, RuleCreate, RuleFromTextIn, RuleFromTextOut, RuleOut, RulePatch, RuleValidateIn, RuleValidateOut
from app.services import audit
from app.services.org_settings import feature_flags, org_settings
from app.services.rule_store import new_rule_from_spec, rule_applies_to_store, rule_to_spec, spec_to_columns

from .deps import CtxDep, LocaleDep, PrincipalDep, SessionDep, load_store
from .ratelimit import limiter

router = APIRouter(tags=["rules"])

OPERATOR_LABELS = {
    ">": ("above", "lebih dari"),
    ">=": ("at least", "minimal"),
    "<": ("below", "kurang dari"),
    "<=": ("at most", "maksimal"),
    "==": ("is", "adalah"),
    "!=": ("is not", "bukan"),
    "in": ("is one of", "salah satu dari"),
}


@router.get("/rules/catalog", response_model=RuleCatalog)
async def catalog(session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    org = await session.get(Organization, principal.org_id) if principal.org_id else None
    return {
        "subjects": [s.value for s in RuleSubject],
        "operators": [{"value": o.value, "label_en": OPERATOR_LABELS[o.value][0], "label_id": OPERATOR_LABELS[o.value][1]} for o in Operator],
        "metrics": [m.to_dict() for m in METRICS.values()],
        "templates": [t.to_dict() for t in RULE_TEMPLATES.values()],
        "channels": [c.value for c in AlertChannel],
        "schedule_modes": [m.value for m in ScheduleMode],
        "zone_types": [z.value for z in ZoneType],
        "feature_flags": feature_flags(org.settings if org else None),
    }


async def rule_stats(session: SessionDep, rule_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    out: dict[uuid.UUID, dict[str, Any]] = {rid: {"events_7d": 0, "precision_30d": None} for rid in rule_ids}
    if not rule_ids:
        return out
    now = utcnow()
    for rid, n in (
        await session.execute(
            select(Event.rule_id, func.count()).where(Event.rule_id.in_(rule_ids), Event.triggered_at >= now - timedelta(days=7)).group_by(Event.rule_id)
        )
    ).all():
        out[rid]["events_7d"] = int(n)
    counts: dict[uuid.UUID, dict[str, int]] = {}
    for rid, status, n in (
        await session.execute(
            select(Event.rule_id, Event.status, func.count())
            .where(Event.rule_id.in_(rule_ids), Event.triggered_at >= now - timedelta(days=30), Event.status.in_(("resolved", "false_positive")))
            .group_by(Event.rule_id, Event.status)
        )
    ).all():
        counts.setdefault(rid, {})[status] = int(n)
    for rid, c in counts.items():
        total = c.get("resolved", 0) + c.get("false_positive", 0)
        out[rid]["precision_30d"] = round(c.get("resolved", 0) / total, 4) if total else None
    return out


def rule_out(rule: Rule, stats: dict[str, Any], locale: str) -> dict[str, Any]:
    spec = rule_to_spec(rule)
    base = spec.model_dump(mode="json") if spec else {f: getattr(rule, f) for f in RULE_SPEC_FIELDS}
    return {
        **base,
        "id": rule.id,
        "org_id": rule.org_id,
        "store_id": rule.store_id,
        "version": rule.version,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
        "created_by": rule.created_by,
        "description_text": describe_rule(spec, locale) if spec else rule.name,
        "stats": stats,
    }


def _can_read_rule(principal: Principal, rule: Rule) -> bool:
    perms = (Perm.EVENTS_VIEW, Perm.RULES_MANAGE)
    if rule.store_id is not None:
        return bool(principal.store_permissions.get(rule.store_id, set()) & {p.value for p in perms})
    if any(principal.can(p) for p in perms):
        return True
    store_ids = {str(s) for s in ((rule.scope or {}).get("store_ids") or [])}
    candidates = principal.stores_with(*perms)
    return any(not store_ids or str(s) in store_ids for s in candidates)


async def _rule(session: SessionDep, principal: Principal, rule_id: uuid.UUID) -> Rule:
    rule = await session.get(Rule, rule_id)
    if rule is None or rule.deleted_at is not None or rule.org_id != principal.org_id:
        raise NotFound("rule not found")
    if rule.store_id is not None:
        await load_store(session, principal, rule.store_id)
    if not _can_read_rule(principal, rule):
        raise Forbidden()
    return rule


def _require_manage(principal: Principal, store_id: uuid.UUID | None) -> None:
    if store_id is None:
        principal.require_org(Perm.RULES_MANAGE)
    else:
        principal.require_store(store_id, Perm.RULES_MANAGE)


async def _check_scope_refs(session: SessionDep, principal: Principal, spec: RuleSpec, store_id: uuid.UUID | None) -> None:
    scope = spec.scope
    if scope.store_ids:
        if store_id is not None and any(s != store_id for s in scope.store_ids):
            raise BadRequest("a store rule cannot target other stores in scope.store_ids")
        found = set((await session.execute(select(Store.id).where(Store.id.in_(scope.store_ids), Store.org_id == principal.org_id))).scalars())
        missing = [str(s) for s in scope.store_ids if s not in found]
        if missing:
            raise BadRequest(f"unknown stores in scope: {', '.join(missing)}")
    allowed_stores = [store_id] if store_id else (scope.store_ids or None)
    if scope.zone_ids:
        stmt = select(Zone.id, Zone.store_id).where(Zone.id.in_(scope.zone_ids))
        rows = {zid: sid for zid, sid in (await session.execute(stmt)).all()}
        bad = [str(z) for z in scope.zone_ids if z not in rows or (allowed_stores and rows[z] not in allowed_stores)]
        if bad:
            raise BadRequest(f"zones in scope do not belong to the rule's store: {', '.join(bad)}")
    if scope.camera_ids:
        rows = {cid: sid for cid, sid in (await session.execute(select(Camera.id, Camera.store_id).where(Camera.id.in_(scope.camera_ids)))).all()}
        bad = [str(c) for c in scope.camera_ids if c not in rows or (allowed_stores and rows[c] not in allowed_stores)]
        if bad:
            raise BadRequest(f"cameras in scope do not belong to the rule's store: {', '.join(bad)}")


async def _notify(ctx: CtxDep, session: SessionDep, rule: Rule) -> None:
    if rule.store_id is not None:
        ctx.config_notifier.schedule([rule.store_id])
    else:
        await ctx.config_notifier.schedule_org(session, rule.org_id)


@router.get("/rules", response_model=list[RuleOut])
async def list_rules(locale: LocaleDep, session: SessionDep, principal: PrincipalDep, store_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    readable = principal.stores_with(Perm.EVENTS_VIEW, Perm.RULES_MANAGE)
    if store_id is not None:
        await load_store(session, principal, store_id, Perm.EVENTS_VIEW, Perm.RULES_MANAGE)
        stmt = select(Rule).where(Rule.org_id == principal.org_id, Rule.deleted_at.is_(None), or_(Rule.store_id == store_id, Rule.store_id.is_(None)))
        rules = [r for r in (await session.execute(stmt.order_by(Rule.created_at))).scalars() if rule_applies_to_store(r, store_id)]
    else:
        if not readable and not (principal.can(Perm.EVENTS_VIEW) or principal.can(Perm.RULES_MANAGE)):
            return []
        stmt = select(Rule).where(Rule.org_id == principal.org_id, Rule.deleted_at.is_(None))
        rules = [r for r in (await session.execute(stmt.order_by(Rule.created_at))).scalars() if _can_read_rule(principal, r)]
    stats = await rule_stats(session, [r.id for r in rules])
    return [rule_out(r, stats[r.id], locale) for r in rules]


@router.post("/rules", response_model=RuleOut, status_code=201)
async def create_rule(body: RuleCreate, request: Request, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    if body.store_id is not None:
        await load_store(session, principal, body.store_id, Perm.RULES_MANAGE)
    _require_manage(principal, body.store_id)
    spec = RuleSpec.model_validate(body.model_dump(exclude={"store_id"}))
    await _check_scope_refs(session, principal, spec, body.store_id)
    rule = new_rule_from_spec(spec, org_id=principal.org_id, store_id=body.store_id, created_by=principal.user.email)  # type: ignore[arg-type]
    session.add(rule)
    audit.record(
        session,
        principal=principal,
        action="rule.create",
        resource_type="rule",
        resource_id=rule.id,
        store_id=rule.store_id,
        details={"name": rule.name, "spec": spec.model_dump(mode="json")},
        request=request,
    )
    await session.commit()
    await _notify(ctx, session, rule)
    return rule_out(rule, {"events_7d": 0, "precision_30d": None}, locale)


@router.get("/rules/{rule_id}", response_model=RuleOut)
async def read_rule(rule_id: uuid.UUID, locale: LocaleDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    rule = await _rule(session, principal, rule_id)
    return rule_out(rule, (await rule_stats(session, [rule.id]))[rule.id], locale)


@router.patch("/rules/{rule_id}", response_model=RuleOut)
async def update_rule(rule_id: uuid.UUID, body: RulePatch, request: Request, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    rule = await _rule(session, principal, rule_id)
    _require_manage(principal, rule.store_id)
    patch = body.model_dump(exclude_unset=True)
    current = {f: getattr(rule, f) for f in RULE_SPEC_FIELDS}
    merged = {**current, **patch}
    try:
        spec = RuleSpec.model_validate(merged)
    except ValidationError as exc:
        raise validation_failed_from(exc) from exc
    await _check_scope_refs(session, principal, spec, rule.store_id)
    new_cols = spec_to_columns(spec)
    changes = {k: {"from": current[k], "to": v} for k, v in new_cols.items() if current.get(k) != v}
    for k, v in new_cols.items():
        setattr(rule, k, v)
    if changes:
        rule.version += 1
        rule.updated_at = utcnow()
    audit.record(
        session,
        principal=principal,
        action="rule.update",
        resource_type="rule",
        resource_id=rule.id,
        store_id=rule.store_id,
        details={"version": rule.version, "changes": changes},
        request=request,
    )
    await session.commit()
    if changes:
        await _notify(ctx, session, rule)
    return rule_out(rule, (await rule_stats(session, [rule.id]))[rule.id], locale)


@router.delete("/rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: uuid.UUID, request: Request, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> Response:
    rule = await _rule(session, principal, rule_id)
    _require_manage(principal, rule.store_id)
    rule.deleted_at = utcnow()
    rule.enabled = False
    audit.record(session, principal=principal, action="rule.delete", resource_type="rule", resource_id=rule.id, store_id=rule.store_id, details={"name": rule.name}, request=request)
    await session.commit()
    await _notify(ctx, session, rule)
    return Response(status_code=204)


@router.post("/rules/validate", response_model=RuleValidateOut)
async def validate_rule(body: RuleValidateIn, locale: LocaleDep, principal: PrincipalDep) -> dict[str, Any]:
    principal.require_any_store(Perm.RULES_MANAGE)
    try:
        spec = RuleSpec.model_validate(body.rule)
    except ValidationError as exc:
        return {"valid": False, "errors": pydantic_error_messages(exc), "description": None}
    return {"valid": True, "errors": [], "description": describe_rule(spec, locale)}


@router.post("/rules/from-text", response_model=RuleFromTextOut)
async def rule_from_text(body: RuleFromTextIn, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    store = await load_store(session, principal, body.store_id, Perm.RULES_MANAGE)
    limiter.check(f"llm:{principal.id}", ctx.settings.llm_user_rate_per_minute)
    from app.llm.fallback_parser import ZoneRef
    from app.llm.nl_rules import rule_from_text as convert

    org = await session.get(Organization, store.org_id)
    cfg = org_settings(org.settings if org else {})
    zones = (await session.execute(select(Zone).where(Zone.store_id == store.id, Zone.active.is_(True)))).scalars().all()
    return await convert(
        ctx.llm,
        text=body.text,
        zones=[ZoneRef(id=z.id, name=z.name, type=z.type) for z in zones],
        staff_roles=store.staff_roles or cfg.staff_roles,
        locale=body.locale or locale,
        gemini_enabled=cfg.gemini_enabled,
    )
