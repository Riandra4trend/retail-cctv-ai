/**
 * Helpers shared by the customer and workforce report pages: a date-range state bound to the
 * store timezone, "nice" duration axis ticks, time-axis label styles and tooltip row access.
 */
import { useCallback, useState } from 'react';
import type { Bucket } from '@/api/types';
import type { RechartsTooltipProps } from '@/components/charts';
import { presetRange, type DateRange, type RangePreset } from '@/lib/dateRange';

/**
 * Date range kept in state (never recomputed per render). When the store timezone changes, a
 * preset range is recomputed in the new timezone; a custom range is kept as is.
 */
export function useReportRange(
  timeZone: string,
  initial: Exclude<RangePreset, 'custom'> = 'last_7d',
): [DateRange, (range: DateRange) => void] {
  const [state, setState] = useState(() => ({ tz: timeZone, range: presetRange(initial, timeZone) }));
  const setRange = useCallback((range: DateRange) => setState({ tz: timeZone, range }), [timeZone]);
  if (state.tz !== timeZone) {
    const range = state.range.preset === 'custom' ? state.range : presetRange(state.range.preset, timeZone);
    setState({ tz: timeZone, range });
    return [range, setRange];
  }
  return [state.range, setRange];
}

/** Candidate tick steps in seconds (1 s … 10 days). */
const DURATION_STEPS = [
  1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400, 172_800, 432_000, 864_000,
];

/**
 * Axis ticks for durations in seconds: steps that read well as "5 min", "1 h", "6 h"… from 0 up to
 * the first step at or above `maxSeconds` (about `target` intervals).
 */
export function durationTicks(maxSeconds: number, target = 4): number[] {
  if (!Number.isFinite(maxSeconds) || maxSeconds <= 0) return [0];
  const raw = maxSeconds / Math.max(1, target);
  const step = DURATION_STEPS.find((s) => s >= raw) ?? Math.ceil(raw / 864_000) * 864_000;
  const top = Math.ceil(maxSeconds / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top; v += step) ticks.push(v);
  return ticks;
}

export type TimeTickStyle = 'time' | 'weekday-time' | 'month-day';

/** Label style for time-series axes: clock time within a day, weekday + time for a few days, dates for daily buckets. */
export function timeTickStyle(bucket: Bucket, range: { from: string; to: string }): TimeTickStyle {
  if (bucket === '1d') return 'month-day';
  const hours = (Date.parse(range.to) - Date.parse(range.from)) / 3_600_000;
  return Number.isFinite(hours) && hours <= 24 ? 'time' : 'weekday-time';
}

/** The data row behind the first tooltip entry (Recharts passes it as `payload[0].payload`). */
export function tooltipDatum<T extends object>(payload: RechartsTooltipProps['payload']): T | null {
  const first: unknown = payload?.[0]?.payload;
  return first !== null && typeof first === 'object' ? (first as T) : null;
}

/** Arithmetic mean of finite values, or `null` when there are none. */
export function mean(values: readonly number[]): number | null {
  const finite = values.filter((v) => Number.isFinite(v));
  if (finite.length === 0) return null;
  return finite.reduce((a, b) => a + b, 0) / finite.length;
}
