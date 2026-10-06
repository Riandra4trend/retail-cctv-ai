/**
 * Mirror of `contracts/cctv_contracts/schedule.py`.
 *
 * Days are numbered like Python's `datetime.weekday()`: 0 = Monday ... 6 = Sunday.
 * - `start < end`  active on each listed day from start (inclusive) to end (exclusive).
 * - `start > end`  crosses midnight: from start on a listed day until end on the next day.
 * - `start == end` the whole listed day.
 */

/** `"HH:MM"` (the API may also return `"HH:MM:SS"`; see `normalizeLocalTime`). */
export type LocalTime = string;

export const ALL_DAYS: readonly number[] = [0, 1, 2, 3, 4, 5, 6];
export const DEFAULT_TIMEZONE = 'Asia/Jakarta';

export interface TimeWindow {
  days: number[];
  start: LocalTime;
  end: LocalTime;
}

export interface BreakWindow {
  start: LocalTime;
  end: LocalTime;
}

const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$/;

/** True for `HH:MM` or `HH:MM:SS` in 24-hour time. */
export function isValidLocalTime(value: string): boolean {
  return TIME_RE.test(value.trim());
}

/** Trims seconds: `"07:00:00"` -> `"07:00"`. Returns the input when it is not a valid time. */
export function normalizeLocalTime(value: string): LocalTime {
  const m = TIME_RE.exec(value.trim());
  return m ? `${m[1]}:${m[2]}` : value;
}

/** Minutes since midnight for a valid local time (seconds are ignored), else `NaN`. */
export function localTimeToMinutes(value: string): number {
  const m = TIME_RE.exec(value.trim());
  if (!m) return Number.NaN;
  return Number(m[1]) * 60 + Number(m[2]);
}

export function minutesToLocalTime(minutes: number): LocalTime {
  const total = ((Math.round(minutes) % 1440) + 1440) % 1440;
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

/** `end <= start` (and not equal) crosses midnight; `start == end` is a whole day. */
export function crossesMidnight(start: LocalTime, end: LocalTime): boolean {
  return localTimeToMinutes(start) > localTimeToMinutes(end);
}

/** Window length in minutes (1440 for `start == end`). */
export function windowDurationMinutes(start: LocalTime, end: LocalTime): number {
  const s = localTimeToMinutes(start);
  const e = localTimeToMinutes(end);
  if (Number.isNaN(s) || Number.isNaN(e)) return 0;
  if (s === e) return 1440;
  return e > s ? e - s : e + 1440 - s;
}

/**
 * `TimeWindow.contains` for a local weekday (0=Mon) and minutes since midnight in the store's
 * timezone.
 */
export function windowContains(window: TimeWindow, weekday: number, minutes: number): boolean {
  const s = localTimeToMinutes(window.start);
  const e = localTimeToMinutes(window.end);
  if (s === e) return window.days.includes(weekday);
  if (s < e) return window.days.includes(weekday) && minutes >= s && minutes < e;
  if (minutes >= s) return window.days.includes(weekday);
  if (minutes < e) return window.days.includes((weekday + 6) % 7);
  return false;
}

export function validateDays(days: readonly number[]): number[] {
  return Array.from(new Set(days.filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))).sort(
    (a, b) => a - b,
  );
}
