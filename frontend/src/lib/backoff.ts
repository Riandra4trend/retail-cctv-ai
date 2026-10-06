/** Exponential backoff with jitter for WebSocket reconnects. */
export interface BackoffOptions {
  baseMs?: number;
  maxMs?: number;
  /** Fraction of random spread around the delay, 0..1. */
  jitter?: number;
}

export function backoffDelay(attempt: number, options: BackoffOptions = {}, random: () => number = Math.random): number {
  const base = options.baseMs ?? 1000;
  const max = options.maxMs ?? 30_000;
  const jitter = Math.min(1, Math.max(0, options.jitter ?? 0.2));
  const exp = Math.min(max, base * 2 ** Math.max(0, attempt));
  const spread = exp * jitter * (random() * 2 - 1);
  return Math.round(Math.min(max, Math.max(base / 2, exp + spread)));
}
