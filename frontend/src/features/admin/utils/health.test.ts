import { describe, expect, it } from 'vitest';
import type { CameraHealthRow, HealthOverviewStore } from '@/api/types';
import { cameraNeedsAttention, healthTotals, isOutboxStale, latencyWithinGoal, sortCameraHealth } from './health';

const cam = (partial: Partial<CameraHealthRow>): CameraHealthRow => ({
  camera_id: 'c',
  camera_name: 'Cam',
  store_id: 's1',
  store_name: 'Kemang',
  status: 'online',
  input_fps: 10,
  analysis_fps: 5,
  width: 1920,
  height: 1080,
  last_frame_at: null,
  flags: [],
  brightness: null,
  sharpness: null,
  drift_score: null,
  reconnects: 0,
  error: null,
  ...partial,
});

const store = (partial: Partial<HealthOverviewStore>): HealthOverviewStore => ({
  store_id: 's1',
  store_name: 'Kemang',
  edge: null,
  cameras: { total: 4, online: 3, degraded: 1, offline: 0 },
  outbox_depth: 0,
  outbox_oldest_age_seconds: 0,
  last_seen_at: null,
  ...partial,
});

describe('health helpers', () => {
  it('flags outboxes older than one hour', () => {
    expect(isOutboxStale(3600)).toBe(false);
    expect(isOutboxStale(3601)).toBe(true);
    expect(isOutboxStale(null)).toBe(false);
  });

  it('detects cameras that need attention', () => {
    expect(cameraNeedsAttention(cam({}))).toBe(false);
    expect(cameraNeedsAttention(cam({ status: 'degraded' }))).toBe(true);
    expect(cameraNeedsAttention(cam({ flags: ['low_light'] }))).toBe(true);
    expect(cameraNeedsAttention(cam({ error: 'rtsp timeout' }))).toBe(true);
    expect(cameraNeedsAttention(cam({ status: 'disabled' }))).toBe(false);
  });

  it('sorts problems first, then by severity, store and name', () => {
    const rows = [
      cam({ camera_id: '1', camera_name: 'B', status: 'online' }),
      cam({ camera_id: '2', camera_name: 'A', status: 'degraded' }),
      cam({ camera_id: '3', camera_name: 'C', status: 'offline' }),
      cam({ camera_id: '4', camera_name: 'A', status: 'online' }),
      cam({ camera_id: '5', camera_name: 'D', status: 'online', flags: ['moved'] }),
    ];
    expect(sortCameraHealth(rows).map((r) => r.camera_id)).toEqual(['3', '2', '5', '4', '1']);
  });

  it('sums store totals', () => {
    const totals = healthTotals([
      store({}),
      store({ store_id: 's2', outbox_oldest_age_seconds: 7200, cameras: { total: 2, online: 0, degraded: 0, offline: 2 } }),
    ]);
    expect(totals).toEqual({ stores: 2, edgesOnline: 0, staleOutboxes: 1, cameras: { total: 6, online: 3, degraded: 1, offline: 2 } });
  });

  it('compares latency with the PRD goal', () => {
    expect(latencyWithinGoal(null)).toBeNull();
    expect(latencyWithinGoal(9_500)).toBe(true);
    expect(latencyWithinGoal(12_000)).toBe(false);
  });
});
