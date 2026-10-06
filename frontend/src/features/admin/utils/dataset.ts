/** Dataset review & export (CV-FR-85, docs/api.md §11). */
import type { Page } from '@/api/types';

/** `POST /dataset/export` accepts at most 5000 item ids. */
export const DATASET_EXPORT_MAX = 5000;
export const DATASET_EXPORT_PAGE_SIZE = 200;
export const DATASET_FORMATS = ['cvat_video', 'coco'] as const;
export type DatasetFormat = (typeof DATASET_FORMATS)[number];

/**
 * Walks every page of a filtered listing and returns the item ids (the export endpoint has no
 * filter parameters, so "export all filtered" sends explicit ids). `truncated` is set when more
 * than `max` items match.
 */
export async function collectDatasetIds(
  fetchPage: (cursor: string | null) => Promise<Page<{ id: string }>>,
  max: number = DATASET_EXPORT_MAX,
): Promise<{ ids: string[]; truncated: boolean }> {
  const ids: string[] = [];
  const seen = new Set<string>();
  let cursor: string | null = null;
  // Upper bound on pages so a misbehaving cursor can never loop forever.
  for (let page = 0; page < 1000; page += 1) {
    const result: Page<{ id: string }> = await fetchPage(cursor);
    for (const item of result.items) {
      if (seen.has(item.id)) continue;
      if (ids.length >= max) return { ids, truncated: true };
      seen.add(item.id);
      ids.push(item.id);
    }
    if (!result.next_cursor || result.next_cursor === cursor) return { ids, truncated: false };
    cursor = result.next_cursor;
  }
  return { ids, truncated: true };
}

export function toggleInSet(selected: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(selected);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

export function setMany(selected: ReadonlySet<string>, ids: readonly string[], on: boolean): Set<string> {
  const next = new Set(selected);
  for (const id of ids) {
    if (on) next.add(id);
    else next.delete(id);
  }
  return next;
}

export type SelectionState = 'none' | 'some' | 'all';

export function selectionState(selected: ReadonlySet<string>, visible: readonly string[]): SelectionState {
  if (visible.length === 0) return 'none';
  const count = visible.filter((id) => selected.has(id)).length;
  if (count === 0) return 'none';
  return count === visible.length ? 'all' : 'some';
}
