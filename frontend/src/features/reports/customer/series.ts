/**
 * Pure data shaping for the customer report charts: queue series folding (max 8 colours, the
 * rest folded into "Other"), the weekday x hour peak grid and peak-day ordering.
 */
import type { LocalDate } from '@/api/types';
import { CHART, SERIES } from '@/lib/palette';
import { mean } from './reportUtils';

// ------------------------------------------------------------------------------------ queues

export type QueueMetric = 'wait' | 'length';

export interface QueuePointIn {
  ts: string;
  avg_length: number;
  max_length: number;
  avg_wait_seconds: number | null;
}

export interface QueueZoneIn {
  zone_id: string;
  zone_name: string;
  points: readonly QueuePointIn[];
}

export type SeriesKey = `s${number}`;

export interface QueueSeries {
  key: SeriesKey;
  name: string;
  color: string;
  zoneIds: string[];
  /** `true` for the "Other" series that averages the folded zones. */
  folded: boolean;
}

export type QueueRow = { ts: string } & { [K in SeriesKey]?: number | null };

/** Maximum number of separately coloured series (palette slots; never cycled). */
export const MAX_SERIES = SERIES.length;

export function queueValue(point: QueuePointIn, metric: QueueMetric): number | null {
  const v = metric === 'wait' ? point.avg_wait_seconds : point.avg_length;
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

/**
 * One line per queue zone, at most `max` series. Zones are ranked by their mean queue length
 * (independent of the metric shown, so colours stay put when toggling wait/length); beyond `max`
 * the top `max - 1` keep their own colour and the rest are averaged into an "Other" series.
 * Rows are the union of all bucket timestamps, ascending; missing values are `null`.
 */
export function foldQueueSeries(
  zones: readonly QueueZoneIn[],
  metric: QueueMetric,
  otherLabel: (count: number) => string,
  maxSeries: number = MAX_SERIES,
): { series: QueueSeries[]; rows: QueueRow[] } {
  const max = Math.max(1, maxSeries);
  const ranked = zones
    .filter((z) => z.points.length > 0)
    .map((z, index) => ({ z, index, score: mean(z.points.map((p) => p.avg_length)) ?? -1 }))
    .sort((a, b) => b.score - a.score || a.index - b.index);
  const fold = ranked.length > max;
  const keep = fold ? ranked.slice(0, max - 1) : ranked;
  const rest = fold ? ranked.slice(max - 1) : [];

  const series: QueueSeries[] = keep.map((r, i) => ({
    key: `s${i}`,
    name: r.z.zone_name,
    color: SERIES[i] ?? CHART.muted,
    zoneIds: [r.z.zone_id],
    folded: false,
  }));
  const otherKey: SeriesKey = `s${keep.length}`;
  if (rest.length > 0) {
    series.push({
      key: otherKey,
      name: otherLabel(rest.length),
      color: CHART.muted,
      zoneIds: rest.map((r) => r.z.zone_id),
      folded: true,
    });
  }

  const byTs = new Map<string, QueueRow>();
  const row = (ts: string): QueueRow => {
    let r = byTs.get(ts);
    if (!r) {
      r = { ts };
      byTs.set(ts, r);
    }
    return r;
  };
  keep.forEach((r, i) => {
    const key: SeriesKey = `s${i}`;
    for (const p of r.z.points) row(p.ts)[key] = queueValue(p, metric);
  });
  const restValues = new Map<string, number[]>();
  for (const r of rest) {
    for (const p of r.z.points) {
      row(p.ts);
      const v = queueValue(p, metric);
      if (v === null) continue;
      const list = restValues.get(p.ts);
      if (list) list.push(v);
      else restValues.set(p.ts, [v]);
    }
  }

  const rows = [...byTs.values()].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  for (const r of rows) {
    if (rest.length > 0) r[otherKey] = mean(restValues.get(r.ts) ?? []);
    for (const s of series) if (r[s.key] === undefined) r[s.key] = null;
  }
  return { series, rows };
}

/** Largest value of the given series across rows (0 when empty). */
export function seriesMax(rows: readonly QueueRow[], keys: readonly SeriesKey[]): number {
  let max = 0;
  for (const r of rows) {
    for (const k of keys) {
      const v = r[k];
      if (typeof v === 'number' && v > max) max = v;
    }
  }
  return max;
}

// ------------------------------------------------------------------------------- peak hours

/** 7 x 24 matrix (`cells[weekday][hour]`, 0 = Monday) of average entries, plus its maximum. */
export function peakHourGrid(peakHours: readonly { weekday: number; hour: number; avg_entries: number }[]): {
  cells: number[][];
  max: number;
} {
  const cells = Array.from({ length: 7 }, () => Array.from({ length: 24 }, () => 0));
  let max = 0;
  for (const p of peakHours) {
    const { weekday, hour } = p;
    if (!Number.isInteger(weekday) || weekday < 0 || weekday > 6 || !Number.isInteger(hour) || hour < 0 || hour > 23) continue;
    const v = Number.isFinite(p.avg_entries) ? Math.max(0, p.avg_entries) : 0;
    const dayRow = cells[weekday];
    if (!dayRow) continue;
    dayRow[hour] = v;
    if (v > max) max = v;
  }
  return { cells, max };
}

/** Weekday averages for all 7 days (0 = Monday); days without data are `null`. */
export function weekdaySeries(weekdayAvg: readonly { weekday: number; avg_entries: number }[]): { weekday: number; avg: number | null }[] {
  return Array.from({ length: 7 }, (_, weekday) => {
    const hit = weekdayAvg.find((w) => w.weekday === weekday);
    return { weekday, avg: hit && Number.isFinite(hit.avg_entries) ? hit.avg_entries : null };
  });
}

// -------------------------------------------------------------------------------- peak days

export interface DayEntries {
  date: LocalDate;
  weekday: number;
  entries: number;
}

/** Days in calendar order (the report lists them busiest first). */
export function chronologicalDays<T extends DayEntries>(days: readonly T[]): T[] {
  return [...days].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

/** The `n` busiest days (ties: earlier date first); days without entries are skipped. */
export function topDays<T extends DayEntries>(days: readonly T[], n = 3): T[] {
  return [...days]
    .filter((d) => d.entries > 0)
    .sort((a, b) => b.entries - a.entries || (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
    .slice(0, Math.max(0, n));
}

/** Index of the largest value (first on ties), or -1 when all are non-positive. */
export function peakIndex(values: readonly (number | null)[]): number {
  let best = -1;
  let bestValue = 0;
  values.forEach((v, i) => {
    if (typeof v === 'number' && v > bestValue) {
      best = i;
      bestValue = v;
    }
  });
  return best;
}
