import { useEffect, useRef, useState } from 'react';
import { useLatest } from '@/lib/hooks';

/**
 * Follows `value` but changes at most once per `intervalMs` (trailing update guaranteed).
 * Used for the dashboard's aria-live summary so screen readers are not flooded by updates
 * that arrive every few seconds.
 */
export function useThrottledValue<T>(value: T, intervalMs: number): T {
  const [throttled, setThrottled] = useState(value);
  const lastEmit = useRef(Date.now());
  const latest = useLatest(value);

  useEffect(() => {
    if (Object.is(value, throttled)) return undefined;
    const wait = Math.max(0, lastEmit.current + intervalMs - Date.now());
    const id = window.setTimeout(() => {
      lastEmit.current = Date.now();
      setThrottled(latest.current);
    }, wait);
    return () => window.clearTimeout(id);
  }, [value, throttled, intervalMs, latest]);

  return throttled;
}
