/** Organization settings form: draft, validation and the "changed fields only" PATCH body. */
import type { Locale, Organization, OrgSettings, OrgUpdate } from '@/api/types';
import { isValidLocalTime, normalizeLocalTime } from '@/contracts';
import { sameList } from './staffRoles';
import { canonicalTimeZone, timeZoneIssue } from './timezones';

export const ORG_NAME_MAX = 200;

export interface OrgDraft {
  name: string;
  default_locale: Locale;
  hr_individual_reports: boolean;
  default_timezone: string;
  staff_roles: string[];
  gemini_enabled: boolean;
  summary_local_time: string;
  weekly_summary_day: number;
}

export function orgToDraft(org: Organization): OrgDraft {
  const s = org.settings;
  return {
    name: org.name,
    default_locale: org.default_locale,
    hr_individual_reports: s.hr_individual_reports,
    default_timezone: s.default_timezone,
    staff_roles: [...s.staff_roles],
    gemini_enabled: s.gemini_enabled,
    summary_local_time: normalizeLocalTime(s.summary_local_time),
    weekly_summary_day: s.weekly_summary_day,
  };
}

export interface OrgIssues {
  name?: 'required' | 'too_long';
  default_timezone?: 'required' | 'invalid';
  summary_local_time?: 'invalid';
}

export function validateOrgDraft(d: OrgDraft): OrgIssues {
  const issues: OrgIssues = {};
  const name = d.name.trim();
  if (!name) issues.name = 'required';
  else if (name.length > ORG_NAME_MAX) issues.name = 'too_long';
  const tz = timeZoneIssue(d.default_timezone);
  if (tz) issues.default_timezone = tz;
  if (!isValidLocalTime(d.summary_local_time)) issues.summary_local_time = 'invalid';
  return issues;
}

/** Only the fields that differ from `org`; `null` when nothing changed. */
export function buildOrgUpdate(org: Organization, d: OrgDraft): OrgUpdate | null {
  const body: OrgUpdate = {};
  const settings: Partial<OrgSettings> = {};
  const s = org.settings;

  const name = d.name.trim();
  if (name !== org.name) body.name = name;
  if (d.default_locale !== org.default_locale) body.default_locale = d.default_locale;

  if (d.hr_individual_reports !== s.hr_individual_reports) settings.hr_individual_reports = d.hr_individual_reports;
  const tz = canonicalTimeZone(d.default_timezone) ?? d.default_timezone.trim();
  if (tz !== s.default_timezone) settings.default_timezone = tz;
  if (!sameList(d.staff_roles, s.staff_roles)) settings.staff_roles = [...d.staff_roles];
  if (d.gemini_enabled !== s.gemini_enabled) settings.gemini_enabled = d.gemini_enabled;
  const time = normalizeLocalTime(d.summary_local_time);
  if (time !== normalizeLocalTime(s.summary_local_time)) settings.summary_local_time = time;
  if (d.weekly_summary_day !== s.weekly_summary_day) settings.weekly_summary_day = d.weekly_summary_day;

  if (Object.keys(settings).length > 0) body.settings = settings;
  return Object.keys(body).length > 0 ? body : null;
}
