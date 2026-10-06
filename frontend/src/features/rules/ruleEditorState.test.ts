import { describe, expect, it } from 'vitest';
import type { RuleSpec, TimeWindow } from '@/contracts';
import { createDefaultRuleSpec, type RuleIssue } from '@/lib/ruleBuilder';
import { CATALOG, metricByKey } from '@/test/fixtures';
import {
  allowedZoneTypes,
  editorReducer,
  indexedIssues,
  isPositiveBool,
  nextActionChannel,
  prepareSpecForSave,
  readNlDraft,
  specFingerprint,
  specReducer,
  visibleIssues,
  windowKind,
} from './ruleEditorState';

const catalog = { metrics: CATALOG.metrics, flags: CATALOG.feature_flags };
const FULL_SCOPE: RuleSpec['scope'] = { store_ids: ['s1'], camera_ids: ['c1'], zone_ids: ['z1'], zone_types: ['work', 'queue'], roles: ['barista'] };
const WINDOW: TimeWindow = { days: [1, 2], start: '08:00', end: '17:00' };

function base(partial: Partial<RuleSpec> = {}): RuleSpec {
  return { ...createDefaultRuleSpec(), name: 'Phone', ...partial };
}

describe('saving', () => {
  it('sends windows only for custom schedules and drops non-spec fields', () => {
    const shift = prepareSpecForSave(base({ schedule: { mode: 'shift', windows: [WINDOW] } }), metricByKey('phone_use'));
    expect(shift.schedule).toEqual({ mode: 'shift', windows: [] });
    const custom = prepareSpecForSave(base({ schedule: { mode: 'custom', windows: [WINDOW] } }), metricByKey('phone_use'));
    expect(custom.schedule.windows).toHaveLength(1);
    const stored = { ...base(), id: 'r1', description_text: 'x' } as RuleSpec;
    const body = prepareSpecForSave(stored, metricByKey('phone_use'));
    expect('id' in body).toBe(false);
    expect('description_text' in body).toBe(false);
  });

  it('fingerprints ignore leftovers that are not saved but include the scope kind', () => {
    const metric = metricByKey('phone_use');
    const a = specFingerprint(base({ schedule: { mode: 'shift', windows: [] } }), metric, 'store');
    expect(specFingerprint(base({ schedule: { mode: 'shift', windows: [WINDOW] } }), metric, 'store')).toBe(a);
    expect(specFingerprint(base(), metric, 'org')).not.toBe(a);
  });
});

describe('condition', () => {
  it('reads true/false conditions as "detected" or "not detected"', () => {
    expect(isPositiveBool({ operator: '==', threshold: true })).toBe(true);
    expect(isPositiveBool({ operator: '!=', threshold: true })).toBe(false);
    expect(isPositiveBool({ operator: '==', threshold: false })).toBe(false);
    expect(isPositiveBool({ operator: '!=', threshold: false })).toBe(true);
    expect(specReducer(base({ operator: '!=' }), { type: 'boolChoice', positive: false })).toMatchObject({ operator: '==', threshold: false });
  });

  it('prunes scope filters the new subject ignores', () => {
    const spec = base({ scope: FULL_SCOPE });
    const store = specReducer(spec, { type: 'subject', subject: 'store', catalog });
    expect(store.subject).toBe('store');
    expect(store.scope).toEqual({ store_ids: ['s1'], camera_ids: [], zone_ids: [], zone_types: [], roles: [] });
    const customer = specReducer(spec, { type: 'subject', subject: 'customer', catalog });
    expect(customer.scope).toEqual({ ...FULL_SCOPE, roles: [] });
    expect(specReducer(spec, { type: 'subject', subject: 'employee', catalog })).toBe(spec);
  });

  it('limits zone types to the ones a zone metric supports', () => {
    const spec = base({ subject: 'zone', metric: 'occupancy_count', operator: '>', threshold: 10, scope: FULL_SCOPE });
    const next = specReducer(spec, { type: 'metric', metric: 'queue_length', catalog });
    expect(next.metric).toBe('queue_length');
    expect(next.scope.zone_types).toEqual(['queue']);
    expect(allowedZoneTypes(CATALOG.zone_types, 'zone', metricByKey('queue_length'))).toEqual(['queue']);
    expect(allowedZoneTypes(CATALOG.zone_types, 'employee', metricByKey('phone_use'))).toEqual(CATALOG.zone_types);
  });
});

describe('schedule windows', () => {
  it('starts custom schedules with a default window and keeps days sorted', () => {
    let spec = specReducer(base(), { type: 'scheduleMode', mode: 'custom' });
    expect(spec.schedule.windows).toEqual([{ days: [0, 1, 2, 3, 4, 5, 6], start: '08:00', end: '17:00' }]);
    spec = specReducer(spec, { type: 'toggleWindowDay', index: 0, day: 3 });
    spec = specReducer(spec, { type: 'toggleWindowDay', index: 0, day: 3 });
    expect(spec.schedule.windows[0]?.days).toEqual([0, 1, 2, 3, 4, 5, 6]);
    spec = specReducer(spec, { type: 'updateWindow', index: 0, patch: { start: '22:00', end: '06:00' } });
    expect(spec.schedule.windows[0]).toMatchObject({ start: '22:00', end: '06:00' });
    expect(specReducer(spec, { type: 'removeWindow', index: 0 }).schedule.windows).toEqual([]);
  });

  it('caps the number of windows', () => {
    const full = base({ schedule: { mode: 'custom', windows: Array.from({ length: 28 }, () => WINDOW) } });
    expect(specReducer(full, { type: 'addWindow' })).toBe(full);
  });

  it('classifies windows like the schedule contract', () => {
    expect(windowKind({ start: '08:00', end: '17:00' })).toBe('same_day');
    expect(windowKind({ start: '22:00', end: '06:00' })).toBe('overnight');
    expect(windowKind({ start: '00:00', end: '00:00' })).toBe('all_day');
    expect(windowKind({ start: '25:00', end: '06:00' })).toBe('invalid');
  });
});

describe('actions and scope kind', () => {
  it('adds the next unused channel and clears targets that no longer apply', () => {
    expect(nextActionChannel([{ channel: 'in_app', target: null, notify_on_resolve: false }], CATALOG.channels)).toBe('telegram');
    let spec = specReducer(base(), { type: 'addAction', channels: CATALOG.channels });
    expect(spec.actions.map((a) => a.channel)).toEqual(['in_app', 'telegram']);
    spec = specReducer(spec, { type: 'updateAction', index: 1, patch: { target: '-100123' } });
    spec = specReducer(spec, { type: 'updateAction', index: 1, patch: { channel: 'email' } });
    expect(spec.actions[1]).toMatchObject({ channel: 'email', target: null });
    spec = specReducer(spec, { type: 'removeAction', index: 0 });
    expect(spec.actions.map((a) => a.channel)).toEqual(['email']);
  });

  it('only org-wide rules keep a store list', () => {
    const state = { spec: base({ scope: FULL_SCOPE }), scopeKind: 'org' as const };
    expect(editorReducer(state, { type: 'scopeKind', kind: 'org' })).toBe(state);
    const store = editorReducer(state, { type: 'scopeKind', kind: 'store' });
    expect(store.scopeKind).toBe('store');
    expect(store.spec.scope.store_ids).toEqual([]);
    expect(store.spec.scope.camera_ids).toEqual(['c1']);
  });
});

describe('issues', () => {
  const issues: RuleIssue[] = [
    { field: 'name', code: 'required' },
    { field: 'schedule', code: 'window_days', params: { index: 2 } },
    { field: 'actions', code: 'target', params: { index: 1 } },
  ];

  it('hides the pristine name error and maps 1-based indexes', () => {
    expect(visibleIssues(issues, false).map((i) => i.field)).toEqual(['schedule', 'actions']);
    expect(visibleIssues(issues, true)).toHaveLength(3);
    expect(indexedIssues(issues, 'schedule', 1).map((i) => i.code)).toEqual(['window_days']);
    expect(indexedIssues(issues, 'actions', 1)).toEqual([]);
  });
});

describe('natural-language drafts from router state', () => {
  const rule = base({ name: 'Queue' });

  it('accepts a well-formed draft and drops invalid warnings', () => {
    const draft = readNlDraft({ nlDraft: { id: 'd1', text: 'antrean > 5', storeId: 's1', response: { rule, description: null, source: 'gemini', warnings: ['w', 3] } } });
    expect(draft).toMatchObject({ id: 'd1', storeId: 's1', response: { source: 'gemini', warnings: ['w'], description: null } });
  });

  it('rejects anything else', () => {
    expect(readNlDraft(null)).toBeNull();
    expect(readNlDraft({ nlDraft: { id: 'd1', text: 't', storeId: 's1', response: { rule, source: 'other' } } })).toBeNull();
    expect(readNlDraft({ nlDraft: { id: 1, text: 't', storeId: 's1', response: { rule, source: 'fallback' } } })).toBeNull();
  });
});
