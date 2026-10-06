/**
 * Pure helpers for the multi-store comparison (CV-FR-94): client-side z-score outlier detection
 * per numeric column and table sorting with missing values always last.
 */
import type { ComparisonRow } from '@/api/types';

/** Numeric columns that are checked for outliers (everything except rank and names). */
export const COMPARISON_METRIC_KEYS = [
  'entries',
  'entries_change_pct',
  'avg_occupancy_pct',
  'median_dwell_seconds',
  'avg_queue_wait_seconds',
  'staff_coverage_pct',
  'phone_minutes_per_shift',
  'open_alerts',
  'alert_precision',
] as const;

export type ComparisonMetricKey = (typeof COMPARISON_METRIC_KEYS)[number];
export type ComparisonSortKey = 'rank' | 'store_name' | 'region_name' | ComparisonMetricKey;
export type SortDirection = 'asc' | 'desc';

export interface ComparisonSort {
  key: ComparisonSortKey;
  dir: SortDirection;
}

export type OutlierFlag = 'high' | 'low';
export type RowOutliers = Partial<Record<ComparisonMetricKey, OutlierFlag>>;

/** A value is flagged when it is more than this many standard deviations from the mean. */
export const OUTLIER_Z_THRESHOLD = 1.5;
/** Below this many non-missing values there is no meaningful spread, so nothing is flagged. */
export const MIN_VALUES_FOR_OUTLIERS = 3;

function isPresent(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * Flags values whose z-score exceeds the threshold (strictly). Missing values are ignored for the
 * statistics and never flagged. Uses the population standard deviation of the values shown.
 * Returns one entry per input value (`null` = not an outlier).
 */
export function zScoreOutliers(values: readonly (number | null | undefined)[], threshold = OUTLIER_Z_THRESHOLD): (OutlierFlag | null)[] {
  const present = values.filter(isPresent);
  if (present.length < MIN_VALUES_FOR_OUTLIERS) return values.map(() => null);
  const mean = present.reduce((sum, v) => sum + v, 0) / present.length;
  const variance = present.reduce((sum, v) => sum + (v - mean) ** 2, 0) / present.length;
  const std = Math.sqrt(variance);
  // Zero spread (or floating-point noise around it): nothing stands out.
  if (!(std > 1e-9 * Math.max(1, Math.abs(mean)))) return values.map(() => null);
  return values.map((v) => {
    if (!isPresent(v)) return null;
    const z = (v - mean) / std;
    if (z > threshold) return 'high';
    if (z < -threshold) return 'low';
    return null;
  });
}

/** Outlier flags per store (keyed by `store_id`) for every metric column. */
export function computeComparisonOutliers(
  rows: readonly ComparisonRow[],
  keys: readonly ComparisonMetricKey[] = COMPARISON_METRIC_KEYS,
  threshold = OUTLIER_Z_THRESHOLD,
): Map<string, RowOutliers> {
  const out = new Map<string, RowOutliers>(rows.map((r) => [r.store_id, {}]));
  for (const key of keys) {
    const flags = zScoreOutliers(
      rows.map((r) => r[key]),
      threshold,
    );
    flags.forEach((flag, i) => {
      const row = rows[i];
      if (flag && row) {
        const entry = out.get(row.store_id);
        if (entry) entry[key] = flag;
      }
    });
  }
  return out;
}

/** Number of flagged cells. */
export function countOutliers(outliers: ReadonlyMap<string, RowOutliers>): number {
  let n = 0;
  for (const flags of outliers.values()) n += Object.keys(flags).length;
  return n;
}

function isMissing(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === 'number') return !Number.isFinite(value);
  if (typeof value === 'string') return value.trim() === '';
  return false;
}

/**
 * Sorts rows by a column. Missing values (null / NaN / empty names) always go last, whatever the
 * direction; ties fall back to the server rank, then the store name (stable).
 */
export function sortComparisonRows(
  rows: readonly ComparisonRow[],
  sort: ComparisonSort,
  locale: string = 'id',
): ComparisonRow[] {
  const collator = new Intl.Collator(locale, { sensitivity: 'base', numeric: true });
  const factor = sort.dir === 'asc' ? 1 : -1;
  const tieBreak = (a: ComparisonRow, b: ComparisonRow) => a.rank - b.rank || collator.compare(a.store_name, b.store_name);
  return [...rows].sort((a, b) => {
    const va = a[sort.key];
    const vb = b[sort.key];
    const aMissing = isMissing(va);
    const bMissing = isMissing(vb);
    if (aMissing || bMissing) {
      if (aMissing && bMissing) return tieBreak(a, b);
      return aMissing ? 1 : -1;
    }
    const cmp = typeof va === 'string' && typeof vb === 'string' ? collator.compare(va, vb) : Number(va) - Number(vb);
    return cmp !== 0 ? cmp * factor : tieBreak(a, b);
  });
}

/** Rank and names read naturally A→Z / 1→n; metrics start with the largest value. */
export function defaultSortDirection(key: ComparisonSortKey): SortDirection {
  return key === 'rank' || key === 'store_name' || key === 'region_name' ? 'asc' : 'desc';
}

/** Clicking the active column flips the direction; another column starts at its default. */
export function nextSort(current: ComparisonSort, key: ComparisonSortKey): ComparisonSort {
  if (current.key === key) return { key, dir: current.dir === 'asc' ? 'desc' : 'asc' };
  return { key, dir: defaultSortDirection(key) };
}
