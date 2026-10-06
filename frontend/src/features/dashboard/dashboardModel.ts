/** Pure helpers for the store dashboard (CV-FR-91). */
import type { DashboardZone, Locale, StoreDashboard } from '@/api/types';
import { isLineZoneType, SEVERITIES, type Severity } from '@/contracts';
import { formatDateTime } from '@/lib/format';
import type { RealtimeStatus } from '@/realtime/RealtimeProvider';
import { EMPTY_SEARCH, toSearchString } from '@/features/events/eventFilters';

/** Polling fallback while the realtime socket is not open. */
export const POLL_FALLBACK_MS = 15_000;
/** Slow safety refetch while realtime is open (reset by every `/ws` dashboard message). */
export const SAFETY_REFETCH_MS = 60_000;
/** Data older than this is shown as stale. */
export const STALE_AFTER_MS = 2 * 60_000;
/** Edge offline for longer than this escalates the banner to critical. */
export const CRITICAL_STALE_AFTER_MS = 10 * 60_000;

export function dashboardRefetchInterval(status: RealtimeStatus): number {
  return status === 'open' ? SAFETY_REFETCH_MS : POLL_FALLBACK_MS;
}

/** Milliseconds since `as_of` (Infinity when unknown). */
export function dataAgeMs(asOf: string | null | undefined, now: number): number {
  const t = asOf ? Date.parse(asOf) : Number.NaN;
  return Number.isNaN(t) ? Number.POSITIVE_INFINITY : Math.max(0, now - t);
}

export interface TrafficRow {
  ts: string;
  /** Bucket start in the store timezone (`14:00`). */
  label: string;
  entries: number;
  exits: number;
}

const count = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? Math.max(0, v) : 0);

/** Hourly traffic rows in chronological order, labelled in the store's timezone. */
export function trafficRows(points: StoreDashboard['traffic_last_hours'] | null | undefined, lang: Locale, tz: string): TrafficRow[] {
  return (points ?? [])
    .filter((p) => !Number.isNaN(Date.parse(p.ts)))
    .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts))
    .map((p) => ({ ts: p.ts, label: formatDateTime(p.ts, lang, tz, 'time'), entries: count(p.entries), exits: count(p.exits) }));
}

export function trafficTotals(rows: readonly TrafficRow[]): { entries: number; exits: number } {
  return rows.reduce((acc, r) => ({ entries: acc.entries + r.entries, exits: acc.exits + r.exits }), { entries: 0, exits: 0 });
}

/** Open alerts per severity in severity order (missing severities count as 0). */
export function severityCounts(bySeverity: Record<string, number> | null | undefined): { severity: Severity; count: number }[] {
  return SEVERITIES.map((severity) => ({ severity, count: count(bySeverity?.[severity]) }));
}

/** Zones that hold people (entrance lines only count crossings). */
export function occupancyZones(zones: readonly DashboardZone[] | null | undefined): DashboardZone[] {
  return (zones ?? []).filter((z) => !isLineZoneType(z.type));
}

export function queueSummary(queues: StoreDashboard['queues'] | null | undefined): { people: number; longestWait: number | null } {
  let people = 0;
  let longestWait: number | null = null;
  for (const q of queues ?? []) {
    people += count(q.length);
    if (q.wait_seconds !== null && Number.isFinite(q.wait_seconds)) longestWait = Math.max(longestWait ?? 0, q.wait_seconds);
  }
  return { people, longestWait };
}

export type CoverageTone = 'success' | 'warning' | 'critical';

/** Staff coverage is better when higher: ≥ 90 % fine, ≥ 70 % warning, below that critical. */
export function coverageTone(pct: number | null | undefined): CoverageTone | null {
  if (pct === null || pct === undefined || !Number.isFinite(pct)) return null;
  if (pct >= 90) return 'success';
  if (pct >= 70) return 'warning';
  return 'critical';
}

/** Employee / customer shares (0..100) for the split bar. */
export function roleSplit(employees: number, customers: number): { employeePct: number; customerPct: number } {
  const e = count(employees);
  const c = count(customers);
  const total = e + c;
  if (total === 0) return { employeePct: 0, customerPct: 0 };
  const employeePct = Math.round((e / total) * 1000) / 10;
  return { employeePct, customerPct: Math.round((100 - employeePct) * 10) / 10 };
}

/** Event list link for open alerts (new + acknowledged) of the selected store. */
export const OPEN_ALERTS_LINK = `/events${toSearchString({
  ...EMPTY_SEARCH,
  statuses: ['new', 'acknowledged'],
  range: { preset: 'last_30d' },
})}`;
