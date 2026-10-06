import { describe, expect, it } from 'vitest';
import { entranceArrow, fitContain, mapBox, mapPoint, trackLabel, zoneLabel } from './overlay';
import {
  classifyClose,
  clampPage,
  INITIAL_LIVE_STATE,
  MAX_AUTH_FAILURES,
  pageAfterLayoutChange,
  pageCount,
  pageItems,
  parseLayout,
  parseOverlays,
  reduceLiveStream,
  sortCameras,
  STALL_AFTER_MS,
  type LiveStreamState,
} from './liveStream';

const connecting: LiveStreamState = reduceLiveStream(INITIAL_LIVE_STATE, { type: 'retry' });

describe('live stream state machine', () => {
  it('goes live on the first frame and stalls without frames', () => {
    const live = reduceLiveStream(connecting, { type: 'frame', now: 1000 });
    expect(live.phase).toBe('live');
    expect(reduceLiveStream(live, { type: 'tick', now: 1000 + STALL_AFTER_MS - 1 }).phase).toBe('live');
    expect(reduceLiveStream(live, { type: 'tick', now: 1000 + STALL_AFTER_MS + 1 }).phase).toBe('stalled');
  });

  it('shows server-reported states with their message', () => {
    const s = reduceLiveStream(connecting, { type: 'status', state: 'edge_offline', message: 'Edge box offline', now: 0 });
    expect(s).toMatchObject({ phase: 'edge_offline', message: 'Edge box offline' });
  });

  it('reconnects with backoff after transient closes', () => {
    const s = reduceLiveStream(connecting, { type: 'closed', code: 1006, now: 10_000, jitter: 0.5 });
    expect(s.phase).toBe('reconnecting');
    expect(s.retryAt).toBe(11_000);
    const again = reduceLiveStream({ ...s, phase: 'connecting' }, { type: 'closed', code: 1006, now: 20_000, jitter: 0.5 });
    expect(again.retryAt).toBe(22_000);
  });

  it('renews the token after auth closes and gives up after repeated failures', () => {
    let s = reduceLiveStream(connecting, { type: 'closed', code: 4401, now: 0, jitter: 0.5 });
    expect(s).toMatchObject({ phase: 'reconnecting', refreshToken: true });
    for (let i = 1; i < MAX_AUTH_FAILURES; i += 1) s = reduceLiveStream({ ...s, phase: 'connecting' }, { type: 'closed', code: 4401, now: 0, jitter: 0.5 });
    expect(s).toMatchObject({ phase: 'failed', failure: 'unauthorized' });
    expect(reduceLiveStream(connecting, { type: 'closed', code: 4404, now: 0, jitter: 0.5 })).toMatchObject({ phase: 'failed', failure: 'not_found' });
  });

  it('pauses and ignores the close it caused', () => {
    const paused = reduceLiveStream(reduceLiveStream(connecting, { type: 'frame', now: 0 }), { type: 'pause' });
    expect(paused.phase).toBe('paused');
    expect(reduceLiveStream(paused, { type: 'closed', code: 1000, now: 0, jitter: 0 })).toBe(paused);
    expect(reduceLiveStream(paused, { type: 'connect' }).phase).toBe('connecting');
  });

  it('classifies close codes', () => {
    expect(classifyClose(4401)).toBe('auth');
    expect(classifyClose(1008)).toBe('auth');
    expect(classifyClose(4403)).toBe('forbidden');
    expect(classifyClose(4404)).toBe('not_found');
    expect(classifyClose(1006)).toBe('transient');
  });
});

describe('grid helpers', () => {
  it('parses persisted settings defensively', () => {
    expect(parseLayout('9')).toBe('9');
    expect(parseLayout(4)).toBe('4');
    expect(parseLayout('16')).toBe('4');
    expect(parseOverlays({ zones: false })).toMatchObject({ zones: false, boxes: true, labels: true });
  });

  it('paginates and keeps the first camera visible after a layout change', () => {
    const items = Array.from({ length: 10 }, (_, i) => i);
    expect(pageCount(10, 4)).toBe(3);
    expect(pageItems(items, 2, 4)).toEqual([8, 9]);
    expect(clampPage(7, 10, 4)).toBe(2);
    expect(pageAfterLayoutChange(2, 4, 9)).toBe(0);
    expect(pageAfterLayoutChange(1, 9, 1)).toBe(9);
  });

  it('sorts enabled cameras first, then by natural name', () => {
    const sorted = sortCameras([
      { name: 'CAM-10', enabled: true },
      { name: 'CAM-2', enabled: true },
      { name: 'CAM-1', enabled: false },
    ]);
    expect(sorted.map((c) => c.name)).toEqual(['CAM-2', 'CAM-10', 'CAM-1']);
  });
});

describe('overlay geometry', () => {
  it('letterboxes the frame and maps normalized coordinates', () => {
    const rect = fitContain(1600, 900, 800, 600);
    expect(rect).toEqual({ x: 0, y: 75, width: 800, height: 450 });
    expect(mapPoint(rect, [0.5, 0.5])).toEqual([400, 300]);
    expect(mapBox(rect, [0.75, 1.2, 0.25, 0])).toEqual({ x: 200, y: 75, width: 400, height: 450 });
  });

  it('points the entrance arrow to the in side (screen convention, y down)', () => {
    const arrow = entranceArrow([0, 100], [200, 100], 'right', 30, 8);
    expect(arrow.from).toEqual([100, 100]);
    expect(arrow.tip[0]).toBeCloseTo(100);
    expect(arrow.tip[1]).toBeCloseTo(130);
  });

  it('labels people with role first and zones with counts', () => {
    const text = {
      role: { employee: 'Staff', customer: 'Customer', unknown: 'Person' },
      state: { walking: 'Walking' } as never,
    };
    expect(trackLabel({ role: 'employee', state: 'walking' }, text, 'en-GB')).toBe('Staff · walking');
    expect(trackLabel({ role: 'customer', state: 'unknown' }, text, 'en-GB')).toBe('Customer');
    expect(zoneLabel('Bar', 3, String)).toBe('Bar · 3');
    expect(zoneLabel('Bar', undefined, String)).toBe('Bar');
  });
});
