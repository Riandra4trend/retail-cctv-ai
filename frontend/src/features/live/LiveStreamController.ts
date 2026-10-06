/**
 * Owns the live-view WebSocket of one tile (`/live/{camera_id}?token=`, docs/api.md §8):
 * opens it, sends the stream settings, decodes frames (dropping frames while a decode is in
 * flight so a slow device never builds a backlog), reconnects with exponential backoff, renews
 * the access token after auth-related closes and closes the socket while paused.
 *
 * Transitions come from the pure {@link reduceLiveStream}; this class only reconciles side
 * effects (socket, reconnect timer, stall clock) with the resulting state.
 */
import { getAccessToken, refreshAccessToken, seg, wsUrl } from '@/api/client';
import type { LiveSettingsMessage } from '@/api/types';
import type { LiveFrameMeta, PersonRole } from '@/contracts';
import { parseLiveFrame, parseLiveStatus, type ParsedLiveFrame } from '@/lib/liveFrame';
import { decodeJpeg, type DecodedImage } from './decode';
import {
  countRoles,
  FrameRateMeter,
  INITIAL_LIVE_STATE,
  reduceLiveStream,
  sameSnapshot,
  snapshotOf,
  wantsSocket,
  type LiveEvent,
  type LiveStreamSnapshot,
  type LiveStreamState,
  type StreamProfile,
} from './liveStream';

const WS_CONNECTING = 0;
const WS_OPEN = 1;
const TICK_MS = 1000;

/** The part of `WebSocket` the controller uses (tests provide a fake). */
export interface LiveSocket {
  readonly readyState: number;
  binaryType: BinaryType;
  onopen: ((ev: Event) => unknown) | null;
  onmessage: ((ev: MessageEvent<unknown>) => unknown) | null;
  onclose: ((ev: CloseEvent) => unknown) | null;
  onerror: ((ev: Event) => unknown) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface LiveFrame {
  image: DecodedImage;
  meta: LiveFrameMeta;
}

export interface LiveStreamStats {
  /** Received frames per second (`null` until two frames arrived). */
  fps: number | null;
  /** `ts` of the last frame (ISO, UTC). */
  lastFrameTs: string | null;
  /** People in the last frame, by role. */
  people: Record<PersonRole, number> | null;
}

export const EMPTY_STATS: LiveStreamStats = { fps: null, lastFrameTs: null, people: null };

export interface LiveControllerCallbacks {
  onState(snapshot: LiveStreamSnapshot): void;
  /** Receives ownership of `frame.image`: the callee must `close()` it. */
  onFrame(frame: LiveFrame): void;
}

export interface LiveControllerDeps {
  createSocket(url: string): LiveSocket;
  getToken(): string | null;
  refreshToken(): Promise<string | null>;
  decode(jpeg: Uint8Array): Promise<DecodedImage>;
  now(): number;
  random(): number;
}

const defaultDeps: LiveControllerDeps = {
  createSocket: (url) => new WebSocket(url),
  getToken: getAccessToken,
  refreshToken: refreshAccessToken,
  decode: decodeJpeg,
  now: () => Date.now(),
  random: () => Math.random(),
};

export class LiveStreamController {
  private state: LiveStreamState = INITIAL_LIVE_STATE;
  private snapshot: LiveStreamSnapshot = snapshotOf(INITIAL_LIVE_STATE);
  private readonly deps: LiveControllerDeps;
  private socket: LiveSocket | null = null;
  /** Bumped whenever the current socket is abandoned; invalidates pending opens and decodes. */
  private generation = 0;
  private pendingOpen: number | null = null;
  private decodeSeq = 0;
  private decoding: number | null = null;
  private reconnectTimer: number | null = null;
  private reconnectFor: number | null = null;
  private tickTimer: number | null = null;
  private settings: StreamProfile | null = null;
  private disposed = false;
  private readonly meter = new FrameRateMeter();
  private lastMeta: LiveFrameMeta | null = null;
  /** Frames skipped because the previous one was still decoding (diagnostics). */
  droppedFrames = 0;
  /** Frames that could not be parsed or decoded (diagnostics). */
  invalidFrames = 0;

  constructor(
    private readonly cameraId: string,
    private readonly callbacks: LiveControllerCallbacks,
    deps: Partial<LiveControllerDeps> = {},
  ) {
    this.deps = { ...defaultDeps, ...deps };
  }

  get current(): LiveStreamState {
    return this.state;
  }

  /** Connects (no-op while connected; a failed stream needs {@link retry}). */
  start(): void {
    this.dispatch({ type: 'connect' });
  }

  /** Closes the socket until {@link start} is called again. */
  pause(): void {
    this.dispatch({ type: 'pause' });
  }

  /** Reconnects immediately with a fresh backoff. */
  retry(): void {
    if (this.disposed) return;
    this.dropSocket();
    this.dispatch({ type: 'retry' });
  }

  /** Sends `{ type: "settings", fps, width }` now if connected, and after every (re)connect. */
  setSettings(next: StreamProfile): void {
    if (this.settings && this.settings.fps === next.fps && this.settings.width === next.width) return;
    this.settings = { fps: next.fps, width: next.width };
    this.sendSettings();
  }

  getStats(now: number): LiveStreamStats {
    const meta = this.lastMeta;
    return { fps: this.meter.rate(now), lastFrameTs: meta?.ts ?? null, people: meta ? countRoles(meta.tracks) : null };
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.dropSocket();
    this.clearReconnect();
    this.clearTick();
  }

  // ------------------------------------------------------------------------------ internals

  private dispatch(event: LiveEvent): void {
    if (this.disposed) return;
    const next = reduceLiveStream(this.state, event);
    if (next === this.state) return;
    this.state = next;
    this.reconcile();
    const snap = snapshotOf(next);
    if (!sameSnapshot(snap, this.snapshot)) {
      this.snapshot = snap;
      this.callbacks.onState(snap);
    }
  }

  /** Makes the socket, the reconnect timer and the stall clock match the state. */
  private reconcile(): void {
    const { phase, retryAt } = this.state;
    if (wantsSocket(phase)) {
      if (!this.socket && this.pendingOpen === null) void this.open();
      this.ensureTick();
    } else {
      this.dropSocket();
      this.clearTick();
    }
    if (phase === 'reconnecting' && retryAt !== null) {
      if (this.reconnectFor !== retryAt) {
        this.clearReconnect();
        this.reconnectFor = retryAt;
        this.reconnectTimer = window.setTimeout(() => {
          this.reconnectTimer = null;
          this.reconnectFor = null;
          this.dispatch({ type: 'connect' });
        }, Math.max(0, retryAt - this.deps.now()));
      }
    } else {
      this.clearReconnect();
    }
  }

  private async resolveToken(): Promise<string | null> {
    const renew = this.state.refreshToken;
    try {
      // Always yield first: React StrictMode mounts, unmounts and remounts effects synchronously,
      // and the throw-away mount must not open (and audit-log) a live session.
      await Promise.resolve();
      if (renew) return (await this.deps.refreshToken()) ?? this.deps.getToken();
      return this.deps.getToken() ?? (await this.deps.refreshToken());
    } catch {
      return this.deps.getToken();
    }
  }

  private async open(): Promise<void> {
    const gen = this.generation;
    this.pendingOpen = gen;
    const token = await this.resolveToken();
    // Superseded (paused, retried or disposed) while waiting for the token.
    if (this.disposed || this.pendingOpen !== gen || this.generation !== gen) return;
    this.pendingOpen = null;
    if (!wantsSocket(this.state.phase) || this.socket) return;
    if (!token) {
      this.dispatch({ type: 'no-token', now: this.deps.now(), jitter: this.deps.random() });
      return;
    }

    let ws: LiveSocket;
    try {
      ws = this.deps.createSocket(wsUrl(`/live/${seg(this.cameraId)}`, { token }));
    } catch {
      this.dispatch({ type: 'closed', code: 1006, now: this.deps.now(), jitter: this.deps.random() });
      return;
    }
    ws.binaryType = 'arraybuffer';
    this.socket = ws;
    this.meter.reset();

    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.dispatch({ type: 'opened' });
      this.sendSettings();
    };
    ws.onmessage = (e) => {
      if (this.socket === ws) this.handleMessage(e.data);
    };
    // An error is always followed by a close event, which drives the reconnect.
    ws.onerror = () => undefined;
    ws.onclose = (e) => {
      if (this.socket !== ws) return;
      this.socket = null;
      this.generation += 1;
      this.decoding = null;
      this.dispatch({ type: 'closed', code: e.code, now: this.deps.now(), jitter: this.deps.random() });
    };
  }

  private handleMessage(data: unknown): void {
    if (typeof data === 'string') {
      const status = parseLiveStatus(data);
      if (status) this.dispatch({ type: 'status', state: status.state, message: status.message, now: this.deps.now() });
      return;
    }
    if (!(data instanceof ArrayBuffer) && !ArrayBuffer.isView(data)) return;
    // Never queue frames: while one decodes, newer ones are dropped (the server only sends the latest).
    if (this.decoding !== null) {
      this.droppedFrames += 1;
      return;
    }
    let frame: ParsedLiveFrame;
    try {
      frame = parseLiveFrame(data);
    } catch {
      this.invalidFrames += 1;
      return;
    }
    this.meter.record(this.deps.now());
    const gen = this.generation;
    const token = ++this.decodeSeq;
    this.decoding = token;
    this.deps.decode(frame.jpeg).then(
      (image) => {
        if (this.decoding === token) this.decoding = null;
        if (this.disposed || gen !== this.generation) {
          image.close();
          return;
        }
        this.lastMeta = frame.meta;
        this.dispatch({ type: 'frame', now: this.deps.now() });
        try {
          this.callbacks.onFrame({ image, meta: frame.meta });
        } catch {
          image.close();
        }
      },
      () => {
        if (this.decoding === token) this.decoding = null;
        this.invalidFrames += 1;
      },
    );
  }

  private sendSettings(): void {
    const ws = this.socket;
    if (!ws || ws.readyState !== WS_OPEN || !this.settings) return;
    const message: LiveSettingsMessage = { type: 'settings', fps: this.settings.fps, width: this.settings.width };
    try {
      ws.send(JSON.stringify(message));
    } catch {
      /* the socket is closing; settings are re-sent after the reconnect */
    }
  }

  private dropSocket(): void {
    this.generation += 1;
    this.pendingOpen = null;
    this.decoding = null;
    const ws = this.socket;
    this.socket = null;
    if (!ws) return;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
    if (ws.readyState === WS_CONNECTING) {
      // Closing a socket that is still connecting makes browsers log an error; close it once open.
      ws.onopen = () => ws.close(1000, 'client closed');
    } else {
      ws.onopen = null;
      if (ws.readyState === WS_OPEN) ws.close(1000, 'client closed');
    }
  }

  private ensureTick(): void {
    if (this.tickTimer !== null) return;
    this.tickTimer = window.setInterval(() => this.dispatch({ type: 'tick', now: this.deps.now() }), TICK_MS);
  }

  private clearTick(): void {
    if (this.tickTimer !== null) window.clearInterval(this.tickTimer);
    this.tickTimer = null;
  }

  private clearReconnect(): void {
    if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.reconnectFor = null;
  }
}
