import { describe, expect, it } from 'vitest';
import type { Event, EventFilters } from '@/api/types';
import {
  EMPTY_SEARCH,
  eventMatchesFilters,
  flattenEventPages,
  hasActiveFilters,
  insertEventIntoPages,
  isValidLocalDate,
  parseEventSearch,
  resolveStoreIds,
  toApiFilters,
  toSearchString,
  type EventPages,
  type EventSearchState,
} from './eventFilters';

function event(partial: Partial<Event> = {}): Event {
  return {
    id: 'e1',
    store_id: 's1',
    store_name: 'Kemang',
    camera_id: 'c1',
    camera_name: 'Bar cam',
    zone_id: 'z1',
    zone_name: 'Bar',
    zone_version: 1,
    rule_id: 'r1',
    rule_name: 'Phone',
    type: 'phone_use',
    title: 'Phone use at the bar',
    severity: 'medium',
    status: 'new',
    subject: 'employee',
    subject_role: 'employee',
    track_id: 't1',
    person_id: null,
    started_at: '2026-10-05T03:00:00Z',
    triggered_at: '2026-10-05T03:03:00Z',
    ended_at: null,
    duration_seconds: null,
    confidence: 0.9,
    value: true,
    threshold: true,
    peak_value: null,
    bbox: null,
    clip_status: 'pending',
    snapshot_status: 'ready',
    attributes: {},
    received_at: '2026-10-05T03:03:01Z',
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    false_positive_reason: null,
    comment_count: 0,
    ...partial,
  };
}

function pages(...lists: Array<[Event[], string | null]>): EventPages {
  return { pages: lists.map(([items, next_cursor]) => ({ items, next_cursor })), pageParams: lists.map((_, i) => i) };
}

describe('URL state', () => {
  it('round-trips through the query string and omits defaults', () => {
    const state: EventSearchState = {
      stores: ['s2', 's1'],
      types: ['phone_use'],
      severities: ['high'],
      statuses: ['new', 'acknowledged'],
      range: { preset: 'custom', fromDate: '2026-10-01', toDate: '2026-10-05' },
      cameraId: 'c1',
      zoneId: null,
      q: 'bar',
    };
    const qs = toSearchString(state);
    expect(qs).toBe('?stores=s2,s1&type=phone_use&severity=high&status=new,acknowledged&from=2026-10-01&to=2026-10-05&camera=c1&q=bar');
    expect(parseEventSearch(new URLSearchParams(qs))).toEqual(state);
    expect(toSearchString(EMPTY_SEARCH)).toBe('');
    expect(hasActiveFilters(EMPTY_SEARCH)).toBe(false);
    expect(hasActiveFilters({ ...EMPTY_SEARCH, range: { preset: 'today' } })).toBe(true);
  });

  it('sanitises hand-edited links', () => {
    const parsed = parseEventSearch(new URLSearchParams('stores=all,s1&severity=high,bogus&status=new,new&from=2026-02-31&to=2026-03-01&range=last_30d&q=%20x%20'));
    expect(parsed).toMatchObject({ stores: 'all', severities: ['high'], statuses: ['new'], range: { preset: 'last_30d' }, q: 'x' });
    expect(parseEventSearch(new URLSearchParams('from=2026-10-05&to=2026-10-01')).range).toEqual({ preset: 'custom', fromDate: '2026-10-01', toDate: '2026-10-05' });
    // Longer than the API's 400-day limit, or an unknown preset: the default range.
    expect(parseEventSearch(new URLSearchParams('from=2024-01-01&to=2026-01-01')).range).toEqual({ preset: 'last_7d' });
    expect(parseEventSearch(new URLSearchParams('range=custom')).range).toEqual({ preset: 'last_7d' });
    expect(isValidLocalDate('2026-02-29')).toBe(false);
    expect(isValidLocalDate('2028-02-29')).toBe(true);
  });
});

describe('API filters', () => {
  const range = { from: '2026-10-01T00:00:00Z', to: '2026-10-02T00:00:00Z' };

  it('limits explicit stores to permitted ones and falls back to the top-bar store', () => {
    expect(resolveStoreIds('all', ['s1', 's2'], 's1')).toEqual(['s1', 's2']);
    expect(resolveStoreIds(['s2', 'x'], ['s1', 's2'], 's1')).toEqual(['s2']);
    expect(resolveStoreIds(['x'], ['s1', 's2'], 's1')).toEqual(['s1']);
    expect(resolveStoreIds(null, ['s1', 's2'], 'x')).toEqual(['s1', 's2']);
  });

  it('sorts list values and applies camera/zone only for a single store', () => {
    const state: EventSearchState = { ...EMPTY_SEARCH, statuses: ['new', 'acknowledged'], cameraId: 'c1', q: ' bar ' };
    expect(toApiFilters(state, ['s2', 's1'], range)).toEqual({ store_ids: ['s1', 's2'], from: range.from, to: range.to, status: ['acknowledged', 'new'], q: 'bar' });
    expect(toApiFilters(state, ['s1'], range).camera_id).toBe('c1');
  });

  it('matches realtime events like the server filters', () => {
    const filters: EventFilters = { store_ids: ['s1'], from: '2026-10-05T00:00:00Z', to: '2026-10-06T00:00:00Z', status: ['new'], q: 'BAR' };
    expect(eventMatchesFilters(event(), filters)).toBe(true);
    expect(eventMatchesFilters(event({ store_id: 's2' }), filters)).toBe(false);
    expect(eventMatchesFilters(event({ status: 'resolved' }), filters)).toBe(false);
    expect(eventMatchesFilters(event({ triggered_at: '2026-10-06T00:00:00Z' }), filters)).toBe(false);
    expect(eventMatchesFilters(event({ title: 'Queue', zone_name: null, camera_name: 'Door' }), filters)).toBe(false);
  });
});

describe('realtime inserts into loaded pages', () => {
  const a = event({ id: 'a', triggered_at: '2026-10-05T05:00:00Z' });
  const b = event({ id: 'b', triggered_at: '2026-10-05T03:00:00Z' });
  const c = event({ id: 'c', triggered_at: '2026-10-05T01:00:00Z' });
  const old = event({ id: 'o', triggered_at: '2026-10-04T00:00:00Z' });
  const ids = (data: EventPages | undefined) => flattenEventPages(data).map((e) => e.id);

  it('inserts by trigger time and ignores duplicates', () => {
    const data = pages([[a, b], 'cursor'], [[c], null]);
    expect(ids(insertEventIntoPages(data, event({ id: 'm', triggered_at: '2026-10-05T04:00:00Z' })))).toEqual(['a', 'm', 'b', 'c']);
    expect(insertEventIntoPages(data, a)).toBe(data);
    expect(ids(insertEventIntoPages(data, old))).toEqual(['a', 'b', 'c', 'o']);
    expect(insertEventIntoPages(undefined, a)).toBeUndefined();
  });

  it('leaves older events to "load more" while the server has more pages', () => {
    const partial = pages([[a, b], 'cursor']);
    expect(insertEventIntoPages(partial, old)).toBe(partial);
  });

  it('drops duplicates when flattening shifted pages', () => {
    expect(ids(pages([[a, b], 'x'], [[b, c], null]))).toEqual(['a', 'b', 'c']);
  });
});
