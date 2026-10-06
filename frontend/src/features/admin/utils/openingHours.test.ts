import { describe, expect, it } from 'vitest';
import {
  MAX_WINDOWS,
  describeWindows,
  formatDays,
  fromTimeWindows,
  newWindowDraft,
  sameWindows,
  toTimeWindows,
  toggleDay,
  windowIssues,
  windowKind,
  windowsIssues,
} from './openingHours';

describe('windowKind', () => {
  it('detects same-day, overnight and all-day windows', () => {
    expect(windowKind('08:00', '22:00')).toBe('same_day');
    expect(windowKind('18:00', '02:00')).toBe('overnight');
    expect(windowKind('07:00', '07:00')).toBe('all_day');
    expect(windowKind('07:00:00', '07:00')).toBe('all_day');
  });

  it('returns null for invalid times', () => {
    expect(windowKind('', '22:00')).toBeNull();
    expect(windowKind('08:00', '25:00')).toBeNull();
  });
});

describe('windowIssues', () => {
  it('requires at least one day and valid times', () => {
    expect(windowIssues({ days: [0], start: '08:00', end: '17:00' })).toEqual([]);
    expect(windowIssues({ days: [], start: '08:00', end: '17:00' })).toEqual(['no_days']);
    expect(windowIssues({ days: [9], start: '08:00', end: '17:00' })).toEqual(['no_days']);
    expect(windowIssues({ days: [1], start: '', end: '24:30' })).toEqual(['invalid_start', 'invalid_end']);
  });

  it('flags lists longer than the backend limit', () => {
    const many = Array.from({ length: MAX_WINDOWS + 1 }, () => newWindowDraft());
    const result = windowsIssues(many);
    expect(result.tooMany).toBe(true);
    expect(result.valid).toBe(false);
    expect(windowsIssues(many.slice(0, MAX_WINDOWS)).valid).toBe(true);
  });
});

describe('toggleDay', () => {
  it('adds days sorted and removes existing days', () => {
    expect(toggleDay([4, 0], 2)).toEqual([0, 2, 4]);
    expect(toggleDay([0, 2, 4], 2)).toEqual([0, 4]);
  });
});

describe('conversion', () => {
  it('normalizes drafts for the API', () => {
    expect(toTimeWindows([{ days: [6, 0, 0], start: '07:00:00', end: '22:00' }])).toEqual([{ days: [0, 6], start: '07:00', end: '22:00' }]);
  });

  it('creates drafts with unique keys and normalized values', () => {
    const drafts = fromTimeWindows([
      { days: [1, 0], start: '08:00:00', end: '17:00' },
      { days: [5], start: '09:00', end: '01:00' },
    ]);
    expect(drafts).toHaveLength(2);
    expect(drafts[0]?.days).toEqual([0, 1]);
    expect(drafts[0]?.start).toBe('08:00');
    expect(drafts[0]?.key).not.toBe(drafts[1]?.key);
    expect(fromTimeWindows(null)).toEqual([]);
  });

  it('compares windows after normalization', () => {
    expect(sameWindows([{ days: [1, 0], start: '08:00:00', end: '17:00' }], [{ days: [0, 1], start: '08:00', end: '17:00' }])).toBe(true);
    expect(sameWindows([{ days: [0], start: '08:00', end: '17:00' }], [{ days: [0], start: '08:00', end: '18:00' }])).toBe(false);
    expect(sameWindows([], [{ days: [0], start: '08:00', end: '17:00' }])).toBe(false);
  });
});

describe('formatDays / describeWindows', () => {
  it('compresses consecutive runs of three or more days', () => {
    expect(formatDays([0, 1, 2, 3, 4], 'en', 'Every day')).toBe('Mon–Fri');
    expect(formatDays([5, 6], 'en', 'Every day')).toBe('Sat, Sun');
    expect(formatDays([0, 2, 4], 'en', 'Every day')).toBe('Mon, Wed, Fri');
    expect(formatDays([0, 1, 2, 3, 4, 5, 6], 'en', 'Every day')).toBe('Every day');
  });

  it('describes each window on one line', () => {
    expect(describeWindows([{ days: [0, 1, 2, 3, 4], start: '07:00:00', end: '22:00' }], 'en', 'Every day')).toEqual(['Mon–Fri 07:00–22:00']);
  });
});
