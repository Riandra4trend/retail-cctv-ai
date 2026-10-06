import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query';
import { http, seg } from './client';
import { pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type { Notification, NotificationsQuery, Page, StoreDashboard, UUID } from './types';

export const listNotifications = (q: NotificationsQuery = {}, signal?: AbortSignal) =>
  http.get<Page<Notification>>(
    '/notifications',
    { unread_only: q.unread_only ? true : undefined, limit: q.limit, cursor: q.cursor },
    { signal },
  );
export const getUnreadCount = (signal?: AbortSignal) =>
  http.get<{ count: number }>('/notifications/unread-count', undefined, { signal });
export const markNotificationRead = (id: UUID) => http.post<void>(`/notifications/${seg(id)}/read`, undefined, { responseType: 'none' });
export const markAllNotificationsRead = () => http.post<void>('/notifications/read-all', undefined, { responseType: 'none' });

export function useNotifications(unreadOnly = false, opts?: QueryOpts & { limit?: number }) {
  const limit = opts?.limit ?? 20;
  return useInfiniteQuery({
    queryKey: qk.notifications.list(unreadOnly),
    queryFn: ({ pageParam, signal }) => listNotifications({ unread_only: unreadOnly, limit, cursor: pageParam }, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...pickQueryOpts(opts),
  });
}

export function useUnreadCount(opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.notifications.unreadCount,
    queryFn: ({ signal }) => getUnreadCount(signal),
    refetchInterval: 60_000,
    ...pickQueryOpts(opts),
  });
}

type NotificationPages = InfiniteData<Page<Notification>, string | null>;

export function useMarkNotificationRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: markNotificationRead,
    onMutate: async (id) => {
      const now = new Date().toISOString();
      let wasUnread = false;
      qc.setQueriesData<NotificationPages>({ queryKey: qk.notifications.all }, (data) => {
        if (!data || !('pages' in data)) return data;
        return {
          ...data,
          pages: data.pages.map((p) => ({
            ...p,
            items: p.items.map((n) => {
              if (n.id !== id || n.read_at) return n;
              wasUnread = true;
              return { ...n, read_at: now };
            }),
          })),
        };
      });
      if (wasUnread) {
        qc.setQueryData<{ count: number }>(qk.notifications.unreadCount, (c) =>
          c ? { count: Math.max(0, c.count - 1) } : c,
        );
      }
    },
    onSettled: () => qc.invalidateQueries({ queryKey: qk.notifications.unreadCount }),
  });
}

export function useMarkAllNotificationsRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: markAllNotificationsRead,
    onMutate: () => {
      const now = new Date().toISOString();
      qc.setQueriesData<NotificationPages>({ queryKey: qk.notifications.all }, (data) => {
        if (!data || !('pages' in data)) return data;
        return {
          ...data,
          pages: data.pages.map((p) => ({ ...p, items: p.items.map((n) => (n.read_at ? n : { ...n, read_at: now })) })),
        };
      });
      qc.setQueryData(qk.notifications.unreadCount, { count: 0 });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: qk.notifications.all }),
  });
}

// --- Dashboard (CV-FR-91) -----------------------------------------------------------------
export const getStoreDashboard = (storeId: UUID, signal?: AbortSignal) =>
  http.get<StoreDashboard>(`/stores/${seg(storeId)}/dashboard`, undefined, { signal });

export function useStoreDashboard(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.dashboard(storeId ?? ''),
    queryFn: ({ signal }) => getStoreDashboard(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: (opts?.enabled ?? true) && Boolean(storeId),
  });
}
