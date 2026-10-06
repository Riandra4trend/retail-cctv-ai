/**
 * Opening-hours editing (`Store.opening_hours: TimeWindow[]`, docs/api.md §3).
 * Days are 0 = Monday … 6 = Sunday; `end < start` crosses midnight; `start == end` is the whole day.
 * An empty list means "always open".
 */
import type { Locale } from '@/api/types';
import {
  ALL_DAYS,
  isValidLocalTime,
  localTimeToMinutes,
  normalizeLocalTime,
  validateDays,
  type TimeWindow,
} from '@/contracts';
import { weekdayName } from '@/lib/format';
import { localKey } from './ids';

/** Same limit as the backend (`opening_hours` max 28 windows). */
export const MAX_WINDOWS = 28;

export const WEEKDAYS: readonly number[] = [0, 1, 2, 3, 4];
export const WEEKEND: readonly number[] = [5, 6];

export interface WindowDraft {
  key: string;
  days: number[];
  start: string;
  end: string;
}

export type WindowIssue = 'no_days' | 'invalid_start' | 'invalid_end';
export type WindowKind = 'same_day' | 'overnight' | 'all_day';

export function newWindowDraft(partial: Partial<Omit<WindowDraft, 'key'>> = {}): WindowDraft {
  return { key: localKey('win'), days: [...ALL_DAYS], start: '08:00', end: '22:00', ...partial };
}

/** `overnight` when the window ends on the next day, `all_day` when start == end. */
export function windowKind(start: string, end: string): WindowKind | null {
  if (!isValidLocalTime(start) || !isValidLocalTime(end)) return null;
  const s = localTimeToMinutes(start);
  const e = localTimeToMinutes(end);
  if (s === e) return 'all_day';
  return e < s ? 'overnight' : 'same_day';
}

export function windowIssues(w: Pick<WindowDraft, 'days' | 'start' | 'end'>): WindowIssue[] {
  const issues: WindowIssue[] = [];
  if (validateDays(w.days).length === 0) issues.push('no_days');
  if (!isValidLocalTime(w.start)) issues.push('invalid_start');
  if (!isValidLocalTime(w.end)) issues.push('invalid_end');
  return issues;
}

export function windowsIssues(list: readonly WindowDraft[]): { rows: WindowIssue[][]; tooMany: boolean; valid: boolean } {
  const rows = list.map(windowIssues);
  const tooMany = list.length > MAX_WINDOWS;
  return { rows, tooMany, valid: !tooMany && rows.every((r) => r.length === 0) };
}

export function toggleDay(days: readonly number[], day: number): number[] {
  return days.includes(day) ? days.filter((d) => d !== day) : validateDays([...days, day]);
}

/** Drafts -> API windows (sorted unique days, `HH:MM`). */
export function toTimeWindows(list: readonly Pick<WindowDraft, 'days' | 'start' | 'end'>[]): TimeWindow[] {
  return list.map((w) => ({ days: validateDays(w.days), start: normalizeLocalTime(w.start), end: normalizeLocalTime(w.end) }));
}

export function fromTimeWindows(list: readonly TimeWindow[] | null | undefined): WindowDraft[] {
  return (list ?? []).map((w) => ({
    key: localKey('win'),
    days: validateDays(w.days ?? []),
    start: normalizeLocalTime(w.start),
    end: normalizeLocalTime(w.end),
  }));
}

export function sameWindows(a: readonly TimeWindow[], b: readonly TimeWindow[]): boolean {
  const na = toTimeWindows(a);
  const nb = toTimeWindows(b);
  return (
    na.length === nb.length &&
    na.every((w, i) => {
      const o = nb[i];
      return !!o && w.start === o.start && w.end === o.end && w.days.length === o.days.length && w.days.every((d, j) => d === o.days[j]);
    })
  );
}

/** "Mon–Fri", "Sat, Sun", "Mon, Wed, Fri" or the `everyDay` label for all seven days. */
export function formatDays(days: readonly number[], lang: Locale, everyDay: string): string {
  const list = validateDays(days);
  if (list.length === 7) return everyDay;
  const runs: number[][] = [];
  for (const d of list) {
    const last = runs[runs.length - 1];
    if (last && d === (last[last.length - 1] ?? -2) + 1) last.push(d);
    else runs.push([d]);
  }
  return runs
    .map((run) =>
      run.length >= 3
        ? `${weekdayName(run[0] ?? 0, lang)}–${weekdayName(run[run.length - 1] ?? 0, lang)}`
        : run.map((d) => weekdayName(d, lang)).join(', '),
    )
    .join(', ');
}

/** One line per window, e.g. `Mon–Fri 07:00–22:00`. */
export function describeWindows(windows: readonly TimeWindow[], lang: Locale, everyDay: string): string[] {
  return windows.map((w) => `${formatDays(w.days, lang, everyDay)} ${normalizeLocalTime(w.start)}–${normalizeLocalTime(w.end)}`);
}
