/**
 * Locale-aware formatting (Indonesian / English). Dates are rendered in the store timezone.
 * `formatDuration` mirrors `cctv_contracts.rules.format_duration` so durations read the same as
 * server-generated titles ("3 mnt", "1 min 30 s").
 */
import type { Locale } from '@/api/types';
import { safeTimeZone, toDate, toIntlLocale } from './time';

export const NOT_SET = '-';
export const EMPTY = NOT_SET;

type DateStyle =
  | 'datetime'
  | 'datetime-seconds'
  | 'date'
  | 'date-short'
  | 'date-long'
  | 'time'
  | 'time-seconds'
  | 'weekday-time'
  | 'month-day';

const STYLE_OPTIONS: Record<DateStyle, Intl.DateTimeFormatOptions> = {
  datetime: { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' },
  'datetime-seconds': {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  },
  date: { day: 'numeric', month: 'short', year: 'numeric' },
  'date-short': { day: '2-digit', month: '2-digit', year: 'numeric' },
  'date-long': { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' },
  time: { hour: '2-digit', minute: '2-digit' },
  'time-seconds': { hour: '2-digit', minute: '2-digit', second: '2-digit' },
  'weekday-time': { weekday: 'short', hour: '2-digit', minute: '2-digit' },
  'month-day': { day: 'numeric', month: 'short' },
};

const dtfCache = new Map<string, Intl.DateTimeFormat>();
function dtf(lang: Locale, tz: string, style: DateStyle): Intl.DateTimeFormat {
  const key = `${lang}|${tz}|${style}`;
  let f = dtfCache.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat(toIntlLocale(lang), { ...STYLE_OPTIONS[style], timeZone: tz, hourCycle: 'h23' });
    dtfCache.set(key, f);
  }
  return f;
}

export function formatDateTime(
  value: string | number | Date | null | undefined,
  lang: Locale,
  timeZone: string | null | undefined,
  style: DateStyle = 'datetime',
): string {
  if (value === null || value === undefined || value === '') return EMPTY;
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return EMPTY;
  return dtf(lang, safeTimeZone(timeZone), style).format(d);
}

/** `YYYY-MM-DD` local dates (no timezone conversion). */
export function formatLocalDate(localDate: string | null | undefined, lang: Locale, style: 'date' | 'date-long' | 'month-day' = 'date'): string {
  if (!localDate) return EMPTY;
  const d = new Date(`${localDate}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return localDate;
  return dtf(lang, 'UTC', style).format(d);
}

const rtfCache = new Map<string, Intl.RelativeTimeFormat>();
function rtf(lang: Locale): Intl.RelativeTimeFormat {
  let f = rtfCache.get(lang);
  if (!f) {
    f = new Intl.RelativeTimeFormat(toIntlLocale(lang), { numeric: 'auto' });
    rtfCache.set(lang, f);
  }
  return f;
}

/** "2 minutes ago" / "2 menit yang lalu". */
export function formatRelativeTime(value: string | number | Date | null | undefined, lang: Locale, now: number = Date.now()): string {
  if (value === null || value === undefined || value === '') return EMPTY;
  const t = toDate(value).getTime();
  if (Number.isNaN(t)) return EMPTY;
  const diffSec = Math.round((t - now) / 1000);
  const abs = Math.abs(diffSec);
  if (abs < 45) return rtf(lang).format(0, 'second');
  if (abs < 45 * 60) return rtf(lang).format(Math.round(diffSec / 60), 'minute');
  if (abs < 22 * 3600) return rtf(lang).format(Math.round(diffSec / 3600), 'hour');
  if (abs < 26 * 86400) return rtf(lang).format(Math.round(diffSec / 86400), 'day');
  if (abs < 320 * 86400) return rtf(lang).format(Math.round(diffSec / (30 * 86400)), 'month');
  return rtf(lang).format(Math.round(diffSec / (365 * 86400)), 'year');
}

const DURATION_UNITS: Record<Locale, [string, string, string]> = {
  en: ['h', 'min', 's'],
  id: ['j', 'mnt', 'dtk'],
};

/**
 * Compact duration: `45 s`, `5 min`, `1 min 30 s`, `2 h 5 min` (`j`/`mnt`/`dtk` in Indonesian).
 * At most two units, like the backend.
 */
export function formatDuration(seconds: number | null | undefined, lang: Locale): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return EMPTY;
  const units = DURATION_UNITS[lang] ?? DURATION_UNITS.en;
  const total = Math.round(Math.max(0, seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const parts: string[] = [];
  if (h) parts.push(`${h} ${units[0]}`);
  if (m) parts.push(`${m} ${units[1]}`);
  if (s || parts.length === 0) parts.push(`${s} ${units[2]}`);
  return parts.slice(0, 2).join(' ');
}

const nfCache = new Map<string, Intl.NumberFormat>();
function nf(lang: Locale, options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = `${lang}|${JSON.stringify(options)}`;
  let f = nfCache.get(key);
  if (!f) {
    f = new Intl.NumberFormat(toIntlLocale(lang), options);
    nfCache.set(key, f);
  }
  return f;
}

export function formatNumber(
  value: number | null | undefined,
  lang: Locale,
  options: { maximumFractionDigits?: number; minimumFractionDigits?: number } = {},
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return nf(lang, { maximumFractionDigits: options.maximumFractionDigits ?? 0, minimumFractionDigits: options.minimumFractionDigits ?? 0 }).format(value);
}

/** 1 284 / 12,9 rb / 4,2 jt (compact notation). */
export function formatCompact(value: number | null | undefined, lang: Locale): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return nf(lang, { notation: 'compact', maximumFractionDigits: 1 }).format(value);
}

/** Percent where the API value is already 0..100 (`*_pct` fields). */
export function formatPercent(value: number | null | undefined, lang: Locale, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return nf(lang, { style: 'percent', maximumFractionDigits: digits, minimumFractionDigits: 0 }).format(value / 100);
}

/** Percent from a 0..1 ratio (`precision`, `confidence`). */
export function formatRatio(value: number | null | undefined, lang: Locale, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return nf(lang, { style: 'percent', maximumFractionDigits: digits, minimumFractionDigits: 0 }).format(value);
}

/** Signed percent change, e.g. `+4,2%` / `−15%` (value 0..100 scale). */
export function formatSignedPercent(value: number | null | undefined, lang: Locale, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  return nf(lang, { style: 'percent', maximumFractionDigits: digits, signDisplay: 'exceptZero' }).format(value / 100);
}

/** `850 ms` / `1,2 s` / `2 min 5 s`. */
export function formatLatency(ms: number | null | undefined, lang: Locale): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return EMPTY;
  if (ms < 1000) return `${formatNumber(ms, lang)} ms`;
  if (ms < 60_000) return `${formatNumber(ms / 1000, lang, { maximumFractionDigits: 1 })} s`;
  return formatDuration(ms / 1000, lang);
}

/** `07:00` for an hour 0..23. */
export function formatHour(hour: number): string {
  return `${String(hour).padStart(2, '0')}:00`;
}

/** Weekday name for 0 = Monday … 6 = Sunday. */
export function weekdayName(day: number, lang: Locale, style: 'long' | 'short' | 'narrow' = 'short'): string {
  // 2024-01-01 was a Monday.
  const d = new Date(Date.UTC(2024, 0, 1 + (((day % 7) + 7) % 7), 12));
  return new Intl.DateTimeFormat(toIntlLocale(lang), { weekday: style, timeZone: 'UTC' }).format(d);
}

export function formatBytes(bytes: number | null | undefined, lang: Locale): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return EMPTY;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${formatNumber(v, lang, { maximumFractionDigits: i === 0 ? 0 : 1 })} ${units[i]}`;
}

/** Truncates long identifiers for display (`a1b2c3…`). */
export function shortId(id: string | null | undefined, length = 8): string {
  if (!id) return EMPTY;
  return id.length > length ? `${id.slice(0, length)}…` : id;
}
