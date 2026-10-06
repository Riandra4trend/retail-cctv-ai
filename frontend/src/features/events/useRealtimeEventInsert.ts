/**
 * Realtime helpers for event lists. The realtime provider already merges updates of events that
 * are in a cached list; these hooks add events that are not there yet but match the list's
 * filters, and track them for a short highlight + polite announcement.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { qk } from '@/api/queryKeys';
import type { Event, EventFilters } from '@/api/types';
import { useRealtimeEvents } from '@/realtime/RealtimeProvider';
import { eventMatchesFilters, insertEventIntoPages, type EventPages } from './eventFilters';

/**
 * Inserts matching realtime events into the infinite list cached under
 * `qk.events.list(filters, limit)` (deduplicated by id). `onInsert` runs for each added event.
 */
export function useRealtimeEventInsert(
  filters: EventFilters,
  limit: number,
  options: { enabled?: boolean; onInsert?: (event: Event) => void } = {},
): void {
  const qc = useQueryClient();
  const { enabled = true, onInsert } = options;
  useRealtimeEvents((event) => {
    if (!enabled || !eventMatchesFilters(event, filters)) return;
    const key = qk.events.list(filters, limit);
    const current = qc.getQueryData<EventPages>(key);
    const next = insertEventIntoPages(current, event);
    if (!next || next === current) return;
    qc.setQueryData<EventPages>(key, next);
    onInsert?.(event);
  });
}

const HIGHLIGHT_MS = 6000;
const ANNOUNCE_DELAY_MS = 1200;
const ANNOUNCE_VISIBLE_MS = 8000;

/**
 * Ids of recently inserted events (for a short highlight) and a running count of new events,
 * batched so bursts produce one polite announcement. All timers are cleared on unmount.
 */
export function useNewEventHighlights() {
  const [highlighted, setHighlighted] = useState<ReadonlySet<string>>(() => new Set());
  const [newCount, setNewCount] = useState(0);
  const timers = useRef(new Set<number>());
  const pending = useRef(0);
  const announceTimer = useRef<number | null>(null);
  const resetTimer = useRef<number | null>(null);

  useEffect(() => {
    const all = timers.current;
    return () => {
      all.forEach((id) => window.clearTimeout(id));
      all.clear();
      if (announceTimer.current !== null) window.clearTimeout(announceTimer.current);
      if (resetTimer.current !== null) window.clearTimeout(resetTimer.current);
    };
  }, []);

  const add = useCallback((id: string) => {
    setHighlighted((prev) => new Set(prev).add(id));
    const timer = window.setTimeout(() => {
      timers.current.delete(timer);
      setHighlighted((prev) => {
        if (!prev.has(id)) return prev;
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }, HIGHLIGHT_MS);
    timers.current.add(timer);

    pending.current += 1;
    if (announceTimer.current !== null) return;
    announceTimer.current = window.setTimeout(() => {
      announceTimer.current = null;
      const added = pending.current;
      pending.current = 0;
      setNewCount((c) => c + added);
      if (resetTimer.current !== null) window.clearTimeout(resetTimer.current);
      resetTimer.current = window.setTimeout(() => {
        resetTimer.current = null;
        setNewCount(0);
      }, ANNOUNCE_VISIBLE_MS);
    }, ANNOUNCE_DELAY_MS);
  }, []);

  return { highlighted, newCount, add };
}
