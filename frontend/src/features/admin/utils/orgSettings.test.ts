import { describe, expect, it } from 'vitest';
import type { Organization } from '@/api/types';
import { addStaffRoles, sameList } from './staffRoles';
import { buildOrgUpdate, orgToDraft, validateOrgDraft } from './orgSettings';
import { canonicalTimeZone, timeZoneIssue } from './timezones';

const ORG: Organization = {
  id: 'org-1',
  name: 'Kopi Senja',
  default_locale: 'id',
  settings: {
    hr_individual_reports: false,
    default_timezone: 'Asia/Jakarta',
    staff_roles: ['barista', 'cashier'],
    gemini_enabled: true,
    gemini_paid_tier: false,
    summary_local_time: '22:30:00',
    weekly_summary_day: 0,
  },
};

describe('buildOrgUpdate', () => {
  it('returns null when nothing changed (seconds in times are ignored)', () => {
    expect(buildOrgUpdate(ORG, orgToDraft(ORG))).toBeNull();
  });

  it('sends only the changed fields', () => {
    const draft = { ...orgToDraft(ORG), name: '  Kopi Senja Group ', hr_individual_reports: true, weekly_summary_day: 4 };
    expect(buildOrgUpdate(ORG, draft)).toEqual({ name: 'Kopi Senja Group', settings: { hr_individual_reports: true, weekly_summary_day: 4 } });
  });

  it('canonicalizes the timezone before comparing', () => {
    expect(buildOrgUpdate(ORG, { ...orgToDraft(ORG), default_timezone: 'asia/jakarta' })).toBeNull();
    expect(buildOrgUpdate(ORG, { ...orgToDraft(ORG), default_timezone: 'asia/makassar' })).toEqual({ settings: { default_timezone: 'Asia/Makassar' } });
  });

  it('detects staff role and locale changes', () => {
    expect(buildOrgUpdate(ORG, { ...orgToDraft(ORG), staff_roles: ['barista'], default_locale: 'en', summary_local_time: '21:00' })).toEqual({
      default_locale: 'en',
      settings: { staff_roles: ['barista'], summary_local_time: '21:00' },
    });
  });
});

describe('validateOrgDraft', () => {
  it('validates name, timezone and summary time', () => {
    expect(validateOrgDraft(orgToDraft(ORG))).toEqual({});
    expect(validateOrgDraft({ ...orgToDraft(ORG), name: ' ', default_timezone: 'Mars/Base', summary_local_time: '25:00' })).toEqual({
      name: 'required',
      default_timezone: 'invalid',
      summary_local_time: 'invalid',
    });
    expect(validateOrgDraft({ ...orgToDraft(ORG), name: 'x'.repeat(201), default_timezone: '' })).toEqual({ name: 'too_long', default_timezone: 'required' });
  });
});

describe('timezones', () => {
  it('canonicalizes valid IANA names', () => {
    expect(canonicalTimeZone('asia/jakarta')).toBe('Asia/Jakarta');
    expect(canonicalTimeZone(' Asia/Jayapura ')).toBe('Asia/Jayapura');
    expect(canonicalTimeZone('Mars/Base')).toBeNull();
    expect(canonicalTimeZone('')).toBeNull();
    expect(timeZoneIssue('')).toBe('required');
    expect(timeZoneIssue('Nope/Nope')).toBe('invalid');
    expect(timeZoneIssue('Asia/Singapore')).toBeNull();
  });
});

describe('addStaffRoles', () => {
  it('normalizes and appends roles', () => {
    expect(addStaffRoles(['barista'], '  Shift   Lead ')).toEqual({ ok: true, roles: ['barista', 'shift lead'], added: ['shift lead'] });
  });

  it('accepts comma-separated lists and skips duplicates', () => {
    expect(addStaffRoles(['barista'], 'Barista, cashier, kitchen')).toEqual({ ok: true, roles: ['barista', 'cashier', 'kitchen'], added: ['cashier', 'kitchen'] });
  });

  it('reports empty, invalid and duplicate input', () => {
    expect(addStaffRoles([], '  ')).toEqual({ ok: false, reason: 'empty' });
    expect(addStaffRoles([], 'barista!')).toEqual({ ok: false, reason: 'invalid', value: 'barista!' });
    expect(addStaffRoles(['barista'], 'BARISTA')).toEqual({ ok: false, reason: 'duplicate', value: 'barista' });
  });

  it('caps the list size', () => {
    const roles = Array.from({ length: 50 }, (_, i) => `role ${i}`);
    expect(addStaffRoles(roles, 'extra')).toEqual({ ok: false, reason: 'too_many' });
  });

  it('compares lists element-wise', () => {
    expect(sameList(['a', 'b'], ['a', 'b'])).toBe(true);
    expect(sameList(['a', 'b'], ['b', 'a'])).toBe(false);
  });
});
