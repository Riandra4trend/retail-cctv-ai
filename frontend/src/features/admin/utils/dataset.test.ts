import { describe, expect, it } from 'vitest';
import type { Page } from '@/api/types';
import { collectDatasetIds, selectionState, setMany, toggleInSet } from './dataset';

function pager(pages: string[][]) {
  const calls: (string | null)[] = [];
  const fetchPage = async (cursor: string | null): Promise<Page<{ id: string }>> => {
    calls.push(cursor);
    const index = cursor === null ? 0 : Number(cursor);
    const items = (pages[index] ?? []).map((id) => ({ id }));
    return { items, next_cursor: index + 1 < pages.length ? String(index + 1) : null };
  };
  return { fetchPage, calls };
}

describe('collectDatasetIds', () => {
  it('walks every page', async () => {
    const { fetchPage, calls } = pager([['a', 'b'], ['c'], ['d']]);
    await expect(collectDatasetIds(fetchPage)).resolves.toEqual({ ids: ['a', 'b', 'c', 'd'], truncated: false });
    expect(calls).toEqual([null, '1', '2']);
  });

  it('stops at the export limit', async () => {
    const { fetchPage } = pager([['a', 'b'], ['c', 'd']]);
    await expect(collectDatasetIds(fetchPage, 3)).resolves.toEqual({ ids: ['a', 'b', 'c'], truncated: true });
  });

  it('is not truncated when exactly the limit matches', async () => {
    const { fetchPage } = pager([['a', 'b'], ['c']]);
    await expect(collectDatasetIds(fetchPage, 3)).resolves.toEqual({ ids: ['a', 'b', 'c'], truncated: false });
  });

  it('stops when the cursor does not advance', async () => {
    const fetchPage = async (): Promise<Page<{ id: string }>> => ({ items: [{ id: 'a' }], next_cursor: 'same' });
    await expect(collectDatasetIds(fetchPage)).resolves.toEqual({ ids: ['a'], truncated: false });
  });
});

describe('selection helpers', () => {
  it('toggles and sets many ids', () => {
    expect([...toggleInSet(new Set(['a']), 'b')].sort()).toEqual(['a', 'b']);
    expect([...toggleInSet(new Set(['a']), 'a')]).toEqual([]);
    expect([...setMany(new Set(['x']), ['a', 'b'], true)].sort()).toEqual(['a', 'b', 'x']);
    expect([...setMany(new Set(['a', 'b', 'x']), ['a', 'b'], false)]).toEqual(['x']);
  });

  it('summarizes the selection of the visible rows', () => {
    expect(selectionState(new Set(), [])).toBe('none');
    expect(selectionState(new Set(['a']), ['a', 'b'])).toBe('some');
    expect(selectionState(new Set(['a', 'b', 'z']), ['a', 'b'])).toBe('all');
    expect(selectionState(new Set(['z']), ['a', 'b'])).toBe('none');
  });
});
