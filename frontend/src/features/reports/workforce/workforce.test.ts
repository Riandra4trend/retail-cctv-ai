import { describe, expect, it } from 'vitest';
import type { TimelineSegment, WorkforceRow } from '@/api/types';
import { buildStateStack, foldStateSeconds, presentStates, workforceRowLabel } from './stateStack';
import { dayWindow, hourTicks, positionSegments, statesInTotals, trackTotals } from './timeline';

function row(partial: Partial<WorkforceRow> & Pick<WorkforceRow, 'key' | 'label'>): WorkforceRow {
  return {
    coverage_pct: null,
    employee_seconds: 0,
    state_seconds: {},
    idle_pct: null,
    working_pct: null,
    phone_minutes: 0,
    outside_zone_minutes: 0,
    events: 0,
    ...partial,
  };
}

describe('stacked state data', () => {
  it('folds non-employee states into unknown and drops empty values', () => {
    expect(foldStateSeconds({ working: 100, queueing: 20, unknown: 5, idle: 0, walking: Number.NaN })).toEqual({ working: 100, unknown: 25 });
    expect(foldStateSeconds(null)).toEqual({});
  });

  it('keeps only states with time, in EMPLOYEE_STATE_ORDER', () => {
    expect(presentStates([{ idle: 3 }, { working: 1, using_phone: 2 }])).toEqual(['working', 'idle', 'using_phone']);
    expect(presentStates([])).toEqual([]);
  });

  it('builds one datum per row with zeros for absent states and a total', () => {
    const rows = [
      row({ key: 'a', label: 'Morning', state_seconds: { working: 3600, idle: 600 } }),
      row({ key: 'b', label: 'Evening', state_seconds: { using_phone: 120, drinking: 30 } }),
    ];
    const { states, data } = buildStateStack(rows, (r) => r.label.toUpperCase());
    expect(states).toEqual(['working', 'idle', 'using_phone', 'unknown']);
    expect(data).toEqual([
      { key: 'a', label: 'MORNING', total: 4200, working: 3600, idle: 600, using_phone: 0, unknown: 0 },
      { key: 'b', label: 'EVENING', total: 150, working: 0, idle: 0, using_phone: 120, unknown: 30 },
    ]);
  });

  it('labels day rows with a localized weekday and date', () => {
    expect(workforceRowLabel({ key: '2026-10-05', label: '2026-10-05' }, 'day', 'en')).toBe('Mon, 5 Oct');
    expect(workforceRowLabel({ key: 'shift-1', label: 'Morning' }, 'shift', 'en')).toBe('Morning');
    expect(workforceRowLabel({ key: 'unassigned', label: '' }, 'zone', 'en')).toBe('unassigned');
  });
});

describe('timeline positioning', () => {
  const tz = 'Asia/Jakarta'; // UTC+7, no DST
  const win = dayWindow('2026-10-05', tz);

  it('spans the store-local day', () => {
    expect(new Date(win.start).toISOString()).toBe('2026-10-04T17:00:00.000Z');
    expect(new Date(win.end).toISOString()).toBe('2026-10-05T17:00:00.000Z');
  });

  it('has a tick per local hour plus 24:00', () => {
    const ticks = hourTicks(win, tz);
    expect(ticks).toHaveLength(25);
    expect(ticks[0]).toMatchObject({ pct: 0, hour: 0, label: '00:00' });
    expect(ticks[12]).toMatchObject({ pct: 50, hour: 12, label: '12:00' });
    expect(ticks[24]).toMatchObject({ pct: 100, hour: 24, label: '24:00' });
  });

  it('handles DST days (23 local hours)', () => {
    const berlin = dayWindow('2026-03-29', 'Europe/Berlin');
    expect(berlin.end - berlin.start).toBe(23 * 3_600_000);
    const ticks = hourTicks(berlin, 'Europe/Berlin');
    expect(ticks.map((t) => t.hour).slice(0, 4)).toEqual([0, 1, 3, 4]);
    expect(ticks[ticks.length - 1]?.label).toBe('24:00');
  });

  const seg = (state: TimelineSegment['state'], from: string, to: string, inZone: boolean | null = true): TimelineSegment => ({
    state,
    started_at: from,
    ended_at: to,
    in_assigned_zone: inZone,
  });

  it('positions segments in percent of the day (store timezone)', () => {
    // 06:00–12:00 local = 23:00Z (previous day) – 05:00Z
    const [a] = positionSegments([seg('working', '2026-10-04T23:00:00Z', '2026-10-05T05:00:00Z')], win);
    expect(a?.leftPct).toBeCloseTo(25);
    expect(a?.widthPct).toBeCloseTo(25);
    expect(a?.outside).toBe(false);
  });

  it('clips to the day, drops empty/invalid segments, sorts and merges touching runs', () => {
    const out = positionSegments(
      [
        seg('idle', '2026-10-05T10:00:00Z', '2026-10-05T10:30:00Z', false),
        seg('working', '2026-10-04T16:00:00Z', '2026-10-04T18:00:00Z'), // starts before local midnight
        seg('working', '2026-10-04T18:00:00.500Z', '2026-10-04T19:00:00Z'), // touches the previous one
        seg('walking', 'not-a-date', '2026-10-05T01:00:00Z'),
        seg('walking', '2026-10-05T02:00:00Z', '2026-10-05T02:00:00Z'),
        seg('idle', '2026-10-05T16:30:00Z', '2026-10-05T18:00:00Z', null), // ends after local midnight
      ],
      win,
    );
    expect(out.map((s) => [s.state, new Date(s.start).toISOString(), new Date(s.end).toISOString(), s.outside])).toEqual([
      ['working', '2026-10-04T17:00:00.000Z', '2026-10-04T19:00:00.000Z', false],
      ['idle', '2026-10-05T10:00:00.000Z', '2026-10-05T10:30:00.000Z', true],
      ['idle', '2026-10-05T16:30:00.000Z', '2026-10-05T17:00:00.000Z', false],
    ]);
    expect(out[0]?.leftPct).toBe(0);
    expect((out[2]?.leftPct ?? 0) + (out[2]?.widthPct ?? 0)).toBeCloseTo(100);
  });

  it('totals observed, per-state and outside-zone seconds', () => {
    const positioned = positionSegments(
      [
        seg('working', '2026-10-05T01:00:00Z', '2026-10-05T02:00:00Z'),
        seg('using_phone', '2026-10-05T02:00:00Z', '2026-10-05T02:10:00Z', false),
        seg('working', '2026-10-05T03:00:00Z', '2026-10-05T03:30:00Z'),
      ],
      win,
    );
    const totals = trackTotals(positioned);
    expect(totals).toEqual({ observed: 6000, outsideAssigned: 600, byState: { working: 5400, using_phone: 600 } });
    expect(statesInTotals([totals, { observed: 10, outsideAssigned: 0, byState: { queueing: 10, idle: 0 } }])).toEqual([
      'working',
      'using_phone',
      'queueing',
    ]);
  });
});
