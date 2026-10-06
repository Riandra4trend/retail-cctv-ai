/** Retention settings form (CV-FR-102): bounds from docs/api.md §11 via `RETENTION_BOUNDS`. */
import { RETENTION_BOUNDS, type RetentionSettings } from '@/api/types';

export type RetentionField = keyof RetentionSettings;

export const RETENTION_FIELDS: readonly RetentionField[] = [
  'raw_video_days',
  'event_clips_days',
  'structured_events_days',
  'analytics_days',
  'audit_log_days',
  'dataset_days',
];

/** Privacy-policy defaults from the PRD: raw video 14 days, event clips 90 days, structured events 13 months. */
export const PRIVACY_POLICY_DEFAULTS: Partial<Record<RetentionField, number>> = {
  raw_video_days: 14,
  event_clips_days: 90,
  structured_events_days: 395,
};

export type RetentionDraft = Record<RetentionField, string>;

export function retentionToDraft(s: RetentionSettings): RetentionDraft {
  return {
    raw_video_days: String(s.raw_video_days),
    event_clips_days: String(s.event_clips_days),
    structured_events_days: String(s.structured_events_days),
    analytics_days: String(s.analytics_days),
    audit_log_days: String(s.audit_log_days),
    dataset_days: String(s.dataset_days),
  };
}

export interface RetentionIssue {
  code: 'required' | 'integer' | 'range';
  min: number;
  max: number;
}

export function retentionIssue(field: RetentionField, raw: string): RetentionIssue | null {
  const { min, max } = RETENTION_BOUNDS[field];
  const value = raw.trim();
  if (!value) return { code: 'required', min, max };
  if (!/^\d+$/.test(value)) return { code: 'integer', min, max };
  const n = Number(value);
  if (n < min || n > max) return { code: 'range', min, max };
  return null;
}

export type RetentionParseResult =
  | { ok: true; value: RetentionSettings }
  | { ok: false; issues: Partial<Record<RetentionField, RetentionIssue>> };

export function parseRetentionDraft(d: RetentionDraft): RetentionParseResult {
  const issues: Partial<Record<RetentionField, RetentionIssue>> = {};
  for (const field of RETENTION_FIELDS) {
    const issue = retentionIssue(field, d[field]);
    if (issue) issues[field] = issue;
  }
  if (Object.keys(issues).length > 0) return { ok: false, issues };
  return {
    ok: true,
    value: {
      raw_video_days: Number(d.raw_video_days),
      event_clips_days: Number(d.event_clips_days),
      structured_events_days: Number(d.structured_events_days),
      analytics_days: Number(d.analytics_days),
      audit_log_days: Number(d.audit_log_days),
      dataset_days: Number(d.dataset_days),
    },
  };
}

export function retentionChanged(saved: RetentionSettings, next: RetentionSettings): boolean {
  return RETENTION_FIELDS.some((f) => saved[f] !== next[f]);
}

/** Fields whose period gets shorter (older data will be purged). */
export function decreasedFields(saved: RetentionSettings, next: RetentionSettings): RetentionField[] {
  return RETENTION_FIELDS.filter((f) => next[f] < saved[f]);
}

/** Rough human equivalent: months from 60 days, years (one decimal) from 730 days. */
export function approxDuration(days: number): { unit: 'months' | 'years'; value: number } | null {
  if (!Number.isFinite(days) || days < 60) return null;
  if (days < 730) return { unit: 'months', value: Math.round(days / 30.4375) };
  return { unit: 'years', value: Math.round((days / 365.25) * 10) / 10 };
}
