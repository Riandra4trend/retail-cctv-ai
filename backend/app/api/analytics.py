"""Analytics endpoints (CV-FR-50..64, 73; docs/api.md section 9)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.auth.permissions import Perm
from app.errors import BadRequest, NotFound
from app.models import Camera, Floor, ManualCount, Store, Zone
from app.schemas.analytics import (
    DwellOut,
    HeatmapOut,
    ManualCountIn,
    ManualCountOut,
    OccupancyOut,
    PeakDaysOut,
    PilotKpis,
    QueuesOut,
    TablesOut,
    TrafficOut,
)
from app.services import analytics_service as an

from .deps import CtxDep, PrincipalDep, SessionDep, csv_uuids, load_store, resolve_range
from .org import plan_url

router = APIRouter(tags=["analytics"])

BucketQ = Literal["15m", "1h", "1d"]


async def _zone_of_store(session: SessionDep, zone_id: uuid.UUID, store_id: uuid.UUID) -> Zone:
    zone = await session.get(Zone, zone_id)
    if zone is None or zone.store_id != store_id:
        raise NotFound("zone not found in this store")
    return zone


@router.get("/analytics/traffic", response_model=TrafficOut)
async def traffic(
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    store_ids: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    bucket: BucketQ = "1h",
) -> dict[str, Any]:
    principal.require_any_store(Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    ids = principal.filter_stores(csv_uuids(store_ids, "store_ids"), Perm.REPORTS_CUSTOMER)
    stores = (
        list((await session.execute(select(Store).where(Store.id.in_(ids), Store.deleted_at.is_(None)).order_by(Store.name))).scalars())
        if ids
        else []
    )
    return await an.traffic(ctx, stores, start, end, bucket)


@router.get("/analytics/occupancy", response_model=OccupancyOut)
async def occupancy(
    store_id: uuid.UUID,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    zone_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    bucket: BucketQ = "1h",
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    zone = await _zone_of_store(session, zone_id, store.id) if zone_id else None
    return await an.occupancy(ctx, store, zone, start, end, bucket)


@router.get("/analytics/dwell", response_model=DwellOut)
async def dwell(
    store_id: uuid.UUID,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    zone_ids: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    role: Literal["customer", "employee", "all"] = "customer",
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    zones = await an.dwell(ctx, session, store, start, end, zone_ids=csv_uuids(zone_ids, "zone_ids"), role=None if role == "all" else role)
    return {"zones": zones}


@router.get("/analytics/heatmap", response_model=HeatmapOut)
async def heatmap(
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    floor_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    role: Literal["customer", "employee", "all"] = "customer",
) -> dict[str, Any]:
    if (floor_id is None) == (camera_id is None):
        raise BadRequest("pass exactly one of floor_id or camera_id")
    start, end = resolve_range(from_, to)
    floor = None
    if floor_id is not None:
        floor = await session.get(Floor, floor_id)
        if floor is None or floor.deleted_at is not None:
            raise NotFound("floor not found")
        store = await load_store(session, principal, floor.store_id, Perm.REPORTS_CUSTOMER)
    else:
        cam = await session.get(Camera, camera_id)
        if cam is None:
            raise NotFound("camera not found")
        store = await load_store(session, principal, cam.store_id, Perm.REPORTS_CUSTOMER)
    return await an.heatmap(
        ctx,
        store=store,
        floor=floor,
        camera_id=camera_id,
        start=start,
        end=end,
        role=None if role == "all" else role,
        plan_url=plan_url(ctx, floor, principal.id) if floor else None,
    )


@router.get("/analytics/queues", response_model=QueuesOut)
async def queues(
    store_id: uuid.UUID,
    ctx: CtxDep,
    session: SessionDep,
    principal: PrincipalDep,
    zone_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    bucket: BucketQ = "1h",
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    zone = await _zone_of_store(session, zone_id, store.id) if zone_id else None
    return {"zones": await an.queues(ctx, session, store, zone, start, end, bucket)}


@router.get("/analytics/peak-days", response_model=PeakDaysOut)
async def peak_days(
    store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep, from_: datetime | None = Query(None, alias="from"), to: datetime | None = None
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    return await an.peak_days(ctx, store, start, end)


@router.get("/analytics/tables", response_model=TablesOut)
async def tables(
    store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep, from_: datetime | None = Query(None, alias="from"), to: datetime | None = None
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    start, end = resolve_range(from_, to)
    return {"tables": await an.tables(ctx, session, store, start, end)}


@router.get("/analytics/kpis", response_model=PilotKpis)
async def kpis(
    store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep, from_: datetime | None = Query(None, alias="from"), to: datetime | None = None
) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER, Perm.HEALTH_VIEW)
    start, end = resolve_range(from_, to)
    return await an.kpis(ctx, session, store, start, end)


@router.get("/stores/{store_id}/manual-counts", response_model=list[ManualCountOut])
async def list_manual_counts(store_id: uuid.UUID, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    store = await load_store(session, principal, store_id, Perm.REPORTS_CUSTOMER)
    return await an.manual_counts(ctx, session, store)


@router.post("/stores/{store_id}/manual-counts", response_model=ManualCountOut)
async def upsert_manual_count(store_id: uuid.UUID, body: ManualCountIn, ctx: CtxDep, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    store = await load_store(session, principal, store_id, Perm.EVENTS_MANAGE)
    row = (await session.execute(select(ManualCount).where(ManualCount.store_id == store.id, ManualCount.date == body.date))).scalar_one_or_none()
    if row is None:
        row = ManualCount(id=uuid.uuid4(), store_id=store.id, date=body.date, entries=body.entries, note=body.note, created_by=principal.user.email)
        session.add(row)
    else:
        row.entries, row.note, row.created_by = body.entries, body.note, principal.user.email
    await session.commit()
    for item in await an.manual_counts(ctx, session, store):
        if item["id"] == row.id:
            return item
    raise NotFound()  # pragma: no cover
