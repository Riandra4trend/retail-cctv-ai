import { describe, expect, it } from 'vitest';
import type { ComparisonRow } from '@/api/types';
import {
  computeComparisonOutliers,
  countOutliers,
  defaultSortDirection,
  nextSort,
  sortComparisonRows,
  zScoreOutliers,
} from './comparisonUtils';

function row(partial: Partial<ComparisonRow> & Pick<ComparisonRow, 'store_id' | 'store_name' | 'rank'>): ComparisonRow {
  return {
    region_name: null,
    entries: 0,
    entries_change_pct: null,
    avg_occupancy_pct: null,
    median_dwell_seconds: null,
    avg_queue_wait_seconds: null,
    staff_coverage_pct: null,
    phone_minutes_per_shift: null,
    open_alerts: 0,
    alert_precision: null,
    ...partial,
  };
}

describe('zScoreOutliers', () => {
  it('flags values more than 1.5 standard deviations from the mean', () => {
    // mean 19, population std 27 → z(100) = 3, z(10) ≈ −0.33
    expect(zScoreOutliers([10, 10, 10, 10, 100, 10, 10, 10, 10, 10])).toEqual([
      null,
      null,
      null,
      null,
      'high',
      null,
      null,
      null,
      null,
      null,
    ]);
    expect(zScoreOutliers([50, 50, 50, 50, 0])).toEqual([null, null, null, null, 'low']);
  });

  it('ignores missing values for the statistics and never flags them', () => {
    expect(zScoreOutliers([10, null, 10, 10, undefined, 100, 10, 10, Number.NaN])).toEqual([
      null,
      null,
      null,
      null,
      null,
      'high',
      null,
      null,
      null,
    ]);
  });

  it('does not flag anything with fewer than 3 values', () => {
    expect(zScoreOutliers([])).toEqual([]);
    expect(zScoreOutliers([1, 1000])).toEqual([null, null]);
    expect(zScoreOutliers([1, null, 1000, null])).toEqual([null, null, null, null]);
  });

  it('does not flag anything when all values are equal (zero spread)', () => {
    expect(zScoreOutliers([5, 5, 5, 5])).toEqual([null, null, null, null]);
    expect(zScoreOutliers([0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1])).toEqual(Array(7).fill(null));
  });

  it('uses a strict threshold', () => {
    // [0, 0, 0, 2]: mean 0.5, std √0.75 → z(2) = √3 ≈ 1.732, z(0) ≈ −0.577
    expect(zScoreOutliers([0, 0, 0, 2])).toEqual([null, null, null, 'high']);
    expect(zScoreOutliers([0, 0, 0, 2], 1.8)).toEqual([null, null, null, null]);
    // mean 0, std 1 → every |z| is exactly 1
    expect(zScoreOutliers([-1, 1, -1, 1], 1)).toEqual([null, null, null, null]);
    expect(zScoreOutliers([-1, 1, -1, 1], 0.99)).toEqual(['low', 'high', 'low', 'high']);
  });
});

describe('computeComparisonOutliers', () => {
  it('computes flags per column and store', () => {
    const rows = [
      row({ store_id: 'a', store_name: 'A', rank: 1, entries: 1000, open_alerts: 1, alert_precision: 0.9 }),
      row({ store_id: 'b', store_name: 'B', rank: 2, entries: 100, open_alerts: 1, alert_precision: 0.9 }),
      row({ store_id: 'c', store_name: 'C', rank: 3, entries: 100, open_alerts: 1, alert_precision: 0.9 }),
      row({ store_id: 'd', store_name: 'D', rank: 4, entries: 100, open_alerts: 30, alert_precision: 0.2 }),
      row({ store_id: 'e', store_name: 'E', rank: 5, entries: 100, open_alerts: 1, alert_precision: null }),
    ];
    const out = computeComparisonOutliers(rows);
    expect(out.get('a')).toEqual({ entries: 'high' });
    expect(out.get('b')).toEqual({});
    expect(out.get('d')).toEqual({ open_alerts: 'high', alert_precision: 'low' });
    expect(out.get('e')).toEqual({});
    expect(countOutliers(out)).toBe(3);
  });
});

describe('sortComparisonRows', () => {
  const rows = [
    row({ store_id: 'a', store_name: 'Kemang', rank: 2, entries: 500, median_dwell_seconds: null, region_name: 'Jakarta' }),
    row({ store_id: 'b', store_name: 'Bintaro', rank: 1, entries: 900, median_dwell_seconds: 300, region_name: null }),
    row({ store_id: 'c', store_name: 'senopati', rank: 3, entries: 200, median_dwell_seconds: 120, region_name: 'Bandung' }),
    row({ store_id: 'd', store_name: 'Antasari', rank: 4, entries: 200, median_dwell_seconds: null, region_name: 'Jakarta' }),
  ];
  const ids = (list: ComparisonRow[]) => list.map((r) => r.store_id);

  it('sorts numbers in both directions', () => {
    expect(ids(sortComparisonRows(rows, { key: 'rank', dir: 'asc' }))).toEqual(['b', 'a', 'c', 'd']);
    expect(ids(sortComparisonRows(rows, { key: 'entries', dir: 'desc' }))).toEqual(['b', 'a', 'c', 'd']);
    // ties (200) fall back to the rank
    expect(ids(sortComparisonRows(rows, { key: 'entries', dir: 'asc' }))).toEqual(['c', 'd', 'a', 'b']);
  });

  it('keeps missing values last whatever the direction', () => {
    expect(ids(sortComparisonRows(rows, { key: 'median_dwell_seconds', dir: 'asc' }))).toEqual(['c', 'b', 'a', 'd']);
    expect(ids(sortComparisonRows(rows, { key: 'median_dwell_seconds', dir: 'desc' }))).toEqual(['b', 'c', 'a', 'd']);
    expect(ids(sortComparisonRows(rows, { key: 'region_name', dir: 'asc' })).at(-1)).toBe('b');
    expect(ids(sortComparisonRows(rows, { key: 'region_name', dir: 'desc' })).at(-1)).toBe('b');
  });

  it('sorts names case-insensitively', () => {
    expect(ids(sortComparisonRows(rows, { key: 'store_name', dir: 'asc' }))).toEqual(['d', 'b', 'a', 'c']);
    expect(ids(sortComparisonRows(rows, { key: 'store_name', dir: 'desc' }))).toEqual(['c', 'a', 'b', 'd']);
  });

  it('does not mutate the input', () => {
    const copy = [...rows];
    sortComparisonRows(rows, { key: 'entries', dir: 'asc' });
    expect(rows).toEqual(copy);
  });
});

describe('sort toggling', () => {
  it('starts metrics descending and names ascending, then flips', () => {
    expect(defaultSortDirection('entries')).toBe('desc');
    expect(defaultSortDirection('store_name')).toBe('asc');
    expect(defaultSortDirection('rank')).toBe('asc');
    expect(nextSort({ key: 'rank', dir: 'asc' }, 'entries')).toEqual({ key: 'entries', dir: 'desc' });
    expect(nextSort({ key: 'entries', dir: 'desc' }, 'entries')).toEqual({ key: 'entries', dir: 'asc' });
    expect(nextSort({ key: 'entries', dir: 'asc' }, 'entries')).toEqual({ key: 'entries', dir: 'desc' });
  });
});
