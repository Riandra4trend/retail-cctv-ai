/** System health helpers (docs/api.md §11 `GET /health/overview`, `GET /health/cameras`). */
import type { CameraHealthRow, HealthOverviewStore } from '@/api/types';

/** The edge outbox is considered stale when its oldest message waits longer than 1 h. */
export const OUTBOX_STALE_SECONDS = 3600;
/** PRD goal: p95 alert latency ≤ 10 s. */
export const ALERT_LATENCY_GOAL_MS = 10_000;

export function isOutboxStale(ageSeconds: number | null | undefined): boolean {
  return typeof ageSeconds === 'number' && Number.isFinite(ageSeconds) && ageSeconds > OUTBOX_STALE_SECONDS;
}

export function cameraNeedsAttention(row: Pick<CameraHealthRow, 'status' | 'flags' | 'error'>): boolean {
  return row.status === 'offline' || row.status === 'degraded' || row.flags.length > 0 || Boolean(row.error);
}

const STATUS_RANK: Record<string, number> = { offline: 0, degraded: 1, unknown: 2, online: 3, disabled: 4 };

/** Cameras that need attention first, then by status severity, store and name. */
export function sortCameraHealth(rows: readonly CameraHealthRow[]): CameraHealthRow[] {
  return [...rows].sort((a, b) => {
    const attention = Number(!cameraNeedsAttention(a)) - Number(!cameraNeedsAttention(b));
    if (attention !== 0) return attention;
    const status = (STATUS_RANK[a.status] ?? 2) - (STATUS_RANK[b.status] ?? 2);
    if (status !== 0) return status;
    return a.store_name.localeCompare(b.store_name) || a.camera_name.localeCompare(b.camera_name);
  });
}

export interface HealthTotals {
  stores: number;
  edgesOnline: number;
  staleOutboxes: number;
  cameras: { total: number; online: number; degraded: number; offline: number };
}

export function healthTotals(stores: readonly HealthOverviewStore[]): HealthTotals {
  const totals: HealthTotals = { stores: stores.length, edgesOnline: 0, staleOutboxes: 0, cameras: { total: 0, online: 0, degraded: 0, offline: 0 } };
  for (const s of stores) {
    if (s.edge?.status === 'online') totals.edgesOnline += 1;
    if (isOutboxStale(s.outbox_oldest_age_seconds)) totals.staleOutboxes += 1;
    totals.cameras.total += s.cameras.total;
    totals.cameras.online += s.cameras.online;
    totals.cameras.degraded += s.cameras.degraded;
    totals.cameras.offline += s.cameras.offline;
  }
  return totals;
}

export function latencyWithinGoal(ms: number | null | undefined): boolean | null {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return null;
  return ms <= ALERT_LATENCY_GOAL_MS;
}
