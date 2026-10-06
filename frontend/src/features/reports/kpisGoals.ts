/**
 * Pilot KPI goals from the PRD goals table and their evaluation (met / not met / no data).
 * Field scales follow docs/api.md §9: `alert_precision` is a 0–1 ratio, `*_pct` fields are
 * percentages (0–100, signed), latency is in milliseconds.
 */
import type { PilotKpis } from '@/api/types';

export type KpiKey = 'alert_precision' | 'alert_latency_p95_ms' | 'entry_count_error_pct' | 'queue_wait_change_pct';
export type GoalStatus = 'met' | 'not_met' | 'no_data';

export const KPI_KEYS: readonly KpiKey[] = ['alert_precision', 'alert_latency_p95_ms', 'entry_count_error_pct', 'queue_wait_change_pct'];

export const KPI_GOALS = {
  /** At least 85 % of reviewed high/critical alerts confirmed valid (ratio). */
  alert_precision: 0.85,
  /** p95 from event start to notification at most 10 s. */
  alert_latency_p95_ms: 10_000,
  /** Automatic daily entries within ±5 % of manual counts. */
  entry_count_error_pct: 5,
  /** Queue wait reduced by at least 15 % (last week vs first week of the range). */
  queue_wait_change_pct: -15,
} as const satisfies Record<KpiKey, number>;

/** Tolerance so values rounded by the server (e.g. 0.85) are not rejected by float noise. */
const EPS = 1e-9;

export function evaluateGoal(key: KpiKey, value: number | null | undefined): GoalStatus {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'no_data';
  let met: boolean;
  switch (key) {
    case 'alert_precision':
      met = value >= KPI_GOALS.alert_precision - EPS;
      break;
    case 'alert_latency_p95_ms':
      met = value <= KPI_GOALS.alert_latency_p95_ms + EPS;
      break;
    case 'entry_count_error_pct':
      met = Math.abs(value) <= KPI_GOALS.entry_count_error_pct + EPS;
      break;
    case 'queue_wait_change_pct':
      met = value <= KPI_GOALS.queue_wait_change_pct + EPS;
      break;
  }
  return met ? 'met' : 'not_met';
}

export function evaluateKpis(kpis: PilotKpis): Record<KpiKey, GoalStatus> {
  return {
    alert_precision: evaluateGoal('alert_precision', kpis.alert_precision),
    alert_latency_p95_ms: evaluateGoal('alert_latency_p95_ms', kpis.alert_latency_p95_ms),
    entry_count_error_pct: evaluateGoal('entry_count_error_pct', kpis.entry_count_error_pct),
    queue_wait_change_pct: evaluateGoal('queue_wait_change_pct', kpis.queue_wait_change_pct),
  };
}

/** How many goals are met out of those with data. */
export function goalTally(statuses: Record<KpiKey, GoalStatus>): { met: number; withData: number; total: number } {
  const values = KPI_KEYS.map((k) => statuses[k]);
  return {
    met: values.filter((s) => s === 'met').length,
    withData: values.filter((s) => s !== 'no_data').length,
    total: values.length,
  };
}

/** Share of events that were reviewed (resolved or false positive), 0–1; null without events. */
export function reviewRate(total: number, reviewed: number): number | null {
  if (!Number.isFinite(total) || !Number.isFinite(reviewed) || total <= 0) return null;
  return Math.min(1, Math.max(0, reviewed / total));
}
