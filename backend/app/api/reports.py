"""Reports, narrative summaries and chat (CV-FR-92..96; docs/api.md section 10)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.auth.permissions import Perm
from app.errors import IndividualReportsDisabled, NotFound
from app.models import Organization, Shift, Store, Summary, utcnow
from app.schemas.reports import ChatIn, ChatResponse, ComparisonOut, CustomerReport, SummaryGenerateIn, SummaryOut, TimelinesOut, WorkforceReport
from app.services import reports as rep
from app.services.org_settings import org_settings

from .deps import CtxDep, LocaleDep, PrincipalDep, SessionDep, csv_uuids, load_store, resolve_range
from .ratelimit import limiter

router = APIRouter(tags=["reports"])


@router.get("/reports/workforce", response_model=WorkforceReport, response_model_by_alias=True)
async def workforce(
    store_id: uuid.UUID,
    locale: LocaleDep,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    group_by: Literal["shift", "zone", "day"] = "shift",
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_WORKFORCE)
    start, end = resolve_range(from_, to)
    return await rep.workforce(ctx, session, store, start, end, group_by, locale)


@router.get("/reports/workforce/timelines", response_model=TimelinesOut)
async def timelines(
    store_id: uuid.UUID,
    date: date,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    shift_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_WORKFORCE_INDIVIDUAL)
    org = await session.get(Organization, store.org_id)
    if not org_settings(org.settings if org else {}).hr_individual_reports:
        raise IndividualReportsDisabled()
    if shift_id is not None:
        shift = await session.get(Shift, shift_id)
        if shift is None or shift.store_id != store.id:
            raise NotFound("shift not found in this store")
    return await rep.timelines(ctx, session, store, date, shift_id)


@router.get("/reports/customer", response_model=CustomerReport, response_model_by_alias=True)
async def customer(
    store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep, from_: datetime | None = Query(None, alias="from"), to: datetime | None = None
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    return await rep.customer_report(ctx, session, store, start, end)


@router.get("/reports/comparison", response_model=ComparisonOut)
async def comparison(
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    store_ids: str | None = None,
    region_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    sort: str = "entries",
) -> dict[str, Any]:
    principal.require_any_store(Perm.REPORTS_COMPARISON)
    start, end = resolve_range(from_, to)
    ids = principal.filter_stores(csv_uuids(store_ids, "store_ids"), Perm.REPORTS_COMPARISON)
    if not ids:
        return {"stores": []}
    stmt = select(Store).where(Store.id.in_(ids), Store.deleted_at.is_(None))
    if region_id is not None:
        stmt = stmt.where(Store.region_id == region_id)
    stores = list((await session.execute(stmt.order_by(Store.name))).scalars())
    return await rep.comparison(ctx, session, stores, start, end, sort)


def summary_out(s: Summary) -> dict[str, Any]:
    from app.llm.summaries import summary_view

    return summary_view(s)


@router.get("/reports/summaries", response_model=list[SummaryOut])
async def list_summaries(
    store_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    period: Literal["daily", "weekly"] | None = None,
    limit: int = Query(30, ge=1, le=200),
) -> list[dict[str, Any]]:
    await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER, Perm.REPORTS_WORKFORCE)
    stmt = select(Summary).where(Summary.store_id == store_id)
    if period:
        stmt = stmt.where(Summary.period == period)
    rows = (await session.execute(stmt.order_by(Summary.period_start.desc(), Summary.created_at.desc()).limit(limit))).scalars()
    return [summary_out(s) for s in rows]


@router.post("/reports/summaries/generate", response_model=SummaryOut)
async def generate_summary(body: SummaryGenerateIn, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    from app.llm.summaries import default_day, generate_summary as gen

    store = await load_store(session, principal, body.store_id, Perm.REPORTS_CUSTOMER)
    limiter.check(f"llm:{principal.id}", ctx.settings.llm_user_rate_per_minute)
    day = body.date or default_day(store, body.period)
    row = await gen(ctx, session, store, body.period, day, body.locale or locale)
    return summary_out(row)


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatIn, locale: LocaleDep, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    from app.llm.chat import chat as run_chat

    store = await load_store(session, principal, body.store_id, Perm.AI_CHAT)
    limiter.check(f"llm:{principal.id}", ctx.settings.llm_user_rate_per_minute)
    return await run_chat(
        ctx,
        session,
        store,
        [m.model_dump() for m in body.messages],
        locale=body.locale or locale,
        allow_workforce=principal.can(Perm.REPORTS_WORKFORCE, store.id),
        now=utcnow(),
    )
