import { describe, expect, it } from 'vitest';
import { CHART, SERIES } from '@/lib/palette';
import { durationTicks, mean, timeTickStyle } from './reportUtils';
import {
  chronologicalDays,
  foldQueueSeries,
  peakHourGrid,
  peakIndex,
  queueValue,
  seriesMax,
  topDays,
  weekdaySeries,
  type QueueZoneIn,
} from './series';

const zone = (id: string, lengths: (number | null)[], waits: (number | null)[] = []): QueueZoneIn => ({
  zone_id: id,
  zone_name: `Zone ${id}`,
  points: lengths.map((l, i) => ({
    ts: `2026-10-05T0${i}:00:00Z`,
    avg_length: l ?? 0,
    max_length: (l ?? 0) + 1,
    avg_wait_seconds: waits[i] ?? null,
  })),
});

const other = (n: number) => `Other (${n})`;

describe('queue series folding', () => {
  it('keeps every zone when there are at most 8, busiest first with fixed palette slots', () => {
    const { series, rows } = foldQueueSeries([zone('a', [1, 1]), zone('b', [4, 6], [120, 240])], 'wait', other);
    expect(series.map((s) => [s.key, s.name, s.color, s.folded])).toEqual([
      ['s0', 'Zone b', SERIES[0], false],
      ['s1', 'Zone a', SERIES[1], false],
    ]);
    expect(rows).toEqual([
      { ts: '2026-10-05T00:00:00Z', s0: 120, s1: null },
      { ts: '2026-10-05T01:00:00Z', s0: 240, s1: null },
    ]);
  });

  it('folds zones beyond the limit into an averaged "Other" series', () => {
    const zones = Array.from({ length: 10 }, (_, i) => zone(String(i), [i, i + 2]));
    const { series, rows } = foldQueueSeries(zones, 'length', other);
    expect(series).toHaveLength(8);
    expect(series.slice(0, 7).map((s) => s.zoneIds[0])).toEqual(['9', '8', '7', '6', '5', '4', '3']);
    expect(series[7]).toMatchObject({ key: 's7', name: 'Other (3)', color: CHART.muted, folded: true, zoneIds: ['2', '1', '0'] });
    // Other = mean of zones 2, 1, 0 per bucket: (2+1+0)/3 = 1, (4+3+2)/3 = 3
    expect(rows.map((r) => r.s7)).toEqual([1, 3]);
    expect(rows.map((r) => r.s0)).toEqual([9, 11]);
  });

  it('respects a custom limit, skips zones without points and fills gaps with null', () => {
    const a = zone('a', [5]);
    const b: QueueZoneIn = { zone_id: 'b', zone_name: 'B', points: [{ ts: '2026-10-05T03:00:00Z', avg_length: 2, max_length: 3, avg_wait_seconds: 60 }] };
    const empty: QueueZoneIn = { zone_id: 'c', zone_name: 'C', points: [] };
    const { series, rows } = foldQueueSeries([a, b, empty], 'length', other, 1);
    expect(series.map((s) => s.name)).toEqual(['Other (2)']);
    expect(rows).toEqual([
      { ts: '2026-10-05T00:00:00Z', s0: 5 },
      { ts: '2026-10-05T03:00:00Z', s0: 2 },
    ]);
    expect(foldQueueSeries([empty], 'wait', other)).toEqual({ series: [], rows: [] });
  });

  it('reads the selected metric and computes the series maximum', () => {
    const p = { ts: 't', avg_length: 3, max_length: 4, avg_wait_seconds: null };
    expect(queueValue(p, 'length')).toBe(3);
    expect(queueValue(p, 'wait')).toBeNull();
    expect(seriesMax([{ ts: 'a', s0: 2, s1: null }, { ts: 'b', s0: 7 }], ['s0', 's1'])).toBe(7);
    expect(seriesMax([], ['s0'])).toBe(0);
  });
});

describe('peak days and hours', () => {
  it('builds a 7 x 24 grid and ignores out-of-range entries', () => {
    const { cells, max } = peakHourGrid([
      { weekday: 0, hour: 9, avg_entries: 12 },
      { weekday: 6, hour: 23, avg_entries: 30.5 },
      { weekday: 7, hour: 1, avg_entries: 99 },
      { weekday: 2, hour: 24, avg_entries: 99 },
    ]);
    expect(cells).toHaveLength(7);
    expect(cells.every((r) => r.length === 24)).toBe(true);
    expect(cells[0]?.[9]).toBe(12);
    expect(cells[6]?.[23]).toBe(30.5);
    expect(max).toBe(30.5);
  });

  it('fills all weekdays', () => {
    expect(weekdaySeries([{ weekday: 2, avg_entries: 40 }]).map((d) => d.avg)).toEqual([null, null, 40, null, null, null, null]);
  });

  it('orders days by date and picks the busiest', () => {
    const days = [
      { date: '2026-10-03', weekday: 5, entries: 300 },
      { date: '2026-10-01', weekday: 3, entries: 120 },
      { date: '2026-10-02', weekday: 4, entries: 300 },
      { date: '2026-10-04', weekday: 6, entries: 0 },
    ];
    expect(chronologicalDays(days).map((d) => d.date)).toEqual(['2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04']);
    expect(topDays(days, 2).map((d) => d.date)).toEqual(['2026-10-02', '2026-10-03']);
    expect(topDays([{ date: '2026-10-04', weekday: 6, entries: 0 }])).toEqual([]);
  });

  it('finds the peak index', () => {
    expect(peakIndex([1, 5, null, 5, 2])).toBe(1);
    expect(peakIndex([0, null])).toBe(-1);
  });
});

describe('report utilities', () => {
  it('chooses readable duration ticks', () => {
    expect(durationTicks(10_000)).toEqual([0, 3600, 7200, 10_800]);
    expect(durationTicks(100)).toEqual([0, 30, 60, 90, 120]);
    expect(durationTicks(0)).toEqual([0]);
    expect(durationTicks(Number.NaN)).toEqual([0]);
  });

  it('picks time label styles per bucket and span', () => {
    expect(timeTickStyle('15m', { from: '2026-10-05T00:00:00Z', to: '2026-10-06T00:00:00Z' })).toBe('time');
    expect(timeTickStyle('1h', { from: '2026-10-01T00:00:00Z', to: '2026-10-06T00:00:00Z' })).toBe('weekday-time');
    expect(timeTickStyle('1d', { from: '2026-09-01T00:00:00Z', to: '2026-10-06T00:00:00Z' })).toBe('month-day');
  });

  it('averages finite values', () => {
    expect(mean([1, 2, Number.NaN, 3])).toBe(2);
    expect(mean([])).toBeNull();
  });
});
