import { describe, expect, it } from 'vitest';
import type { Zone } from '@/api/types';
import type { Point } from '@/contracts';
import { buildZoneItems, editorReducer, initialEditorState, resolveSelection, type EditorState } from './editorState';
import { buildZoneCreate, diffZone, draftFromZone, isDraftDirty, newDraft, validateDraft, withZoneType } from './zoneDraft';

const SQUARE: Point[] = [
  [0.1, 0.1],
  [0.5, 0.1],
  [0.5, 0.5],
  [0.1, 0.5],
];

function zone(partial: Partial<Zone> = {}): Zone {
  return {
    id: 'z1',
    store_id: 's1',
    camera_id: 'c1',
    name: 'Bar',
    type: 'work',
    version: 1,
    points: SQUARE.map((p): [number, number] => [p[0], p[1]]),
    in_side: 'right',
    counting_group: null,
    capacity: null,
    role: 'barista',
    is_table: false,
    seats: null,
    phone_exempt: false,
    color: '#10B981',
    floor_points: null,
    area_m2: null,
    active: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...partial,
  };
}

describe('zone drafts -> API payloads', () => {
  it('builds a work zone (role kept, seating fields omitted, name trimmed)', () => {
    const draft = { ...newDraft('new-1', 'polygon', SQUARE, ' Bar '), role: ' Barista ', capacity: '4' };
    expect(buildZoneCreate(draft, 'cam')).toEqual({
      camera_id: 'cam',
      name: 'Bar',
      type: 'work',
      points: SQUARE,
      color: '#10b981',
      capacity: 4,
      role: 'barista',
      phone_exempt: false,
    });
  });

  it('builds an entrance line with in-side and counting group only', () => {
    const line: Point[] = [
      [0.2, 0.8],
      [0.8, 0.8],
    ];
    const draft = { ...newDraft('new-2', 'line', line, 'Door'), inSide: 'left' as const, countingGroup: ' main ', capacity: '9', role: 'x' };
    expect(buildZoneCreate(draft, 'cam')).toEqual({
      camera_id: 'cam',
      name: 'Door',
      type: 'entrance_line',
      points: line,
      color: '#0ea5e9',
      in_side: 'left',
      counting_group: 'main',
    });
  });

  it('keeps table fields for seating and always exempts break rooms from phone rules', () => {
    const seating = withZoneType(newDraft('new-3', 'polygon', SQUARE, 'Tables'), 'seating');
    const body = buildZoneCreate({ ...seating, isTable: true, seats: '4', role: 'barista' }, 'cam');
    expect(body).toMatchObject({ type: 'seating', is_table: true, seats: 4, color: '#8b5cf6' });
    expect(body.role).toBeUndefined();
    const breakRoom = withZoneType(newDraft('new-4', 'polygon', SQUARE, 'Back'), 'break_room');
    expect(breakRoom.phoneExempt).toBe(true);
    expect(buildZoneCreate({ ...breakRoom, phoneExempt: false }, 'cam').phone_exempt).toBe(true);
    expect(withZoneType(breakRoom, 'work').phoneExempt).toBe(false);
  });

  it('changes types without mixing lines and areas, keeping custom colours and typed names', () => {
    const line = newDraft('new-5', 'line', SQUARE.slice(0, 2), 'Line 1');
    expect(withZoneType(line, 'work')).toBe(line);
    const custom = { ...newDraft('new-6', 'polygon', SQUARE, 'Zone 1'), color: '#123456', role: 'barista' };
    expect(withZoneType(custom, 'queue', (type) => `auto ${type}`)).toMatchObject({ type: 'queue', color: '#123456', role: '', name: 'auto queue' });
    expect(withZoneType({ ...custom, autoName: false }, 'counter', (type) => `auto ${type}`)).toMatchObject({ name: 'Zone 1', role: 'barista' });
  });

  it('validates like the backend', () => {
    const ok = newDraft('new-7', 'polygon', SQUARE, 'Ok');
    expect(validateDraft(ok)).toEqual({});
    const issues = validateDraft({ ...ok, name: '  ', capacity: '0', color: 'red', points: SQUARE.slice(0, 2) });
    expect(issues).toMatchObject({ name: 'required', capacity: 'range', color: 'invalid' });
    expect(issues.geometry?.code).toBe('too_few_points');
    expect(validateDraft({ ...ok, name: 'x'.repeat(201) }).name).toBe('tooLong');
    expect(validateDraft({ ...ok, capacity: '2.5' }).capacity).toBe('range');
    // Seats only matter for seating areas.
    expect(validateDraft({ ...ok, seats: '0' }).seats).toBeUndefined();
    expect(validateDraft({ ...withZoneType(ok, 'seating'), seats: '101' }).seats).toBe('range');
  });

  it('diffs only changed fields and flags geometry changes as a new version', () => {
    const saved = zone();
    const draft = draftFromZone(saved);
    expect(diffZone(draft, saved)).toEqual({ body: {}, createsVersion: false, changed: false });
    expect(isDraftDirty(draft, saved)).toBe(false);
    expect(isDraftDirty(draft, null)).toBe(true);
    // Sub-precision jitter (the backend stores 6 decimals) is not a change.
    expect(diffZone({ ...draft, points: draft.points.map((p): Point => [p[0] + 1e-8, p[1]]) }, saved).changed).toBe(false);
    expect(diffZone({ ...draft, name: 'Bar 2', capacity: '5' }, saved)).toEqual({
      body: { name: 'Bar 2', capacity: 5 },
      createsVersion: false,
      changed: true,
    });
    const triangle: Point[] = [
      [0.2, 0.2],
      [0.6, 0.2],
      [0.6, 0.6],
    ];
    const moved = diffZone({ ...draft, points: triangle }, saved);
    expect(moved).toMatchObject({ body: { points: triangle }, createsVersion: true });
    expect(diffZone({ ...draft, role: '' }, saved).body).toEqual({ role: null });
  });
});

describe('zone editor reducer and view model', () => {
  const draw = (state: EditorState) => editorReducer(state, { type: 'drawn', kind: 'polygon', points: SQUARE, name: 'Zone 1' });

  it('selects a freshly drawn shape under a new local id', () => {
    const s = draw(initialEditorState);
    expect(s).toMatchObject({ selectedId: 'new-1', justDrawn: 'new-1', nextLocal: 2, mode: 'select' });
    expect(s.drafts['new-1']?.type).toBe('work');
    expect(draw(s).selectedId).toBe('new-2');
  });

  it('seeds edits of saved zones from the server copy and locks shapes while saving', () => {
    const base = draftFromZone(zone());
    let s = editorReducer(initialEditorState, { type: 'edit', id: 'z1', base, patch: { name: 'Bar 2' } });
    expect(s.drafts.z1?.name).toBe('Bar 2');
    s = editorReducer(s, { type: 'saveRequested', id: 'z1', kind: 'update' });
    expect(editorReducer(s, { type: 'edit', id: 'z1', base, patch: { name: 'X' } })).toBe(s);
    s = editorReducer(s, { type: 'updateSucceeded', id: 'z1' });
    expect(s.drafts.z1).toBeUndefined();
    expect(s.pending.z1).toBeUndefined();
  });

  it('follows a created zone from its local id to the saved id', () => {
    let s = draw(initialEditorState);
    s = editorReducer(s, { type: 'saveRequested', id: 'new-1', kind: 'create' });
    s = editorReducer(s, { type: 'createSucceeded', id: 'new-1', zoneId: 'z9' });
    const items = buildZoneItems([zone({ id: 'z9', name: 'Zone 1' })], s);
    expect(items.map((i) => i.id)).toEqual(['z9']);
    expect(resolveSelection(items, s)?.id).toBe('z9');
  });

  it('keeps the save error until the next edit', () => {
    let s = draw(initialEditorState);
    s = editorReducer(s, { type: 'saveRequested', id: 'new-1', kind: 'create' });
    s = editorReducer(s, { type: 'saveFailed', id: 'new-1', error: new Error('boom') });
    expect(s.errors['new-1']).toBeInstanceOf(Error);
    expect(s.pending['new-1']).toBeUndefined();
    const base = s.drafts['new-1'];
    expect(base).toBeDefined();
    if (!base) return;
    s = editorReducer(s, { type: 'edit', id: 'new-1', base, patch: { name: 'Renamed' } });
    expect(s.errors['new-1']).toBeUndefined();
    expect(s.drafts['new-1']?.name).toBe('Renamed');
  });

  it('discards unsaved work but keeps drafts that are being saved', () => {
    let s = draw(draw(initialEditorState));
    s = editorReducer(s, { type: 'saveRequested', id: 'new-1', kind: 'create' });
    s = editorReducer(s, { type: 'discardAll' });
    expect(Object.keys(s.drafts)).toEqual(['new-1']);
    expect(s.selectedId).toBeNull();
  });

  it('hides zones being deleted and drops edits of zones replaced by a template', () => {
    const saved = zone();
    const zones = [saved, zone({ id: 'z2', name: 'Queue', type: 'queue', role: null })];
    let s = editorReducer(initialEditorState, { type: 'select', id: 'z2' });
    s = editorReducer(s, { type: 'deleteRequested', id: 'z2' });
    expect(s.selectedId).toBeNull();
    expect(buildZoneItems(zones, s).map((i) => i.id)).toEqual(['z1']);
    s = editorReducer(s, { type: 'deleteSettled', id: 'z2' });
    s = editorReducer(s, { type: 'edit', id: 'z1', base: draftFromZone(saved), patch: { name: 'Edited' } });
    s = draw(s);
    s = editorReducer(s, { type: 'dropSavedDrafts' });
    expect(Object.keys(s.drafts)).toEqual(['new-1']);
    expect(s.selectedId).toBe('new-1');
  });

  it('marks edited saved zones dirty with their diff and lists unsaved shapes last', () => {
    const saved = zone();
    let s = editorReducer(initialEditorState, { type: 'edit', id: 'z1', base: draftFromZone(saved), patch: { capacity: '3' } });
    s = draw(s);
    const [first, second] = buildZoneItems([saved], s);
    expect(first).toMatchObject({ id: 'z1', isNew: false, dirty: true, pending: null });
    expect(first?.diff?.body).toEqual({ capacity: 3 });
    expect(second).toMatchObject({ id: 'new-1', isNew: true, dirty: true, zone: null });
  });
});
