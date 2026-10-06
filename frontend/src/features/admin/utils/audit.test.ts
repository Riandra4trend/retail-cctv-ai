import { describe, expect, it } from 'vitest';
import { AUDIT_ACTIONS, auditActionKey, auditResourcePath, buildAuditFilters, isUuid, mergeActions, parseActionList, prettyJson } from './audit';

const BASE = { userId: '', actions: [], otherActions: '', resourceType: '', storeId: '', from: '2026-10-01T00:00:00.000Z', to: '2026-10-08T00:00:00.000Z' };

describe('audit actions', () => {
  it('includes every action the task requires', () => {
    for (const a of [
      'rule.create',
      'rule.update',
      'rule.delete',
      'clip.view',
      'snapshot.view',
      'snapshot.live',
      'clip.export',
      'live.view',
      'dataset.export',
      'user.create',
      'user.update',
      'retention.update',
      'org.update',
    ]) {
      expect(AUDIT_ACTIONS).toContain(a);
    }
    expect(new Set(AUDIT_ACTIONS).size).toBe(AUDIT_ACTIONS.length);
  });

  it('builds translation key segments', () => {
    expect(auditActionKey('edge_device.rotate_token')).toBe('edge_device_rotate_token');
    expect(auditActionKey('clip.view')).toBe('clip_view');
  });

  it('parses and merges free-text actions', () => {
    expect(parseActionList(' zone.create, zone.delete;zone.create  custom ')).toEqual(['zone.create', 'zone.delete', 'custom']);
    expect(mergeActions(['clip.view'], 'clip.view, live.view')).toEqual(['clip.view', 'live.view']);
  });
});

describe('buildAuditFilters', () => {
  it('always sends the range', () => {
    expect(buildAuditFilters(BASE)).toEqual({ from: BASE.from, to: BASE.to });
  });

  it('adds user, actions, resource type and store', () => {
    expect(
      buildAuditFilters({
        ...BASE,
        userId: ' 0b6c3f8e-2a51-4d7c-9f1e-1234567890ab ',
        actions: ['clip.view'],
        otherActions: 'store.delete',
        resourceType: ' event ',
        storeId: 's1',
      }),
    ).toEqual({
      from: BASE.from,
      to: BASE.to,
      user_id: '0b6c3f8e-2a51-4d7c-9f1e-1234567890ab',
      action: ['clip.view', 'store.delete'],
      resource_type: 'event',
      store_id: 's1',
    });
  });

  it('ignores an incomplete user id', () => {
    expect(isUuid('0b6c3f8e')).toBe(false);
    expect(buildAuditFilters({ ...BASE, userId: '0b6c3f8e' }).user_id).toBeUndefined();
  });
});

describe('helpers', () => {
  it('pretty-prints JSON', () => {
    expect(prettyJson({ a: 1 })).toBe('{\n  "a": 1\n}');
    expect(prettyJson(null)).toBe('{}');
  });

  it('links audited resources that have a page', () => {
    expect(auditResourcePath('event', 'e 1')).toBe('/events/e%201');
    expect(auditResourcePath('rule', 'r1')).toBe('/rules/r1');
    expect(auditResourcePath('camera', 'c1')).toBe('/cameras/c1');
    expect(auditResourcePath('user', 'u1')).toBeNull();
    expect(auditResourcePath('event', null)).toBeNull();
  });
});
