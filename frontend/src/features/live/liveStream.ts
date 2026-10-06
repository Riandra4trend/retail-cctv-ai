/**
 * Pure building blocks of the live view (CV-FR-90, docs/api.md §8): grid layouts and the stream
 * profile each layout asks for, persisted-preference parsing, pagination, a received-frame-rate
 * meter and the per-camera stream state machine. Nothing here touches React or the DOM.
 */
import type { LiveStatusState } from '@/api/types';
import type { PersonRole } from '@/contracts';
import { backoffDelay } from '@/lib/backoff';

// ------------------------------------------------------------------ layouts & stream profiles

export const LIVE_LAYOUTS = ['1', '4', '9'] as const;
export type LiveLayout = (typeof LIVE_LAYOUTS)[number];
export const DEFAULT_LAYOUT: LiveLayout = '4';

/** What a tile asks the server for with `{ type: "settings", fps, width }`. */
export interface StreamProfile {
  fps: number;
  width: number;
}

/** Fewer, bigger tiles get sharper and smoother frames; nine tiles stay light on bandwidth. */
export const STREAM_PROFILES: Record<LiveLayout, StreamProfile> = {
  '1': { fps: 10, width: 1280 },
  '4': { fps: 5, width: 960 },
  '9': { fps: 3, width: 640 },
};

/** Focus view and full screen use the single-camera profile. */
export const FOCUS_PROFILE: StreamProfile = STREAM_PROFILES['1'];

export function tilesFor(layout: LiveLayout): number {
  return Number(layout);
}

/** Persisted layout (localStorage may hold anything, including older formats). */
export function parseLayout(value: unknown): LiveLayout {
  const v = typeof value === 'number' ? String(value) : value;
  return v === '1' || v === '4' || v === '9' ? v : DEFAULT_LAYOUT;
}

export interface OverlayToggles {
  zones: boolean;
  boxes: boolean;
  labels: boolean;
}

export const DEFAULT_OVERLAYS: OverlayToggles = { zones: true, boxes: true, labels: true };

export function parseOverlays(value: unknown): OverlayToggles {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { ...DEFAULT_OVERLAYS };
  const raw = value as Record<string, unknown>;
  const pick = (key: keyof OverlayToggles): boolean => {
    const v = raw[key];
    return typeof v === 'boolean' ? v : DEFAULT_OVERLAYS[key];
  };
  return { zones: pick('zones'), boxes: pick('boxes'), labels: pick('labels') };
}

// ------------------------------------------------------------------ cameras & pagination

/** Enabled cameras first, then by name (natural order, so "Cam 2" comes before "Cam 10"). */
export function sortCameras<T extends { enabled: boolean; name: string }>(cameras: readonly T[]): T[] {
  return [...cameras].sort(
    (a, b) =>
      Number(b.enabled) - Number(a.enabled) ||
      a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }),
  );
}

export function pageCount(total: number, perPage: number): number {
  return Math.max(1, Math.ceil(Math.max(0, total) / Math.max(1, perPage)));
}

export function clampPage(page: number, total: number, perPage: number): number {
  const last = pageCount(total, perPage) - 1;
  return Math.min(Math.max(0, Math.floor(page)), last);
}

export function pageItems<T>(items: readonly T[], page: number, perPage: number): T[] {
  const p = clampPage(page, items.length, perPage);
  return items.slice(p * perPage, p * perPage + perPage);
}

/** The page that keeps the first camera of the current page on screen after a layout change. */
export function pageAfterLayoutChange(page: number, oldPerPage: number, newPerPage: number): number {
  return Math.floor((Math.max(0, page) * Math.max(1, oldPerPage)) / Math.max(1, newPerPage));
}

// ------------------------------------------------------------------ received frame rate

/**
 * Frames per second of received frames: an exponential moving average of frame intervals, so
 * steady streams read exactly (5 fps → 5.0) and a stream that stops decays towards 0.
 */
export class FrameRateMeter {
  private last: number | null = null;
  private avgInterval: number | null = null;

  constructor(
    private readonly smoothing = 0.25,
    private readonly maxIntervalMs = 5000,
  ) {}

  record(now: number): void {
    if (this.last !== null) {
      const interval = Math.min(this.maxIntervalMs, Math.max(1, now - this.last));
      this.avgInterval = this.avgInterval === null ? interval : this.avgInterval + (interval - this.avgInterval) * this.smoothing;
    }
    this.last = now;
  }

  /** `null` until two frames arrived. */
  rate(now: number): number | null {
    if (this.last === null || this.avgInterval === null) return null;
    return 1000 / Math.max(this.avgInterval, now - this.last);
  }

  reset(): void {
    this.last = null;
    this.avgInterval = null;
  }
}

export function countRoles(tracks: readonly { role: PersonRole }[]): Record<PersonRole, number> {
  const counts: Record<PersonRole, number> = { employee: 0, customer: 0, unknown: 0 };
  for (const t of tracks) counts[t.role in counts ? t.role : 'unknown'] += 1;
  return counts;
}

// ------------------------------------------------------------------ stream state machine

/** No frame for longer than this while live → "stalled". */
export const STALL_AFTER_MS = 5000;
/** Consecutive auth-related closes (after token renewals) before giving up. */
export const MAX_AUTH_FAILURES = 3;

export type LivePhase =
  /** No camera (disabled) — nothing to do. */
  | 'idle'
  /** Socket closed on purpose while the tab is hidden. */
  | 'paused'
  /** Opening the socket / waiting for the first status or frame. */
  | 'connecting'
  /** Frames are flowing. */
  | 'live'
  /** 'live' but no frame for more than {@link STALL_AFTER_MS}. */
  | 'stalled'
  /** Server-reported states; the socket stays open and recovers on its own. */
  | 'edge_offline'
  | 'camera_offline'
  | 'error'
  /** The socket closed unexpectedly; a reconnect is scheduled at `retryAt`. */
  | 'reconnecting'
  /** Terminal (camera gone, no access, signed out) — only a manual retry restarts it. */
  | 'failed';

export type LiveFailure = 'not_found' | 'forbidden' | 'unauthorized';

export interface LiveStreamState {
  phase: LivePhase;
  /** Server message for edge_offline / camera_offline / error. */
  message: string | null;
  /** Consecutive failed connections; drives the backoff. */
  attempt: number;
  /** Epoch ms of the scheduled reconnect. */
  retryAt: number | null;
  /** Renew the access token before the next connect (the last close was auth-related). */
  refreshToken: boolean;
  /** Consecutive auth-related closes without the server accepting us in between. */
  authFailures: number;
  /** Last frame (or when the server said 'live'): the stall reference. */
  lastFrameAt: number | null;
  failure: LiveFailure | null;
  /** Close code of the last unexpected close (diagnostics). */
  closeCode: number | null;
}

export const INITIAL_LIVE_STATE: LiveStreamState = {
  phase: 'idle',
  message: null,
  attempt: 0,
  retryAt: null,
  refreshToken: false,
  authFailures: 0,
  lastFrameAt: null,
  failure: null,
  closeCode: null,
};

export type LiveEvent =
  /** Start, resume after a pause, or the reconnect timer fired. */
  | { type: 'connect' }
  /** Manual "try again": starts over with a fresh backoff. */
  | { type: 'retry' }
  | { type: 'pause' }
  /** The socket opened (the token was accepted for the handshake). */
  | { type: 'opened' }
  | { type: 'status'; state: LiveStatusState; message: string | null; now: number }
  | { type: 'frame'; now: number }
  /** Periodic clock while a socket is wanted (stall detection). */
  | { type: 'tick'; now: number }
  /** Unexpected close; `jitter` in [0, 1) feeds the backoff (injected so tests are deterministic). */
  | { type: 'closed'; code: number; now: number; jitter: number }
  /** No access token could be obtained. */
  | { type: 'no-token'; now: number; jitter: number };

export type CloseKind = 'auth' | 'forbidden' | 'not_found' | 'transient';

/** Close codes used by the backend: 4401 token rejected/expired, 4403 forbidden, 4404 camera not found. */
export function classifyClose(code: number): CloseKind {
  switch (code) {
    case 4401:
    case 1008:
      return 'auth';
    case 4403:
      return 'forbidden';
    case 4404:
      return 'not_found';
    default:
      return 'transient';
  }
}

const SOCKET_PHASES: ReadonlySet<LivePhase> = new Set<LivePhase>(['connecting', 'live', 'stalled', 'edge_offline', 'camera_offline', 'error']);

/** Phases in which a socket should be open (or opening). */
export function wantsSocket(phase: LivePhase): boolean {
  return SOCKET_PHASES.has(phase);
}

function scheduleReconnect(state: LiveStreamState, now: number, jitter: number): LiveStreamState {
  const delay = backoffDelay(state.attempt, {}, () => jitter);
  return { ...state, phase: 'reconnecting', message: null, attempt: state.attempt + 1, retryAt: now + delay, lastFrameAt: null };
}

function fail(state: LiveStreamState, failure: LiveFailure, extra: Partial<LiveStreamState> = {}): LiveStreamState {
  return { ...state, ...extra, phase: 'failed', failure, message: null, retryAt: null, lastFrameAt: null };
}

export function reduceLiveStream(state: LiveStreamState, event: LiveEvent): LiveStreamState {
  switch (event.type) {
    case 'connect':
      // A failed stream only restarts through 'retry'; an active one keeps its socket.
      if (state.phase === 'failed' || wantsSocket(state.phase)) return state;
      return { ...state, phase: 'connecting', message: null, retryAt: null, lastFrameAt: null };

    case 'retry':
      return { ...INITIAL_LIVE_STATE, phase: 'connecting', refreshToken: state.refreshToken || state.failure === 'unauthorized' || state.failure === 'forbidden' };

    case 'pause':
      if (state.phase === 'idle' || state.phase === 'paused' || state.phase === 'failed') return state;
      return { ...state, phase: 'paused', message: null, retryAt: null, attempt: 0, lastFrameAt: null };

    case 'opened':
      return state.refreshToken ? { ...state, refreshToken: false } : state;

    case 'status': {
      if (!wantsSocket(state.phase)) return state;
      // Any status means the server accepted the connection.
      const accepted = { ...state, authFailures: 0 };
      if (event.state === 'live') {
        return { ...accepted, phase: 'live', message: null, lastFrameAt: state.lastFrameAt ?? event.now };
      }
      if (event.state === 'connecting') return { ...accepted, phase: 'connecting', message: null };
      return { ...accepted, phase: event.state, message: event.message };
    }

    case 'frame':
      if (!wantsSocket(state.phase)) return state;
      return { ...state, phase: 'live', message: null, lastFrameAt: event.now, attempt: 0, authFailures: 0, failure: null, closeCode: null };

    case 'tick':
      if (state.phase === 'live' && state.lastFrameAt !== null && event.now - state.lastFrameAt > STALL_AFTER_MS) {
        return { ...state, phase: 'stalled' };
      }
      return state;

    case 'closed': {
      // Closes we initiated (pause) arrive when no socket is wanted any more: ignore them.
      if (!wantsSocket(state.phase)) return state;
      const kind = classifyClose(event.code);
      if (kind === 'not_found') return fail(state, 'not_found', { closeCode: event.code });
      if (kind === 'auth' || kind === 'forbidden') {
        const authFailures = state.authFailures + 1;
        if (authFailures >= MAX_AUTH_FAILURES) {
          return fail(state, kind === 'forbidden' ? 'forbidden' : 'unauthorized', { authFailures, closeCode: event.code });
        }
        return scheduleReconnect({ ...state, authFailures, refreshToken: true, closeCode: event.code }, event.now, event.jitter);
      }
      return scheduleReconnect({ ...state, closeCode: event.code }, event.now, event.jitter);
    }

    case 'no-token': {
      if (!wantsSocket(state.phase)) return state;
      const authFailures = state.authFailures + 1;
      if (authFailures >= MAX_AUTH_FAILURES) return fail(state, 'unauthorized', { authFailures });
      return scheduleReconnect({ ...state, authFailures, refreshToken: true }, event.now, event.jitter);
    }

    default:
      return state;
  }
}

/** What the UI renders; it only changes on real transitions (never per frame). */
export interface LiveStreamSnapshot {
  phase: LivePhase;
  message: string | null;
  retryAt: number | null;
  failure: LiveFailure | null;
  /** Time of the last frame, only while stalled. */
  stalledSince: number | null;
}

export const IDLE_SNAPSHOT: LiveStreamSnapshot = { phase: 'idle', message: null, retryAt: null, failure: null, stalledSince: null };

export function snapshotOf(state: LiveStreamState): LiveStreamSnapshot {
  return {
    phase: state.phase,
    message: state.message,
    retryAt: state.phase === 'reconnecting' ? state.retryAt : null,
    failure: state.phase === 'failed' ? state.failure : null,
    stalledSince: state.phase === 'stalled' ? state.lastFrameAt : null,
  };
}

export function sameSnapshot(a: LiveStreamSnapshot, b: LiveStreamSnapshot): boolean {
  return a.phase === b.phase && a.message === b.message && a.retryAt === b.retryAt && a.failure === b.failure && a.stalledSince === b.stalledSince;
}
