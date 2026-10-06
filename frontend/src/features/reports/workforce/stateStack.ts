/**
 * Data shaping for the aggregate workforce report: per-row activity-state seconds stacked in
 * `EMPLOYEE_STATE_ORDER`, and display labels for rows grouped by day.
 */
import type { ActivityState, Locale, WorkforceGroupBy, WorkforceRow } from '@/api/types';
import { formatLocalDate, weekdayName } from '@/lib/format';
import { EMPLOYEE_STATE_ORDER } from '@/lib/palette';
import { isLocalDate, weekdayOfLocalDate } from '@/lib/time';

export type StateSeconds = Partial<Record<ActivityState, number>>;

/**
 * Keeps positive seconds per employee state; any state outside the employee set (not expected in
 * workforce data) is counted as `unknown` so the stack still adds up to the observed time.
 */
export function foldStateSeconds(input: StateSeconds | null | undefined): StateSeconds {
  const out: StateSeconds = {};
  if (!input) return out;
  for (const [state, seconds] of Object.entries(input) as [ActivityState, number | undefined][]) {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0) continue;
    const key: ActivityState = EMPLOYEE_STATE_ORDER.includes(state) ? state : 'unknown';
    out[key] = (out[key] ?? 0) + seconds;
  }
  return out;
}

/** States (in chart order) that have time in at least one row. */
export function presentStates(rows: readonly StateSeconds[]): ActivityState[] {
  return EMPLOYEE_STATE_ORDER.filter((s) => rows.some((r) => (r[s] ?? 0) > 0));
}

export type StateStackDatum = { key: string; label: string; total: number } & StateSeconds;

/** One datum per report row with a numeric value for every present state (0 when absent). */
export function buildStateStack(
  rows: readonly WorkforceRow[],
  labelOf: (row: WorkforceRow) => string,
): { states: ActivityState[]; data: StateStackDatum[] } {
  const folded = rows.map((r) => foldStateSeconds(r.state_seconds));
  const states = presentStates(folded);
  const data = rows.map((row, i) => {
    const values = folded[i] ?? {};
    const datum: StateStackDatum = { key: row.key, label: labelOf(row), total: 0 };
    for (const s of states) {
      const v = values[s] ?? 0;
      datum[s] = v;
      datum.total += v;
    }
    return datum;
  });
  return { states, data };
}

/** Row label: day rows (`YYYY-MM-DD` keys) get a localized "Mon, 5 Oct"; others use the server label. */
export function workforceRowLabel(row: Pick<WorkforceRow, 'key' | 'label'>, groupBy: WorkforceGroupBy, lang: Locale): string {
  if (groupBy === 'day' && isLocalDate(row.key)) {
    return `${weekdayName(weekdayOfLocalDate(row.key), lang, 'short')}, ${formatLocalDate(row.key, lang, 'month-day')}`;
  }
  return row.label || row.key;
}
