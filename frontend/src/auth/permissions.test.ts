import { describe, expect, it } from 'vitest';
import { createCan, hasAnyPermission, storesWith } from './permissions';

const stores = [
  { id: 'kemang', name: 'Kemang', code: 'KMG', region_id: null, timezone: 'Asia/Jakarta' },
  { id: 'senopati', name: 'Senopati', code: 'SNP', region_id: null, timezone: 'Asia/Jakarta' },
];

describe('createCan', () => {
  it('grants org-level permissions everywhere', () => {
    const can = createCan({ org_permissions: ['users.manage'], store_permissions: {} });
    expect(can('users.manage')).toBe(true);
    expect(can('users.manage', 'kemang')).toBe(true);
    expect(can('live.view')).toBe(false);
  });

  it('checks store permissions per store', () => {
    const can = createCan({ org_permissions: [], store_permissions: { kemang: ['live.view', 'events.view'] } });
    expect(can('live.view', 'kemang')).toBe(true);
    expect(can('live.view', 'senopati')).toBe(false);
    expect(can('live.view')).toBe(true); // any store
    expect(can('rules.manage')).toBe(false);
  });
});

describe('hasAnyPermission / storesWith', () => {
  it('detects users without access', () => {
    expect(hasAnyPermission({ org_permissions: [], store_permissions: {} })).toBe(false);
    expect(hasAnyPermission({ org_permissions: [], store_permissions: { kemang: [] } })).toBe(false);
    expect(hasAnyPermission({ org_permissions: [], store_permissions: { kemang: ['events.view'] } })).toBe(true);
  });

  it('lists stores with a permission', () => {
    expect(storesWith({ org_permissions: ['events.view'], store_permissions: {}, stores }, 'events.view')).toEqual(['kemang', 'senopati']);
    expect(storesWith({ org_permissions: [], store_permissions: { senopati: ['events.view'] }, stores }, 'events.view')).toEqual(['senopati']);
  });
});
