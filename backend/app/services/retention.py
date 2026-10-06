"""Retention (CV-FR-102): nightly purge per organization.

Defaults follow the privacy policy: raw video 14 days (enforced on the edge / MediaMTX), event
clips 90 days (the event row stays, media is marked expired), structured events and analytics
13 months, audit log 2 years, dataset 1 year. Housekeeping also removes de-duplication rows
older than 7 days, expired LLM cache entries, dead letters older than 30 days and generated
export files older than a day.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuditLog,
    DatasetItem,
    Event,
    ExportFile,
    IngestedMessage,
    IngestFailure,
    LLMCache,
    Organization,
    RetentionSettings,
    Store,
    utcnow,
)

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)

DEFAULTS = {
    "raw_video_days": 14,
    "event_clips_days": 90,
    "structured_events_days": 395,
    "analytics_days": 395,
    "audit_log_days": 730,
    "dataset_days": 365,
}
BOUNDS = {
    "raw_video_days": (1, 30),
    "event_clips_days": (7, 365),
    "structured_events_days": (30, 1095),
    "analytics_days": (30, 1095),
    "audit_log_days": (90, 3650),
    "dataset_days": (30, 1095),
}
DEDUPE_DAYS = 7
DEAD_LETTER_DAYS = 30
_BATCH = 500


def validate_bounds(values: dict[str, int]) -> list[str]:
    errors = []
    for key, (lo, hi) in BOUNDS.items():
        v = values.get(key)
        if v is None or not (lo <= int(v) <= hi):
            errors.append(f"{key} must be between {lo} and {hi}")
    return errors


async def get_or_create(session: AsyncSession, org_id: Any) -> RetentionSettings:
    row = await session.get(RetentionSettings, org_id)
    if row is None:
        row = RetentionSettings(org_id=org_id, **DEFAULTS)
        session.add(row)
        await session.flush()
    return row


def settings_view(row: RetentionSettings) -> dict[str, int]:
    return {k: int(getattr(row, k)) for k in DEFAULTS}


async def _delete_objects(ctx: AppContext, keys: list[str]) -> int:
    keys = [k for k in keys if k]
    if not keys:
        return 0
    try:
        return await ctx.storage.delete_many(keys)
    except Exception:
        log.warning("could not delete %d media objects (will retry next run)", len(keys), exc_info=True)
        raise


async def purge_org(ctx: AppContext, session: AsyncSession, org: Organization, now: datetime) -> dict[str, int]:
    cfg = await get_or_create(session, org.id)
    store_ids = list((await session.execute(select(Store.id).where(Store.org_id == org.id))).scalars())
    result: dict[str, int] = {"events": 0, "clips": 0, "audit_logs": 0, "dataset_items": 0, "analytics_rows": 0}

    # 1. Structured events (and their media) past structured_events_days.
    cutoff = now - timedelta(days=cfg.structured_events_days)
    while True:
        rows = (
            await session.execute(
                select(Event.id, Event.clip_key, Event.snapshot_key)
                .where(Event.org_id == org.id, Event.triggered_at < cutoff)
                .limit(_BATCH)
            )
        ).all()
        if not rows:
            break
        try:
            await _delete_objects(ctx, [k for _, c, s in rows for k in (c, s) if k])
        except Exception:
            break
        await session.execute(delete(Event).where(Event.id.in_([r[0] for r in rows])))
        await session.commit()
        result["events"] += len(rows)

    # 2. Event clips/snapshots past event_clips_days: keep the event, mark media expired.
    clip_cutoff = now - timedelta(days=cfg.event_clips_days)
    while True:
        rows = (
            await session.execute(
                select(Event.id, Event.clip_key, Event.snapshot_key)
                .where(
                    Event.org_id == org.id,
                    Event.triggered_at < clip_cutoff,
                    or_(Event.clip_key.is_not(None), Event.snapshot_key.is_not(None)),
                )
                .limit(_BATCH)
            )
        ).all()
        if not rows:
            break
        try:
            await _delete_objects(ctx, [k for _, c, s in rows for k in (c, s) if k])
        except Exception:
            break
        await session.execute(
            update(Event)
            .where(Event.id.in_([r[0] for r in rows]))
            .values(clip_key=None, snapshot_key=None, clip_status="none", snapshot_status="none", media_expired_at=now)
        )
        await session.commit()
        result["clips"] += len(rows)

    # 3. Analytics.
    if store_ids:
        counts = await ctx.analytics.purge_before(store_ids=store_ids, before=now - timedelta(days=cfg.analytics_days))
        result["analytics_rows"] = int(sum(counts.values()))

    # 4. Audit log.
    res = await session.execute(delete(AuditLog).where(AuditLog.org_id == org.id, AuditLog.at < now - timedelta(days=cfg.audit_log_days)))
    result["audit_logs"] = int(res.rowcount or 0)
    await session.commit()

    # 5. Dataset items (and their copied media).
    ds_cutoff = now - timedelta(days=cfg.dataset_days)
    while True:
        rows = (
            await session.execute(
                select(DatasetItem.id, DatasetItem.clip_key, DatasetItem.snapshot_key)
                .where(DatasetItem.org_id == org.id, DatasetItem.created_at < ds_cutoff)
                .limit(_BATCH)
            )
        ).all()
        if not rows:
            break
        own = [k for _, c, s in rows for k in (c, s) if k and k.startswith("dataset/")]
        try:
            await _delete_objects(ctx, own)
        except Exception:
            break
        await session.execute(delete(DatasetItem).where(DatasetItem.id.in_([r[0] for r in rows])))
        await session.commit()
        result["dataset_items"] += len(rows)

    cfg.last_run_at = now
    cfg.last_run_result = result
    await session.commit()
    return result


async def housekeeping(ctx: AppContext, session: AsyncSession, now: datetime) -> dict[str, int]:
    out: dict[str, int] = {}
    res = await session.execute(delete(IngestedMessage).where(IngestedMessage.received_at < now - timedelta(days=DEDUPE_DAYS)))
    out["ingested_messages"] = int(res.rowcount or 0)
    res = await session.execute(delete(LLMCache).where(LLMCache.expires_at < now))
    out["llm_cache"] = int(res.rowcount or 0)
    res = await session.execute(delete(IngestFailure).where(IngestFailure.received_at < now - timedelta(days=DEAD_LETTER_DAYS)))
    out["ingest_failures"] = int(res.rowcount or 0)
    await session.commit()
    out["exports"] = await purge_exports(ctx, session, now)
    return out


async def purge_exports(ctx: AppContext, session: AsyncSession, now: datetime) -> int:
    rows = (await session.execute(select(ExportFile).where(and_(ExportFile.expires_at < now)))).scalars().all()
    if not rows:
        return 0
    try:
        await ctx.storage.delete_many([r.key for r in rows])
    except Exception:
        log.warning("export cleanup failed; will retry", exc_info=True)
        return 0
    await session.execute(delete(ExportFile).where(ExportFile.id.in_([r.id for r in rows])))
    await session.commit()
    return len(rows)


async def run_retention(ctx: AppContext, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    summary: dict[str, Any] = {}
    async with ctx.db.session() as session:
        orgs = (await session.execute(select(Organization))).scalars().all()
        for org in orgs:
            try:
                summary[str(org.id)] = await purge_org(ctx, session, org, now)
            except Exception:
                log.exception("retention for org %s failed", org.id)
                await session.rollback()
        summary["housekeeping"] = await housekeeping(ctx, session, now)
    log.info("retention run finished: %s", summary)
    return summary
