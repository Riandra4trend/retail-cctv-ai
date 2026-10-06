import { describe, expect, it } from 'vitest';
import { encodeLiveFrame, LiveFrameError, parseLiveFrame, parseLiveStatus } from './liveFrame';

const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9]);
const META = {
  camera_id: '6f1c2b1e-0000-4000-8000-000000000001',
  ts: '2026-10-05T03:00:00Z',
  width: 960,
  height: 540,
  seq: 42,
  tracks: [
    {
      track_id: 'cam1:7',
      bbox: [0.1, 0.2, 0.3, 0.9],
      role: 'employee',
      role_confidence: 0.92,
      state: 'walking',
      phone: true,
      zone_ids: ['z1'],
      outside_assigned_zone: false,
    },
  ],
  zone_counts: { z1: 3, z2: 0 },
};

describe('parseLiveFrame', () => {
  it('parses metadata and image bytes', () => {
    const frame = encodeLiveFrame(META, JPEG);
    const parsed = parseLiveFrame(frame.buffer as ArrayBuffer);
    expect(parsed.meta.camera_id).toBe(META.camera_id);
    expect(parsed.meta.seq).toBe(42);
    expect(parsed.meta.tracks).toHaveLength(1);
    expect(parsed.meta.tracks[0]?.phone).toBe(true);
    expect(parsed.meta.zone_counts).toEqual({ z1: 3, z2: 0 });
    expect(Array.from(parsed.jpeg)).toEqual(Array.from(JPEG));
  });

  it('accepts typed array views with an offset', () => {
    const frame = encodeLiveFrame(META, JPEG);
    const padded = new Uint8Array(frame.byteLength + 3);
    padded.set(frame, 3);
    const parsed = parseLiveFrame(padded.subarray(3));
    expect(parsed.meta.width).toBe(960);
    expect(parsed.jpeg.byteLength).toBe(JPEG.byteLength);
  });

  it('uses the big-endian length prefix', () => {
    const frame = encodeLiveFrame(META, JPEG);
    const n = new DataView(frame.buffer).getUint32(0, false);
    expect(n).toBe(new TextEncoder().encode(JSON.stringify(META)).byteLength);
  });

  it('defaults missing optional fields and drops malformed tracks', () => {
    const frame = encodeLiveFrame(
      { camera_id: 'c', tracks: [{ track_id: 'x', bbox: [0, 0, 1] }, { track_id: 'y', bbox: [0, 0, 0.5, 0.5] }] },
      JPEG,
    );
    const { meta } = parseLiveFrame(frame);
    expect(meta.tracks.map((t) => t.track_id)).toEqual(['y']);
    expect(meta.tracks[0]?.role).toBe('unknown');
    expect(meta.zone_counts).toEqual({});
    expect(meta.seq).toBe(0);
  });

  it('rejects malformed frames', () => {
    expect(() => parseLiveFrame(new Uint8Array([0, 0]))).toThrow(LiveFrameError);
    const bad = new Uint8Array(8);
    new DataView(bad.buffer).setUint32(0, 100, false);
    expect(() => parseLiveFrame(bad)).toThrow(/length/);
    const notJson = new Uint8Array([0, 0, 0, 2, 0x7b, 0x7b, 0xff, 0xd8]);
    expect(() => parseLiveFrame(notJson)).toThrow(/JSON/);
    expect(() => parseLiveFrame(encodeLiveFrame(META, new Uint8Array()))).toThrow(/image/);
    expect(() => parseLiveFrame(encodeLiveFrame({ seq: 1 }, JPEG))).toThrow(/camera_id/);
  });
});

describe('parseLiveStatus', () => {
  it('parses status messages', () => {
    expect(parseLiveStatus('{"type":"status","state":"live","message":null}')).toEqual({
      type: 'status',
      state: 'live',
      message: null,
    });
    expect(parseLiveStatus('{"type":"status","state":"edge_offline","message":"Edge box offline"}')?.message).toBe(
      'Edge box offline',
    );
  });

  it('ignores anything else', () => {
    expect(parseLiveStatus('not json')).toBeNull();
    expect(parseLiveStatus('{"type":"status","state":"dancing"}')).toBeNull();
    expect(parseLiveStatus('{"type":"pong"}')).toBeNull();
  });
});
