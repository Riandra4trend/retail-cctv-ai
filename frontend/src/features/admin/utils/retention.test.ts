import { describe, expect, it } from 'vitest';
import type { RetentionSettings } from '@/api/types';
import { approxDuration, decreasedFields, parseRetentionDraft, retentionChanged, retentionIssue, retentionToDraft } from './retention';

const SAVED: RetentionSettings = {
  raw_video_days: 14,
  event_clips_days: 90,
  structured_events_days: 395,
  analytics_days: 395,
  audit_log_days: 730,
  dataset_days: 365,
};

describe('retentionIssue', () => {
  it('enforces the API bounds', () => {
    expect(retentionIssue('raw_video_days', '1')).toBeNull();
    expect(retentionIssue('raw_video_days', '30')).toBeNull();
    expect(retentionIssue('raw_video_days', '31')).toEqual({ code: 'range', min: 1, max: 30 });
    expect(retentionIssue('event_clips_days', '6')).toEqual({ code: 'range', min: 7, max: 365 });
    expect(retentionIssue('audit_log_days', '3650')).toBeNull();
    expect(retentionIssue('audit_log_days', '89')).toEqual({ code: 'range', min: 90, max: 3650 });
  });

  it('requires a whole number', () => {
    expect(retentionIssue('dataset_days', '')).toMatchObject({ code: 'required' });
    expect(retentionIssue('dataset_days', '12.5')).toMatchObject({ code: 'integer' });
    expect(retentionIssue('dataset_days', '-40')).toMatchObject({ code: 'integer' });
  });
});

describe('parseRetentionDraft', () => {
  it('parses a valid draft', () => {
    expect(parseRetentionDraft(retentionToDraft(SAVED))).toEqual({ ok: true, value: SAVED });
  });

  it('collects issues per field', () => {
    const result = parseRetentionDraft({ ...retentionToDraft(SAVED), raw_video_days: '0', dataset_days: 'abc' });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(Object.keys(result.issues).sort()).toEqual(['dataset_days', 'raw_video_days']);
  });
});

describe('change detection', () => {
  it('lists shortened periods', () => {
    const next = { ...SAVED, raw_video_days: 7, audit_log_days: 1000 };
    expect(retentionChanged(SAVED, next)).toBe(true);
    expect(retentionChanged(SAVED, { ...SAVED })).toBe(false);
    expect(decreasedFields(SAVED, next)).toEqual(['raw_video_days']);
  });
});

describe('approxDuration', () => {
  it('converts days to months or years', () => {
    expect(approxDuration(30)).toBeNull();
    expect(approxDuration(90)).toEqual({ unit: 'months', value: 3 });
    expect(approxDuration(395)).toEqual({ unit: 'months', value: 13 });
    expect(approxDuration(730)).toEqual({ unit: 'years', value: 2 });
    expect(approxDuration(1000)).toEqual({ unit: 'years', value: 2.7 });
    expect(approxDuration(3650)).toEqual({ unit: 'years', value: 10 });
  });
});
