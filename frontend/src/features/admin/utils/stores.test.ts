import { describe, expect, it } from 'vitest';
import type { Store } from '@/api/types';
import { newWindowDraft } from './openingHours';
import { buildStoreCreate, buildStoreUpdate, newStoreDraft, parseCapacity, storeIssuesEmpty, storeToDraft, validateStoreDraft } from './stores';

const STORE: Store = {
  id: 's1',
  org_id: 'o1',
  region_id: 'r1',
  name: 'Kemang',
  code: 'JKT-KMG',
  address: null,
  timezone: 'Asia/Jakarta',
  opening_hours: [{ days: [0, 1, 2, 3, 4], start: '07:00:00', end: '22:00' }],
  capacity: 60,
  occupancy_mode: 'hybrid',
  day_reset_time: '04:00:00',
  staff_roles: [],
  edge_status: 'online',
  camera_count: 4,
  created_at: '2026-01-01T00:00:00Z',
};

describe('validateStoreDraft', () => {
  it('accepts a complete draft', () => {
    expect(storeIssuesEmpty(validateStoreDraft(storeToDraft(STORE)))).toBe(true);
  });

  it('validates required fields, code pattern, timezone and capacity', () => {
    const issues = validateStoreDraft({ ...newStoreDraft('Mars/Base'), code: '-bad code', capacity: '0', day_reset_time: '' });
    expect(issues).toMatchObject({ name: 'required', code: 'pattern', timezone: 'invalid', capacity: 'range', day_reset_time: 'invalid' });
    expect(validateStoreDraft({ ...storeToDraft(STORE), capacity: '12.5' }).capacity).toBe('integer');
    expect(validateStoreDraft({ ...storeToDraft(STORE), capacity: '' }).capacity).toBeUndefined();
  });

  it('requires a region for region-scoped creators', () => {
    expect(validateStoreDraft({ ...storeToDraft(STORE), region_id: '' }, { regionRequired: true }).region_id).toBe('required');
  });

  it('reports opening-hours issues per window', () => {
    const issues = validateStoreDraft({ ...storeToDraft(STORE), opening_hours: [newWindowDraft(), newWindowDraft({ days: [] })] });
    expect(issues.opening_hours).toEqual([[], ['no_days']]);
  });
});

describe('payloads', () => {
  it('parses capacity', () => {
    expect(parseCapacity('')).toBeNull();
    expect(parseCapacity(' 40 ')).toBe(40);
    expect(parseCapacity('4e2')).toBeNaN();
  });

  it('builds the create body with nulls for empty optional fields', () => {
    const body = buildStoreCreate({ ...newStoreDraft('asia/makassar'), name: ' Senopati ', code: ' JKT-SNP ' });
    expect(body).toEqual({
      name: 'Senopati',
      code: 'JKT-SNP',
      region_id: null,
      address: null,
      timezone: 'Asia/Makassar',
      opening_hours: [],
      capacity: null,
      occupancy_mode: 'hybrid',
      day_reset_time: '04:00',
      staff_roles: [],
    });
  });

  it('builds an update with changed fields only', () => {
    expect(buildStoreUpdate(STORE, storeToDraft(STORE))).toBeNull();
    const draft = { ...storeToDraft(STORE), region_id: '' as const, capacity: '', staff_roles: ['barista'], address: ' Jl. Kemang 1 ' };
    expect(buildStoreUpdate(STORE, draft)).toEqual({ region_id: null, capacity: null, staff_roles: ['barista'], address: 'Jl. Kemang 1' });
  });

  it('detects opening-hours changes', () => {
    const draft = storeToDraft(STORE);
    draft.opening_hours = [];
    expect(buildStoreUpdate(STORE, draft)).toEqual({ opening_hours: [] });
  });
});
