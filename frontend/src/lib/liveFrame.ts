/**
 * Live view wire format (docs/api.md §8): each binary WebSocket message is
 * `[uint32 big-endian N][N bytes UTF-8 JSON LiveFrameMeta][JPEG bytes]`; text messages are
 * status updates `{ type: "status", state, message }`.
 */
import type { LiveFrameMeta, LiveTrack } from '@/contracts';
import type { LiveStatusMessage, LiveStatusState } from '@/api/types';

export class LiveFrameError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'LiveFrameError';
  }
}

export interface ParsedLiveFrame {
  meta: LiveFrameMeta;
  jpeg: Uint8Array;
}

const decoder = new TextDecoder('utf-8', { fatal: true });
const encoder = new TextEncoder();

function asBytes(data: ArrayBuffer | ArrayBufferView): Uint8Array {
  if (data instanceof Uint8Array) return data;
  if (ArrayBuffer.isView(data)) return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  return new Uint8Array(data);
}

function num(v: unknown, fallback: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback;
}

function normalizeTrack(raw: unknown): LiveTrack | null {
  if (!raw || typeof raw !== 'object') return null;
  const t = raw as Record<string, unknown>;
  const bbox = t.bbox;
  if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every((v) => typeof v === 'number' && Number.isFinite(v))) {
    return null;
  }
  return {
    track_id: String(t.track_id ?? ''),
    bbox: bbox as [number, number, number, number],
    role: t.role === 'employee' || t.role === 'customer' ? t.role : 'unknown',
    role_confidence: num(t.role_confidence, 0),
    state: (typeof t.state === 'string' ? t.state : 'unknown') as LiveTrack['state'],
    phone: t.phone === true,
    zone_ids: Array.isArray(t.zone_ids) ? t.zone_ids.map(String) : [],
    outside_assigned_zone: typeof t.outside_assigned_zone === 'boolean' ? t.outside_assigned_zone : null,
  };
}

/** Parses one binary live frame. Throws {@link LiveFrameError} for malformed input. */
export function parseLiveFrame(data: ArrayBuffer | ArrayBufferView): ParsedLiveFrame {
  const bytes = asBytes(data);
  if (bytes.byteLength < 4) throw new LiveFrameError('frame shorter than its length prefix');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const n = view.getUint32(0, false);
  if (n === 0 || 4 + n > bytes.byteLength) throw new LiveFrameError(`invalid metadata length ${n}`);

  let raw: unknown;
  try {
    raw = JSON.parse(decoder.decode(bytes.subarray(4, 4 + n)));
  } catch {
    throw new LiveFrameError('metadata is not valid UTF-8 JSON');
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new LiveFrameError('metadata must be an object');
  const m = raw as Record<string, unknown>;
  if (typeof m.camera_id !== 'string') throw new LiveFrameError('metadata.camera_id is missing');

  const jpeg = bytes.subarray(4 + n);
  if (jpeg.byteLength === 0) throw new LiveFrameError('frame has no image data');

  const zoneCounts: Record<string, number> = {};
  if (m.zone_counts && typeof m.zone_counts === 'object' && !Array.isArray(m.zone_counts)) {
    for (const [k, v] of Object.entries(m.zone_counts as Record<string, unknown>)) {
      if (typeof v === 'number' && Number.isFinite(v)) zoneCounts[k] = v;
    }
  }

  const meta: LiveFrameMeta = {
    camera_id: m.camera_id,
    ts: typeof m.ts === 'string' ? m.ts : new Date().toISOString(),
    width: num(m.width, 0),
    height: num(m.height, 0),
    seq: num(m.seq, 0),
    tracks: Array.isArray(m.tracks) ? m.tracks.map(normalizeTrack).filter((t): t is LiveTrack => t !== null) : [],
    zone_counts: zoneCounts,
  };
  return { meta, jpeg };
}

/** Builds a frame in the wire format (used by tests and local tooling). */
export function encodeLiveFrame(meta: unknown, jpeg: Uint8Array): Uint8Array {
  const json = encoder.encode(JSON.stringify(meta));
  const out = new Uint8Array(4 + json.byteLength + jpeg.byteLength);
  new DataView(out.buffer).setUint32(0, json.byteLength, false);
  out.set(json, 4);
  out.set(jpeg, 4 + json.byteLength);
  return out;
}

const STATUS_STATES: readonly LiveStatusState[] = ['connecting', 'live', 'edge_offline', 'camera_offline', 'error'];

/** Parses a text status message; returns `null` for anything else. */
export function parseLiveStatus(text: string): LiveStatusMessage | null {
  try {
    const data = JSON.parse(text) as Record<string, unknown>;
    if (data?.type !== 'status' || !STATUS_STATES.includes(data.state as LiveStatusState)) return null;
    return {
      type: 'status',
      state: data.state as LiveStatusState,
      message: typeof data.message === 'string' ? data.message : null,
    };
  } catch {
    return null;
  }
}
