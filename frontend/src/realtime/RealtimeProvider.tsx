/**
 * One shared realtime WebSocket (`/ws?token=`, docs/api.md §8) for the whole app.
 *
 * - subscribes to the selected store plus any stores pages ask for (`useRealtimeStores`),
 *   and re-subscribes whenever that set changes,
 * - reconnects with exponential backoff + jitter (renewing the token after auth closes),
 * - keeps React Query caches fresh: `event`, `notification`, `dashboard`, `camera_status`.
 */
import { useQueryClient, type InfiniteData, type QueryClient } from '@tanstack/react-query';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { getAccessToken, refreshAccessToken, wsUrl } from '@/api/client';
import { mergeEventIntoCache } from '@/api/events';
import { qk } from '@/api/queryKeys';
import type { Camera, CameraStatusUpdate, Event, Notification, Page, RealtimeServerMessage, UUID } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { backoffDelay } from '@/lib/backoff';
import { useLatest } from '@/lib/hooks';

export type RealtimeStatus = 'connecting' | 'open' | 'reconnecting' | 'closed';

type Listener<T> = (value: T) => void;

interface RealtimeContextValue {
  status: RealtimeStatus;
  /** Created or updated events for subscribed stores. */
  subscribeEvents: (listener: Listener<Event>) => () => void;
  subscribeNotifications: (listener: Listener<Notification>) => () => void;
  /** Adds stores to the subscription (ref-counted); returns a release function. */
  watchStores: (storeIds: UUID[]) => () => void;
}

const RealtimeContext = createContext<RealtimeContextValue | null>(null);

const PING_INTERVAL_MS = 25_000;
const STALE_AFTER_MS = 70_000;

function applyNotification(qc: QueryClient, n: Notification) {
  qc.setQueriesData<InfiniteData<Page<Notification>, string | null>>({ queryKey: qk.notifications.all }, (data) => {
    if (!data || !('pages' in data) || data.pages.length === 0) return data;
    if (data.pages.some((p) => p.items.some((i) => i.id === n.id))) return data;
    const [first, ...rest] = data.pages;
    return { ...data, pages: [{ ...first!, items: [n, ...first!.items] }, ...rest] };
  });
  if (!n.read_at) {
    qc.setQueryData<{ count: number }>(qk.notifications.unreadCount, (c) => (c ? { count: c.count + 1 } : c));
  }
}

function applyCameraStatus(qc: QueryClient, u: CameraStatusUpdate) {
  const patch = (c: Camera): Camera =>
    c.id === u.camera_id ? { ...c, status: u.status, health_flags: u.health_flags, last_frame_at: u.last_frame_at } : c;
  qc.setQueryData<Camera[]>(qk.cameras.list(u.store_id), (list) => list?.map(patch));
  qc.setQueryData<Camera>(qk.cameras.detail(u.camera_id), (c) => (c ? patch(c) : c));
}

export function RealtimeProvider({ children, enabled = true }: { children: ReactNode; enabled?: boolean }) {
  const qc = useQueryClient();
  const { storeId } = useStoreContext();
  const [status, setStatus] = useState<RealtimeStatus>('connecting');
  const [extraStores, setExtraStores] = useState<Map<UUID, number>>(new Map());

  const eventListeners = useRef(new Set<Listener<Event>>());
  const notificationListeners = useRef(new Set<Listener<Notification>>());
  const wsRef = useRef<WebSocket | null>(null);

  const subscription = useMemo(() => {
    const ids = new Set<UUID>(extraStores.keys());
    if (storeId) ids.add(storeId);
    return [...ids].sort();
  }, [storeId, extraStores]);
  const subscriptionRef = useLatest(subscription);

  const statsTimer = useRef<number | null>(null);
  const scheduleStatsRefresh = useCallback(() => {
    if (statsTimer.current !== null) return;
    statsTimer.current = window.setTimeout(() => {
      statsTimer.current = null;
      void qc.invalidateQueries({ queryKey: ['events', 'stats'] });
    }, 10_000);
  }, [qc]);

  const handleMessage = useCallback(
    (msg: RealtimeServerMessage) => {
      switch (msg.type) {
        case 'event':
          mergeEventIntoCache(qc, msg.data);
          scheduleStatsRefresh();
          eventListeners.current.forEach((l) => l(msg.data));
          break;
        case 'notification':
          applyNotification(qc, msg.data);
          notificationListeners.current.forEach((l) => l(msg.data));
          break;
        case 'dashboard':
          qc.setQueryData(qk.dashboard(msg.store_id), msg.data);
          break;
        case 'camera_status':
          applyCameraStatus(qc, msg.data);
          break;
        default:
          break;
      }
    },
    [qc, scheduleStatsRefresh],
  );
  const handleRef = useLatest(handleMessage);

  useEffect(() => {
    if (!enabled) return undefined;
    let disposed = false;
    let attempt = 0;
    let reconnectTimer: number | null = null;
    let pingTimer: number | null = null;
    let lastMessageAt = Date.now();
    let needsFreshToken = false;

    const clearTimers = () => {
      if (pingTimer !== null) window.clearInterval(pingTimer);
      pingTimer = null;
    };

    const scheduleReconnect = () => {
      if (disposed || reconnectTimer !== null) return;
      setStatus('reconnecting');
      const delay = backoffDelay(attempt);
      attempt += 1;
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        void connect();
      }, delay);
    };

    const connect = async () => {
      if (disposed) return;
      setStatus(attempt === 0 ? 'connecting' : 'reconnecting');
      let token = needsFreshToken ? await refreshAccessToken() : getAccessToken();
      if (!token) token = getAccessToken();
      if (disposed) return;
      if (!token) {
        scheduleReconnect();
        return;
      }
      needsFreshToken = false;
      let ws: WebSocket;
      try {
        ws = new WebSocket(wsUrl('/ws', { token }));
      } catch {
        scheduleReconnect();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        attempt = 0;
        lastMessageAt = Date.now();
        setStatus('open');
        ws.send(JSON.stringify({ type: 'subscribe', store_ids: subscriptionRef.current }));
        clearTimers();
        pingTimer = window.setInterval(() => {
          if (ws.readyState !== WebSocket.OPEN) return;
          if (Date.now() - lastMessageAt > STALE_AFTER_MS) {
            ws.close(4000, 'stale');
            return;
          }
          ws.send(JSON.stringify({ type: 'ping' }));
        }, PING_INTERVAL_MS);
      };

      ws.onmessage = (e) => {
        lastMessageAt = Date.now();
        if (typeof e.data !== 'string') return;
        try {
          handleRef.current(JSON.parse(e.data) as RealtimeServerMessage);
        } catch {
          /* ignore malformed messages */
        }
      };

      ws.onclose = (e) => {
        clearTimers();
        if (wsRef.current === ws) wsRef.current = null;
        if (disposed) return;
        // 4401/4403/1008: the token was rejected, so renew it before reconnecting.
        if (e.code === 4401 || e.code === 4403 || e.code === 1008) needsFreshToken = true;
        scheduleReconnect();
      };
    };

    const onOnline = () => {
      if (wsRef.current) return;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
      attempt = 0;
      void connect();
    };
    window.addEventListener('online', onOnline);
    void connect();

    return () => {
      disposed = true;
      window.removeEventListener('online', onOnline);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      clearTimers();
      const ws = wsRef.current;
      wsRef.current = null;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) ws.close(1000, 'client closing');
      setStatus('closed');
    };
  }, [enabled, handleRef, subscriptionRef]);

  // Re-subscribe when the store set changes.
  useEffect(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'subscribe', store_ids: subscription }));
  }, [subscription]);

  useEffect(
    () => () => {
      if (statsTimer.current !== null) window.clearTimeout(statsTimer.current);
    },
    [],
  );

  const subscribeEvents = useCallback((listener: Listener<Event>) => {
    eventListeners.current.add(listener);
    return () => {
      eventListeners.current.delete(listener);
    };
  }, []);

  const subscribeNotifications = useCallback((listener: Listener<Notification>) => {
    notificationListeners.current.add(listener);
    return () => {
      notificationListeners.current.delete(listener);
    };
  }, []);

  const watchStores = useCallback((ids: UUID[]) => {
    setExtraStores((prev) => {
      const next = new Map(prev);
      ids.forEach((id) => next.set(id, (next.get(id) ?? 0) + 1));
      return next;
    });
    return () =>
      setExtraStores((prev) => {
        const next = new Map(prev);
        ids.forEach((id) => {
          const n = (next.get(id) ?? 1) - 1;
          if (n <= 0) next.delete(id);
          else next.set(id, n);
        });
        return next;
      });
  }, []);

  const value = useMemo(
    () => ({ status, subscribeEvents, subscribeNotifications, watchStores }),
    [status, subscribeEvents, subscribeNotifications, watchStores],
  );
  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>;
}

export function useRealtime(): RealtimeContextValue {
  const ctx = useContext(RealtimeContext);
  if (!ctx) throw new Error('useRealtime must be used inside <RealtimeProvider>');
  return ctx;
}

/** Calls `listener` for every realtime event message while mounted. */
export function useRealtimeEvents(listener: Listener<Event>): void {
  const { subscribeEvents } = useRealtime();
  const latest = useLatest(listener);
  useEffect(() => subscribeEvents((e) => latest.current(e)), [subscribeEvents, latest]);
}

export function useRealtimeNotifications(listener: Listener<Notification>): void {
  const { subscribeNotifications } = useRealtime();
  const latest = useLatest(listener);
  useEffect(() => subscribeNotifications((n) => latest.current(n)), [subscribeNotifications, latest]);
}

/** Keeps realtime updates flowing for these stores while mounted (e.g. multi-store event filters). */
export function useRealtimeStores(storeIds: UUID[]): void {
  const { watchStores } = useRealtime();
  const key = [...storeIds].sort().join(',');
  useEffect(() => {
    if (!key) return undefined;
    return watchStores(key.split(','));
  }, [key, watchStores]);
}
