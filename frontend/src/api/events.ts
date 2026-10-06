import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  Event,
  EventComment,
  EventDetail,
  EventFilters,
  EventStats,
  EventTransitionRequest,
  ISODate,
  MediaKind,
  Page,
  SignedUrl,
  TrackLabelRequest,
  TrackLabelResponse,
  UUID,
} from './types';

export const DEFAULT_PAGE_SIZE = 50;

/** Sorted by `triggered_at` desc. */
export const listEvents = (filters: EventFilters, cursor: string | null, limit = DEFAULT_PAGE_SIZE, signal?: AbortSignal) =>
  http.get<Page<Event>>(
    '/events',
    {
      store_ids: filters.store_ids,
      camera_id: filters.camera_id,
      zone_id: filters.zone_id,
      type: filters.type,
      severity: filters.severity,
      status: filters.status,
      from: filters.from,
      to: filters.to,
      q: filters.q?.trim() || undefined,
      limit,
      cursor,
    },
    { signal },
  );

export const getEventStats = (q: { store_ids?: UUID[]; from?: ISODate; to?: ISODate }, signal?: AbortSignal) =>
  http.get<EventStats>('/events/stats', { store_ids: q.store_ids, from: q.from, to: q.to }, { signal });
export const getEvent = (id: UUID, signal?: AbortSignal) => http.get<EventDetail>(`/events/${seg(id)}`, undefined, { signal });
/** 409 `invalid_transition`; `false_positive` creates a dataset item. */
export const transitionEvent = (id: UUID, body: EventTransitionRequest) =>
  http.post<Event>(`/events/${seg(id)}/transition`, body);
/** 1..2000 chars */
export const addEventComment = (id: UUID, body: string) => http.post<EventComment>(`/events/${seg(id)}/comments`, { body });
/** Audited `clip.view` / `snapshot.view`; 404 if not ready. */
export const getEventMedia = (id: UUID, kind: MediaKind, signal?: AbortSignal) =>
  http.get<SignedUrl>(`/events/${seg(id)}/media/${kind}`, undefined, { signal });
/** Signed URL to a zip (clip.mp4, snapshot.jpg, event.json); audited `clip.export`. */
export const exportEvent = (id: UUID) => http.post<SignedUrl>(`/events/${seg(id)}/export`);
export const labelTrack = (body: TrackLabelRequest) => http.post<TrackLabelResponse>('/tracks/label', body);

export function useEventsInfinite(filters: EventFilters, opts?: QueryOpts & { limit?: number }) {
  const limit = opts?.limit ?? DEFAULT_PAGE_SIZE;
  return useInfiniteQuery({
    queryKey: qk.events.list(filters, limit),
    queryFn: ({ pageParam, signal }) => listEvents(filters, pageParam, limit, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...pickQueryOpts(opts),
  });
}

export function useEventStats(q: { store_ids?: UUID[]; from?: ISODate; to?: ISODate }, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.events.stats(q.store_ids ?? [], { from: q.from, to: q.to }),
    queryFn: ({ signal }) => getEventStats(q, signal),
    ...pickQueryOpts(opts),
  });
}

export function useEvent(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.events.detail(id ?? ''),
    queryFn: ({ signal }) => getEvent(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

/**
 * Signed media URL; only fetched when the media is `ready`. URLs expire, so they are never
 * cached for long.
 */
export function useEventMedia(id: UUID | null | undefined, kind: MediaKind, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.events.media(id ?? '', kind),
    queryFn: ({ signal }) => getEventMedia(id as UUID, kind, signal),
    staleTime: 5 * 60_000,
    gcTime: 10 * 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

/** Writes an updated event into every cached list page and the detail view. */
export function mergeEventIntoCache(qc: QueryClient, event: Event): void {
  qc.setQueriesData<InfiniteData<Page<Event>, string | null>>({ queryKey: qk.events.lists }, (data) => {
    if (!data) return data;
    let changed = false;
    const pages = data.pages.map((page) => {
      if (!page.items.some((e) => e.id === event.id)) return page;
      changed = true;
      return { ...page, items: page.items.map((e) => (e.id === event.id ? { ...e, ...event } : e)) };
    });
    return changed ? { ...data, pages } : data;
  });
  qc.setQueryData<EventDetail>(qk.events.detail(event.id), (detail) => (detail ? { ...detail, ...event } : detail));
}

export function useTransitionEvent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: EventTransitionRequest }) => transitionEvent(id, body),
    onSuccess: (event) => {
      mergeEventIntoCache(qc, event);
      void qc.invalidateQueries({ queryKey: qk.events.detail(event.id) });
      void qc.invalidateQueries({ queryKey: ['events', 'stats'] });
      void qc.invalidateQueries({ queryKey: qk.dashboard(event.store_id) });
    },
  });
}

export function useAddEventComment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: string }) => addEventComment(id, body),
    onSuccess: (comment) => {
      qc.setQueryData<EventDetail>(qk.events.detail(comment.event_id), (detail) =>
        detail
          ? { ...detail, comments: [...detail.comments, comment], comment_count: detail.comment_count + 1 }
          : detail,
      );
    },
  });
}

export function useExportEvent() {
  return useMutation({ mutationFn: (id: UUID) => exportEvent(id) });
}

export function useLabelTrack() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: labelTrack,
    onSuccess: (_r, body) => {
      if (body.event_id) void qc.invalidateQueries({ queryKey: qk.events.detail(body.event_id) });
      void qc.invalidateQueries({ queryKey: qk.dataset.all });
    },
  });
}
