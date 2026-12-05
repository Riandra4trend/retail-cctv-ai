import { describe, expect, it } from 'vitest';
import { backoffDelay } from './backoff';
import { bucketForRange, localDatesToRange, presetRange, rangeToLocalDates } from './dateRange';
import {
  formatDateTime,
  formatDuration,
  formatLatency,
  formatLocalDate,
  formatNumber,
  formatPercent,
  formatRatio,
  formatRelativeTime,
  formatSignedPercent,
  NOT_SET,
  weekdayName,
} from './format';
import {
  addDaysToLocalDate,
  getZonedParts,
  localDateTimeToUtc,
  toLocalDate,
  tzOffsetMinutes,
  weekdayOfLocalDate,
  zonedTimeToUtc,
} from './time';

describe('formatDuration (mirrors format_duration)', () => {
  it('formats like the backend', () => {
    expect(formatDuration(45, 'en')).toBe('45 s');
    expect(formatDuration(300, 'en')).toBe('5 min');
    expect(formatDuration(90, 'en')).toBe('1 min 30 s');
    expect(formatDuration(3600 + 300 + 7, 'en')).toBe('1 h 5 min');
    expect(formatDuration(0, 'en')).toBe('0 s');
    expect(formatDuration(120, 'id')).toBe('2 mnt');
    expect(formatDuration(3725, 'id')).toBe('1 j 2 mnt');
    expect(formatDuration(null, 'en')).toBe(NOT_SET);
    expect(NOT_SET).toBe('-');
  });
});

describe('timezone helpers', () => {
  it('computes zoned parts and offsets', () => {
    const p = getZonedParts('2026-10-05T17:30:00Z', 'Asia/Jakarta');
    expect(p).toMatchObject({ year: 2026, month: 10, day: 6, hour: 0, minute: 30, weekday: 1 });
    expect(tzOffsetMinutes('2026-10-05T00:00:00Z', 'Asia/Jakarta')).toBe(420);
    expect(tzOffsetMinutes('2026-10-05T00:00:00Z', 'Asia/Makassar')).toBe(480);
  });

  it('converts local wall time to UTC', () => {
    expect(zonedTimeToUtc(2026, 10, 5, 0, 0, 0, 'Asia/Jakarta').toISOString()).toBe('2026-10-04T17:00:00.000Z');
    expect(localDateTimeToUtc('2026-10-05', 'Asia/Jayapura', '08:30').toISOString()).toBe('2026-10-04T23:30:00.000Z');
    // DST zone: New York is UTC-4 in October.
    expect(zonedTimeToUtc(2026, 10, 5, 12, 0, 0, 'America/New_York').toISOString()).toBe('2026-10-05T16:00:00.000Z');
  });

  it('handles local dates', () => {
    expect(toLocalDate('2026-10-04T18:00:00Z', 'Asia/Jakarta')).toBe('2026-10-05');
    expect(addDaysToLocalDate('2026-12-31', 1)).toBe('2027-01-01');
    expect(addDaysToLocalDate('2026-03-01', -1)).toBe('2026-02-28');
    expect(weekdayOfLocalDate('2026-10-05')).toBe(0); // Monday
    expect(weekdayOfLocalDate('2026-10-11')).toBe(6); // Sunday
  });
});

describe('date ranges', () => {
  const now = new Date('2026-10-07T05:00:00Z'); // Wed 12:00 in Jakarta

  it('computes presets in the store timezone', () => {
    expect(presetRange('today', 'Asia/Jakarta', now)).toEqual({
      preset: 'today',
      from: '2026-10-06T17:00:00.000Z',
      to: '2026-10-07T17:00:00.000Z',
    });
    expect(presetRange('yesterday', 'Asia/Jakarta', now).from).toBe('2026-10-05T17:00:00.000Z');
    expect(presetRange('last_7d', 'Asia/Jakarta', now).from).toBe('2026-09-30T17:00:00.000Z');
    expect(presetRange('this_week', 'Asia/Jakarta', now).from).toBe('2026-10-04T17:00:00.000Z'); // Monday
    expect(presetRange('this_month', 'Asia/Jakarta', now).from).toBe('2026-09-30T17:00:00.000Z');
  });

  it('round-trips custom local dates', () => {
    const r = localDatesToRange('2026-10-01', '2026-10-03', 'Asia/Jakarta');
    expect(r.to).toBe('2026-10-03T17:00:00.000Z');
    expect(rangeToLocalDates(r, 'Asia/Jakarta')).toEqual({ fromDate: '2026-10-01', toDate: '2026-10-03' });
    // Reversed input is normalized.
    expect(localDatesToRange('2026-10-03', '2026-10-01', 'Asia/Jakarta').from).toBe(r.from);
  });

  it('suggests buckets', () => {
    expect(bucketForRange(presetRange('today', 'Asia/Jakarta', now))).toBe('15m');
    expect(bucketForRange(presetRange('last_7d', 'Asia/Jakarta', now))).toBe('1h');
    expect(bucketForRange(presetRange('last_30d', 'Asia/Jakarta', now))).toBe('1d');
  });
});

describe('formatters', () => {
  it('formats dates in the store timezone', () => {
    expect(formatDateTime('2026-10-05T01:05:00Z', 'en', 'Asia/Jakarta', 'time')).toBe('08:05');
    expect(formatDateTime('2026-10-05T01:05:00Z', 'id', 'Asia/Jakarta', 'time')).toMatch(/08[.:]05/);
    expect(formatDateTime(null, 'en', 'Asia/Jakarta')).toBe(NOT_SET);
    expect(formatLocalDate('2026-10-05', 'en')).toContain('2026');
  });

  it('formats numbers and percentages per locale', () => {
    expect(formatNumber(1234567, 'en')).toBe('1,234,567');
    expect(formatNumber(1234567, 'id')).toBe('1.234.567');
    expect(formatPercent(85, 'en')).toBe('85%');
    expect(formatRatio(0.853, 'en', 1)).toBe('85.3%');
    expect(formatSignedPercent(-15, 'en', 0)).toBe('-15%');
    expect(formatLatency(850, 'en')).toBe('850 ms');
    expect(formatLatency(1250, 'en')).toBe('1.3 s');
  });

  it('formats relative times', () => {
    const now = Date.parse('2026-10-05T10:00:00Z');
    expect(formatRelativeTime('2026-10-05T09:58:00Z', 'en', now)).toBe('2 minutes ago');
    expect(formatRelativeTime('2026-10-05T09:59:50Z', 'en', now)).toBe('now');
    expect(formatRelativeTime('2026-10-05T07:00:00Z', 'id', now)).toContain('3 jam');
  });

  it('names weekdays from Monday = 0', () => {
    expect(weekdayName(0, 'en', 'long')).toBe('Monday');
    expect(weekdayName(6, 'en', 'long')).toBe('Sunday');
    expect(weekdayName(0, 'id', 'long')).toBe('Senin');
  });
});

describe('backoffDelay', () => {
  it('grows exponentially and caps', () => {
    const noJitter = { jitter: 0 };
    expect(backoffDelay(0, noJitter)).toBe(1000);
    expect(backoffDelay(1, noJitter)).toBe(2000);
    expect(backoffDelay(3, noJitter)).toBe(8000);
    expect(backoffDelay(10, noJitter)).toBe(30000);
  });

  it('applies bounded jitter', () => {
    expect(backoffDelay(2, { jitter: 0.5 }, () => 0)).toBe(2000);
    expect(backoffDelay(2, { jitter: 0.5 }, () => 1)).toBe(6000);
  });
});
