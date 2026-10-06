/**
 * Zone editor state (pure reducer) and the view model that merges the cached zone list with
 * local drafts.
 *
 * A draft stays in state while its save is in flight (the shape is locked meanwhile) and is
 * dropped on success. The cached list is updated optimistically by the mutations, so other
 * views see the change at once; keeping the draft until the server answers avoids flicker
 * because React Query notifies observers on a later tick than reducer updates.
 */
import type { Zone } from '@/api/types';
import type { EditorMode } from '@/components/editor/ShapeEditor';
import type { Point } from '@/contracts';
import {
  diffZone,
  draftFromZone,
  isLocalId,
  LOCAL_ID_PREFIX,
  newDraft,
  validateDraft,
  type DraftIssues,
  type ZoneDiff,
  type ZoneDraft,
} from './zoneDraft';

export type PendingKind = 'create' | 'update' | 'delete';

export interface VersionPreview {
  zoneId: string;
  version: number;
  points: Point[];
}

export interface EditorState {
  selectedId: string | null;
  mode: EditorMode;
  /** Local edits keyed by shape id (saved zone id or local `new-<n>` id). */
  drafts: Record<string, ZoneDraft>;
  /** Last save error per shape id. */
  errors: Record<string, unknown>;
  pending: Record<string, PendingKind>;
  /** Local id -> saved zone id, so the selection survives the id swap after a create. */
  created: Record<string, string>;
  preview: VersionPreview | null;
  /** Id of the most recently drawn shape (its name field gets focus). */
  justDrawn: string | null;
  nextLocal: number;
}

export const initialEditorState: EditorState = {
  selectedId: null,
  mode: 'select',
  drafts: {},
  errors: {},
  pending: {},
  created: {},
  preview: null,
  justDrawn: null,
  nextLocal: 1,
};

export type EditorAction =
  | { type: 'select'; id: string | null }
  | { type: 'mode'; mode: EditorMode }
  /** `base` seeds the draft when the shape has none yet (a saved zone being edited). */
  | { type: 'edit'; id: string; base: ZoneDraft; patch: Partial<Omit<ZoneDraft, 'id' | 'zoneId'>> }
  | { type: 'drawn'; kind: 'polygon' | 'line'; points: Point[]; name: string }
  | { type: 'discard'; id: string }
  | { type: 'discardAll' }
  | { type: 'saveRequested'; id: string; kind: 'create' | 'update' }
  | { type: 'createSucceeded'; id: string; zoneId: string }
  | { type: 'updateSucceeded'; id: string }
  | { type: 'saveFailed'; id: string; error: unknown }
  | { type: 'deleteRequested'; id: string }
  | { type: 'deleteSettled'; id: string }
  | { type: 'preview'; preview: VersionPreview | null }
  /** After a template replaced the camera's zones: edits of the old zones no longer apply. */
  | { type: 'dropSavedDrafts' };

function omit<T>(record: Record<string, T>, key: string): Record<string, T> {
  if (!(key in record)) return record;
  const next = { ...record };
  delete next[key];
  return next;
}

export function localIdFor(n: number): string {
  return `${LOCAL_ID_PREFIX}${n}`;
}

export function editorReducer(state: EditorState, action: EditorAction): EditorState {
  switch (action.type) {
    case 'select':
      return {
        ...state,
        selectedId: action.id,
        preview: state.preview && state.preview.zoneId !== action.id ? null : state.preview,
      };
    case 'mode':
      return state.mode === action.mode ? state : { ...state, mode: action.mode };
    case 'edit': {
      if (state.pending[action.id]) return state;
      const current = state.drafts[action.id] ?? (action.base.id === action.id ? action.base : null);
      if (!current) return state;
      return {
        ...state,
        drafts: { ...state.drafts, [action.id]: { ...current, ...action.patch } },
        errors: omit(state.errors, action.id),
      };
    }
    case 'drawn': {
      const id = localIdFor(state.nextLocal);
      return {
        ...state,
        drafts: { ...state.drafts, [id]: newDraft(id, action.kind, action.points, action.name) },
        selectedId: id,
        mode: 'select',
        preview: null,
        justDrawn: id,
        nextLocal: state.nextLocal + 1,
      };
    }
    case 'discard': {
      const draft = state.drafts[action.id];
      if (!draft || state.pending[action.id]) return state;
      const removesShape = draft.zoneId === null;
      return {
        ...state,
        drafts: omit(state.drafts, action.id),
        errors: omit(state.errors, action.id),
        selectedId: removesShape && state.selectedId === action.id ? null : state.selectedId,
      };
    }
    case 'discardAll': {
      const drafts: Record<string, ZoneDraft> = {};
      for (const [id, draft] of Object.entries(state.drafts)) if (state.pending[id]) drafts[id] = draft;
      const selected = state.selectedId ? state.drafts[state.selectedId] : undefined;
      const selectionRemoved = Boolean(selected && selected.zoneId === null && !drafts[selected.id]);
      return { ...state, drafts, errors: {}, selectedId: selectionRemoved ? null : state.selectedId };
    }
    case 'saveRequested':
      return { ...state, pending: { ...state.pending, [action.id]: action.kind }, errors: omit(state.errors, action.id) };
    case 'createSucceeded':
      return {
        ...state,
        pending: omit(state.pending, action.id),
        drafts: omit(state.drafts, action.id),
        created: { ...state.created, [action.id]: action.zoneId },
      };
    case 'updateSucceeded':
      return { ...state, pending: omit(state.pending, action.id), drafts: omit(state.drafts, action.id) };
    case 'saveFailed':
      return { ...state, pending: omit(state.pending, action.id), errors: { ...state.errors, [action.id]: action.error } };
    case 'deleteRequested':
      return {
        ...state,
        pending: { ...state.pending, [action.id]: 'delete' },
        drafts: omit(state.drafts, action.id),
        errors: omit(state.errors, action.id),
        selectedId: state.selectedId === action.id ? null : state.selectedId,
        preview: state.preview?.zoneId === action.id ? null : state.preview,
      };
    case 'deleteSettled':
      return { ...state, pending: omit(state.pending, action.id) };
    case 'preview':
      return { ...state, preview: action.preview };
    case 'dropSavedDrafts': {
      const drafts: Record<string, ZoneDraft> = {};
      const errors: Record<string, unknown> = {};
      for (const [id, draft] of Object.entries(state.drafts)) {
        if (draft.zoneId === null || state.pending[id]) {
          drafts[id] = draft;
          if (id in state.errors) errors[id] = state.errors[id];
        }
      }
      const keepSelection = state.selectedId !== null && drafts[state.selectedId]?.zoneId === null;
      return { ...state, drafts, errors, selectedId: keepSelection ? state.selectedId : null, preview: null };
    }
    default:
      return state;
  }
}

// ------------------------------------------------------------------------------- view model

export interface ZoneItem {
  /** Shape id (zone id or local id). */
  id: string;
  /** Saved zone; `null` while the zone only exists locally (including an optimistic copy). */
  zone: Zone | null;
  /** Effective values: the local draft, or the saved zone. */
  draft: ZoneDraft;
  isNew: boolean;
  dirty: boolean;
  pending: PendingKind | null;
  issues: DraftIssues;
  /** Changes against the saved zone (saved zones with a draft only). */
  diff: ZoneDiff | null;
}

/**
 * Cached zones (optimistic entries included) overlaid with drafts, plus unsaved new shapes.
 * Zones being deleted are hidden; drafts of zones that no longer exist are ignored.
 */
export function buildZoneItems(zones: readonly Zone[] | undefined, state: EditorState): ZoneItem[] {
  const items: ZoneItem[] = [];
  const seen = new Set<string>();
  for (const zone of zones ?? []) {
    if (state.pending[zone.id] === 'delete' || seen.has(zone.id)) continue;
    seen.add(zone.id);
    const local = isLocalId(zone.id);
    const own = state.drafts[zone.id];
    const draft = own ?? draftFromZone(zone);
    const diff = !local && own ? diffZone(own, zone) : null;
    items.push({
      id: zone.id,
      zone: local ? null : zone,
      draft,
      isNew: local && !state.created[zone.id],
      dirty: local ? Boolean(own) : Boolean(diff?.changed),
      pending: state.pending[zone.id] ?? null,
      issues: validateDraft(draft),
      diff,
    });
  }
  for (const draft of Object.values(state.drafts)) {
    if (seen.has(draft.id) || draft.zoneId !== null) continue;
    items.push({
      id: draft.id,
      zone: null,
      draft,
      isNew: true,
      dirty: true,
      pending: state.pending[draft.id] ?? null,
      issues: validateDraft(draft),
      diff: null,
    });
  }
  return items;
}

/** The selected item, following a local id to the saved zone once a create completed. */
export function resolveSelection(items: readonly ZoneItem[], state: Pick<EditorState, 'selectedId' | 'created'>): ZoneItem | null {
  const id = state.selectedId;
  if (!id) return null;
  const direct = items.find((item) => item.id === id);
  if (direct) return direct;
  const alias = state.created[id];
  return alias ? (items.find((item) => item.id === alias) ?? null) : null;
}
