/**
 * Timezone helpers built on Intl (no tz database shipped). All store-facing dates are shown
 * and computed in the store's IANA timezone (e.g. `Asia/Jakarta`).
 */
import type { Locale } from '@/api/types';

export const DEFAULT_TIMEZONE = 'Asia/Jakarta';

/** Intl locale used for formatting: Indonesian, and 24-hour English. */
export function toIntlLocale(lang: Locale | string): string {
  return lang === 'en' ? 'en-GB' : 'id-ID';
}

export function toDate(value: Date | string | number): Date {
  return value instanceof Date ? value : new Date(value);
}

export function isValidTimeZone(tz: string): boolean {
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

export function safeTimeZone(tz: string | null | undefined): string {
  return tz && isValidTimeZone(tz) ? tz : DEFAULT_TIMEZONE;
}

const partsCache = new Map<string, Intl.DateTimeFormat>();
function partsFormatter(tz: string): Intl.DateTimeFormat {
  let f = partsCache.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      weekday: 'short',
    });
    partsCache.set(tz, f);
  }
  return f;
}

const WEEKDAYS: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };

export interface ZonedParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  /** 0 = Monday … 6 = Sunday (like the contracts) */
  weekday: number;
}

/** Wall-clock parts of an instant in a timezone. */
export function getZonedParts(value: Date | string | number, tz: string): ZonedParts {
  const parts = partsFormatter(safeTimeZone(tz)).formatToParts(toDate(value));
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? '0';
  const hour = Number(get('hour'));
  return {
    year: Number(get('year')),
    month: Number(get('month')),
    day: Number(get('day')),
    hour: hour === 24 ? 0 : hour,
    minute: Number(get('minute')),
    second: Number(get('second')),
    weekday: WEEKDAYS[get('weekday')] ?? 0,
  };
}

/** Offset of the timezone from UTC in minutes at an instant (Jakarta = +420). */
export function tzOffsetMinutes(value: Date | string | number, tz: string): number {
  const d = toDate(value);
  const p = getZonedParts(d, tz);
  const asUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
  return Math.round((asUtc - Math.floor(d.getTime() / 1000) * 1000) / 60000);
}

/** The UTC instant at which the wall clock in `tz` shows the given local date/time. */
export function zonedTimeToUtc(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  second: number,
  tz: string,
): Date {
  const guess = Date.UTC(year, month - 1, day, hour, minute, second);
  const off1 = tzOffsetMinutes(new Date(guess), tz);
  let candidate = guess - off1 * 60000;
  const off2 = tzOffsetMinutes(new Date(candidate), tz);
  if (off2 !== off1) candidate = guess - off2 * 60000;
  return new Date(candidate);
}

const LOCAL_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export function isLocalDate(value: string): boolean {
  return LOCAL_DATE_RE.test(value);
}

function parseLocalDate(localDate: string): [number, number, number] {
  const m = LOCAL_DATE_RE.exec(localDate);
  if (!m) throw new Error(`invalid local date ${localDate}`);
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

/** `YYYY-MM-DD` of an instant in a timezone. */
export function toLocalDate(value: Date | string | number, tz: string): string {
  const p = getZonedParts(value, tz);
  return `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`;
}

/** UTC instant of `localDate` + `time` (HH:MM) in a timezone. */
export function localDateTimeToUtc(localDate: string, tz: string, time = '00:00'): Date {
  const [y, m, d] = parseLocalDate(localDate);
  const [hh, mm] = time.split(':').map(Number);
  return zonedTimeToUtc(y, m, d, hh ?? 0, mm ?? 0, 0, tz);
}

export function addDaysToLocalDate(localDate: string, days: number): string {
  const [y, m, d] = parseLocalDate(localDate);
  const t = new Date(Date.UTC(y, m - 1, d + days));
  return t.toISOString().slice(0, 10);
}

/** 0 = Monday … 6 = Sunday */
export function weekdayOfLocalDate(localDate: string): number {
  const [y, m, d] = parseLocalDate(localDate);
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
}

export function startOfLocalDay(value: Date | string | number, tz: string): Date {
  return localDateTimeToUtc(toLocalDate(value, tz), tz);
}

/** Minutes since local midnight in a timezone. */
export function localMinutesOfDay(value: Date | string | number, tz: string): number {
  const p = getZonedParts(value, tz);
  return p.hour * 60 + p.minute;
}

export function diffDays(fromLocalDate: string, toLocalDate: string): number {
  const [y1, m1, d1] = parseLocalDate(fromLocalDate);
  const [y2, m2, d2] = parseLocalDate(toLocalDate);
  return Math.round((Date.UTC(y2, m2 - 1, d2) - Date.UTC(y1, m1 - 1, d1)) / 86_400_000);
}
