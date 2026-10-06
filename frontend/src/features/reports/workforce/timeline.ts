/**
 * Positioning for individual activity timelines (CV-FR-33): segments are placed on the selected
 * store-local day (`[00:00, 24:00)` in the store timezone, so DST days stay exact), clipped to it
 * and merged when consecutive segments share a state and zone status.
 */
import type { ActivityState, TimelineSegment } from '@/api/types';
import { ACTIVITY_STATES } from '@/contracts';
import { formatHour } from '@/lib/format';
import { EMPLOYEE_STATE_ORDER } from '@/lib/palette';
import { addDaysToLocalDate, getZonedParts, localDateTimeToUtc } from '@/lib/time';

const HOUR_MS = 3_600_000;
/** Consecutive segments with the same state closer than this are drawn as one. */
const MERGE_GAP_MS = 1_000;

export interface DayWindow {
  /** UTC ms of local midnight */
  start: number;
  /** UTC ms of the next local midnight */
  end: number;
}

export function dayWindow(localDate: string, timeZone: string): DayWindow {
  return {
    start: localDateTimeToUtc(localDate, timeZone).getTime(),
    end: localDateTimeToUtc(addDaysToLocalDate(localDate, 1), timeZone).getTime(),
  };
}

export interface HourTick {
  ms: number;
  /** 0..100 across the window */
  pct: number;
  /** local hour (24 for the closing tick) */
  hour: number;
  label: string;
}

/** A tick at every local hour from midnight to the closing "24:00". */
export function hourTicks(win: DayWindow, timeZone: string): HourTick[] {
  const span = win.end - win.start;
  if (!(span > 0)) return [];
  const ticks: HourTick[] = [];
  for (let ms = win.start; ms < win.end - 60_000; ms += HOUR_MS) {
    const hour = getZonedParts(ms, timeZone).hour;
    ticks.push({ ms, pct: ((ms - win.start) / span) * 100, hour, label: formatHour(hour) });
  }
  ticks.push({ ms: win.end, pct: 100, hour: 24, label: formatHour(24) });
  return ticks;
}

export interface PositionedSegment {
  id: string;
  state: ActivityState;
  /** UTC ms, clipped to the window */
  start: number;
  end: number;
  leftPct: number;
  widthPct: number;
  /** `true` when the employee was outside the assigned zone (`in_assigned_zone === false`). */
  outside: boolean;
}

/** Clips segments to the window, sorts them, merges touching same-state runs and positions them in percent. */
export function positionSegments(segments: readonly TimelineSegment[], win: DayWindow): PositionedSegment[] {
  const span = win.end - win.start;
  if (!(span > 0)) return [];
  const clipped = segments
    .map((s) => ({
      state: s.state,
      start: Math.max(Date.parse(s.started_at), win.start),
      end: Math.min(Date.parse(s.ended_at), win.end),
      outside: s.in_assigned_zone === false,
    }))
    .filter((s) => Number.isFinite(s.start) && Number.isFinite(s.end) && s.end > s.start)
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const merged: typeof clipped = [];
  for (const s of clipped) {
    const prev = merged[merged.length - 1];
    if (prev && prev.state === s.state && prev.outside === s.outside && s.start - prev.end <= MERGE_GAP_MS) {
      prev.end = Math.max(prev.end, s.end);
    } else {
      merged.push({ ...s });
    }
  }

  return merged.map((s, i) => ({
    id: `${i}:${s.start}`,
    state: s.state,
    start: s.start,
    end: s.end,
    outside: s.outside,
    leftPct: ((s.start - win.start) / span) * 100,
    widthPct: ((s.end - s.start) / span) * 100,
  }));
}

export interface TrackTotals {
  /** observed seconds */
  observed: number;
  /** seconds outside the assigned zone */
  outsideAssigned: number;
  byState: Partial<Record<ActivityState, number>>;
}

export function trackTotals(segments: readonly PositionedSegment[]): TrackTotals {
  const totals: TrackTotals = { observed: 0, outsideAssigned: 0, byState: {} };
  for (const s of segments) {
    const sec = (s.end - s.start) / 1000;
    totals.observed += sec;
    if (s.outside) totals.outsideAssigned += sec;
    totals.byState[s.state] = (totals.byState[s.state] ?? 0) + sec;
  }
  return totals;
}

/** States with time in any of the totals: employee states in chart order, then any others. */
export function statesInTotals(totals: readonly TrackTotals[]): ActivityState[] {
  const has = (s: ActivityState) => totals.some((t) => (t.byState[s] ?? 0) > 0);
  const ordered = EMPLOYEE_STATE_ORDER.filter(has);
  const extra = ACTIVITY_STATES.filter((s) => !EMPLOYEE_STATE_ORDER.includes(s) && has(s));
  return [...ordered, ...extra];
}
