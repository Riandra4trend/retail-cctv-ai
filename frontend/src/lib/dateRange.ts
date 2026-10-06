/**
 * Date range presets computed in the store timezone. Ranges are half-open `[from, to)` ISO
 * instants. Presets that include today end at the start of tomorrow, so query keys stay stable
 * for the whole day instead of changing every render.
 */
import { addDaysToLocalDate, localDateTimeToUtc, toLocalDate, weekdayOfLocalDate } from './time';

export const RANGE_PRESETS = ['today', 'yesterday', 'last_7d', 'last_30d', 'this_week', 'this_month', 'custom'] as const;
export type RangePreset = (typeof RANGE_PRESETS)[number];

export interface DateRange {
  preset: RangePreset;
  /** ISO UTC, inclusive */
  from: string;
  /** ISO UTC, exclusive */
  to: string;
}

const iso = (d: Date) => d.toISOString();

/** Local start/end dates (inclusive) of a preset. */
export function presetLocalDates(preset: Exclude<RangePreset, 'custom'>, tz: string, now: Date = new Date()): { fromDate: string; toDate: string } {
  const today = toLocalDate(now, tz);
  switch (preset) {
    case 'today':
      return { fromDate: today, toDate: today };
    case 'yesterday': {
      const y = addDaysToLocalDate(today, -1);
      return { fromDate: y, toDate: y };
    }
    case 'last_7d':
      return { fromDate: addDaysToLocalDate(today, -6), toDate: today };
    case 'last_30d':
      return { fromDate: addDaysToLocalDate(today, -29), toDate: today };
    case 'this_week':
      return { fromDate: addDaysToLocalDate(today, -weekdayOfLocalDate(today)), toDate: today };
    case 'this_month':
      return { fromDate: `${today.slice(0, 8)}01`, toDate: today };
    default:
      return { fromDate: today, toDate: today };
  }
}

/** Range for inclusive local dates: `[fromDate 00:00, toDate + 1 day 00:00)` in `tz`. */
export function localDatesToRange(fromDate: string, toDate: string, tz: string, preset: RangePreset = 'custom'): DateRange {
  const [a, b] = fromDate <= toDate ? [fromDate, toDate] : [toDate, fromDate];
  return {
    preset,
    from: iso(localDateTimeToUtc(a, tz)),
    to: iso(localDateTimeToUtc(addDaysToLocalDate(b, 1), tz)),
  };
}

export function presetRange(preset: Exclude<RangePreset, 'custom'>, tz: string, now: Date = new Date()): DateRange {
  const { fromDate, toDate } = presetLocalDates(preset, tz, now);
  return localDatesToRange(fromDate, toDate, tz, preset);
}

/** Inclusive local dates covered by a range (for the custom inputs). */
export function rangeToLocalDates(range: Pick<DateRange, 'from' | 'to'>, tz: string): { fromDate: string; toDate: string } {
  const fromDate = toLocalDate(range.from, tz);
  // `to` is exclusive: step back one millisecond.
  const toDate = toLocalDate(new Date(new Date(range.to).getTime() - 1), tz);
  return { fromDate, toDate: toDate < fromDate ? fromDate : toDate };
}

/** Last `hours` hours ending now (rounded down to the minute for stable keys). */
export function lastHoursRange(hours: number, now: Date = new Date()): { from: string; to: string } {
  const to = new Date(Math.floor(now.getTime() / 60000) * 60000);
  return { from: iso(new Date(to.getTime() - hours * 3600_000)), to: iso(to) };
}

/** Suggests a bucket for a range: 15m up to 36 hours, 1h up to 14 days, else 1d. */
export function bucketForRange(range: Pick<DateRange, 'from' | 'to'>): '15m' | '1h' | '1d' {
  const hours = (new Date(range.to).getTime() - new Date(range.from).getTime()) / 3600_000;
  if (hours <= 36) return '15m';
  if (hours <= 24 * 14) return '1h';
  return '1d';
}
