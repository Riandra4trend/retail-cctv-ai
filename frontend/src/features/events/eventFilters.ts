/**
 * Event list filters (CV-FR-97): URL search params <-> filter state, the `/events` API filters,
 * and the client-side matching used to insert realtime events into a loaded list.
 */
import type { InfiniteData } from '@tanstack/react-query';
import type { Event, EventFilters, Page, UUID } from '@/api/types';
import { EVENT_STATUSES, SEVERITIES, type EventStatus, type Severity } from '@/contracts';
import { localDatesToRange, presetRange, rangeToLocalDates, RANGE_PRESETS, type DateRange, type RangePreset } from '@/lib/dateRange';
import { diffDays, isLocalDate } from '@/lib/time';

export type EventPages = InfiniteData<Page<Event>, unknown>;

/** `stores=all` selects every store the user may view events for. */
export const ALL_STORES = 'all';
export const DEFAULT_RANGE_PRESET = 'last_7d' satisfies RangePreset;
/** API maximum span for time ranges (docs/api.md §0). */
const MAX_RANGE_DAYS = 400;
const MAX_QUERY_LENGTH = 200;

export type FixedPreset = Exclude<RangePreset, 'custom'>;
export type RangeState = { preset: FixedPreset } | { preset: 'custom'; fromDate: string; toDate: string };

export interface EventSearchState {
  /** `null` = default (the top-bar store), `'all'` = every permitted store, else explicit ids. */
  stores: UUID[] | typeof ALL_STORES | null;
  types: string[];
  severities: Severity[];
  statuses: EventStatus[];
  range: RangeState;
  /** Only applied when exactly one store is selected. */
  cameraId: UUID | null;
  /** Only applied when exactly one store is selected. */
  zoneId: UUID | null;
  q: string;
}

export const EMPTY_SEARCH: EventSearchState = {
  stores: null,
  types: [],
  severities: [],
  statuses: [],
  range: { preset: DEFAULT_RANGE_PRESET },
  cameraId: null,
  zoneId: null,
  q: '',
};

const isSeverity = (v: string): v is Severity => (SEVERITIES as readonly string[]).includes(v);
const isStatus = (v: string): v is EventStatus => (EVENT_STATUSES as readonly string[]).includes(v);
const isFixedPreset = (v: string): v is FixedPreset => v !== 'custom' && (RANGE_PRESETS as readonly string[]).includes(v);

/** A real calendar date in `YYYY-MM-DD` form (rejects e.g. `2026-02-31`). */
export function isValidLocalDate(value: string): boolean {
  if (!isLocalDate(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value;
}

function csv(value: string | null): string[] {
  if (!value) return [];
  return [...new Set(value.split(',').map((s) => s.trim()).filter(Boolean))];
}

export function parseEventSearch(params: URLSearchParams): EventSearchState {
  let stores: EventSearchState['stores'] = null;
  const storeList = csv(params.get('stores'));
  if (storeList.includes(ALL_STORES)) stores = ALL_STORES;
  else if (storeList.length > 0) stores = storeList;

  let range: RangeState = { preset: DEFAULT_RANGE_PRESET };
  const from = params.get('from');
  const to = params.get('to');
  const preset = params.get('range');
  if (from && to && isValidLocalDate(from) && isValidLocalDate(to)) {
    const [a, b] = from <= to ? [from, to] : [to, from];
    if (diffDays(a, b) + 1 <= MAX_RANGE_DAYS) range = { preset: 'custom', fromDate: a, toDate: b };
  } else if (preset && isFixedPreset(preset)) {
    range = { preset };
  }

  return {
    stores,
    types: csv(params.get('type')),
    severities: csv(params.get('severity')).filter(isSeverity),
    statuses: csv(params.get('status')).filter(isStatus),
    range,
    cameraId: params.get('camera')?.trim() || null,
    zoneId: params.get('zone')?.trim() || null,
    q: (params.get('q') ?? '').trim().slice(0, MAX_QUERY_LENGTH),
  };
}

/** Commas stay readable in shared links (`status=new,acknowledged`). */
const enc = (value: string) => encodeURIComponent(value).replace(/%2C/gi, ',');

/** Query string (with leading `?`, or `''`) for a filter state; defaults are omitted. */
export function toSearchString(state: EventSearchState): string {
  const parts: [string, string][] = [];
  if (state.stores === ALL_STORES) parts.push(['stores', ALL_STORES]);
  else if (state.stores && state.stores.length > 0) parts.push(['stores', state.stores.join(',')]);
  if (state.types.length) parts.push(['type', state.types.join(',')]);
  if (state.severities.length) parts.push(['severity', state.severities.join(',')]);
  if (state.statuses.length) parts.push(['status', state.statuses.join(',')]);
  if (state.range.preset === 'custom') {
    parts.push(['from', state.range.fromDate], ['to', state.range.toDate]);
  } else if (state.range.preset !== DEFAULT_RANGE_PRESET) {
    parts.push(['range', state.range.preset]);
  }
  if (state.cameraId) parts.push(['camera', state.cameraId]);
  if (state.zoneId) parts.push(['zone', state.zoneId]);
  const q = state.q.trim();
  if (q) parts.push(['q', q]);
  return parts.length ? `?${parts.map(([k, v]) => `${k}=${enc(v)}`).join('&')}` : '';
}

/** True when anything differs from the defaults (enables "Clear filters"). */
export function hasActiveFilters(state: EventSearchState): boolean {
  return toSearchString(state) !== '';
}

/**
 * Store ids to query. Explicit ids are limited to permitted stores; the default is the top-bar
 * store when permitted, otherwise every permitted store.
 */
export function resolveStoreIds(stores: EventSearchState['stores'], permitted: readonly UUID[], fallback: UUID | null): UUID[] {
  if (stores === ALL_STORES) return [...permitted];
  if (stores && stores.length > 0) {
    const allowed = stores.filter((id) => permitted.includes(id));
    if (allowed.length > 0) return allowed;
  }
  if (fallback && permitted.includes(fallback)) return [fallback];
  return [...permitted];
}

export function resolveRange(range: RangeState, tz: string, now: Date = new Date()): DateRange {
  return range.preset === 'custom' ? localDatesToRange(range.fromDate, range.toDate, tz) : presetRange(range.preset, tz, now);
}

/** Converts a DateRangePicker value back into URL state (custom ranges as store-local dates). */
export function rangeStateFromPicker(range: DateRange, tz: string): RangeState {
  if (range.preset !== 'custom') return { preset: range.preset };
  const { fromDate, toDate } = rangeToLocalDates(range, tz);
  return { preset: 'custom', fromDate, toDate };
}

/** `/events` query filters; list values are sorted so equal selections share a cache entry. */
export function toApiFilters(state: EventSearchState, storeIds: readonly UUID[], range: Pick<DateRange, 'from' | 'to'>): EventFilters {
  const filters: EventFilters = { store_ids: [...storeIds].sort(), from: range.from, to: range.to };
  if (state.types.length) filters.type = [...state.types].sort();
  if (state.severities.length) filters.severity = [...state.severities].sort();
  if (state.statuses.length) filters.status = [...state.statuses].sort();
  if (storeIds.length === 1) {
    if (state.cameraId) filters.camera_id = state.cameraId;
    if (state.zoneId) filters.zone_id = state.zoneId;
  }
  const q = state.q.trim();
  if (q) filters.q = q;
  return filters;
}

/**
 * Client-side mirror of the `/events` filters for realtime messages. The time range is matched
 * on `triggered_at` (the list's sort key); `q` is a case-insensitive substring of the title,
 * zone name or camera name.
 */
export function eventMatchesFilters(event: Event, filters: EventFilters): boolean {
  if (filters.store_ids?.length && !filters.store_ids.includes(event.store_id)) return false;
  if (filters.camera_id && event.camera_id !== filters.camera_id) return false;
  if (filters.zone_id && event.zone_id !== filters.zone_id) return false;
  if (filters.type?.length && !filters.type.includes(event.type)) return false;
  if (filters.severity?.length && !filters.severity.includes(event.severity)) return false;
  if (filters.status?.length && !filters.status.includes(event.status)) return false;
  if (filters.from || filters.to) {
    const at = Date.parse(event.triggered_at);
    if (Number.isNaN(at)) return false;
    if (filters.from && at < Date.parse(filters.from)) return false;
    if (filters.to && at >= Date.parse(filters.to)) return false;
  }
  const q = filters.q?.trim().toLowerCase();
  if (q) {
    const haystack = [event.title, event.zone_name, event.camera_name].filter(Boolean).join('\n').toLowerCase();
    if (!haystack.includes(q)) return false;
  }
  return true;
}

const triggeredAt = (e: Event) => {
  const t = Date.parse(e.triggered_at);
  return Number.isNaN(t) ? 0 : t;
};

/**
 * Inserts an event into loaded list pages at its `triggered_at` (desc) position. Returns the
 * same object when nothing changes: unknown query, already present (dedupe by id), or older
 * than everything loaded while more pages remain on the server (it arrives with "Load more").
 */
export function insertEventIntoPages(data: EventPages | undefined, event: Event): EventPages | undefined {
  if (!data || data.pages.length === 0) return data;
  if (data.pages.some((p) => p.items.some((e) => e.id === event.id))) return data;
  const at = triggeredAt(event);
  for (let p = 0; p < data.pages.length; p += 1) {
    const page = data.pages[p]!;
    const idx = page.items.findIndex((e) => triggeredAt(e) < at);
    if (idx !== -1) {
      const items = [...page.items.slice(0, idx), event, ...page.items.slice(idx)];
      return { ...data, pages: data.pages.map((pg, i) => (i === p ? { ...pg, items } : pg)) };
    }
  }
  const lastIndex = data.pages.length - 1;
  const last = data.pages[lastIndex]!;
  if (last.next_cursor !== null) return data;
  return {
    ...data,
    pages: data.pages.map((pg, i) => (i === lastIndex ? { ...pg, items: [...pg.items, event] } : pg)),
  };
}

/** Flattens list pages, dropping duplicates (realtime inserts can shift offset cursors). */
export function flattenEventPages(data: EventPages | undefined): Event[] {
  if (!data) return [];
  const seen = new Set<UUID>();
  const out: Event[] = [];
  for (const page of data.pages) {
    for (const e of page.items) {
      if (seen.has(e.id)) continue;
      seen.add(e.id);
      out.push(e);
    }
  }
  return out;
}
