import { describe, expect, it } from 'vitest';
import { NOT_SET } from '@/lib/format';
import { aspectOf, formatResolution, statusCounts, suggestedDeviceName } from './cameraFormat';

describe('camera format helpers', () => {
  it('formats resolutions', () => {
    expect(formatResolution(1920, 1080)).toBe('1920×1080');
    expect(formatResolution(null, 1080)).toBe(NOT_SET);
  });

  it('suggests a device name', () => {
    expect(suggestedDeviceName({ name: ' Entrance ', manufacturer: 'Hikvision', model: 'DS-2CD', address: '10.0.0.2' })).toBe('Entrance');
    expect(suggestedDeviceName({ name: null, manufacturer: 'Hikvision', model: 'DS-2CD', address: '10.0.0.2' })).toBe('Hikvision DS-2CD');
    expect(suggestedDeviceName({ name: '', manufacturer: null, model: null, address: '10.0.0.2' })).toBe('10.0.0.2');
  });

  it('counts statuses', () => {
    expect(statusCounts([{ status: 'online' }, { status: 'online' }, { status: 'offline' }, { status: 'disabled' }])).toEqual({
      online: 2,
      degraded: 0,
      offline: 1,
      other: 1,
    });
  });

  it('picks the first known aspect ratio', () => {
    expect(aspectOf([0, 0], [1280, 720])).toBeCloseTo(16 / 9);
    expect(aspectOf([640, 480])).toBeCloseTo(4 / 3);
    expect(aspectOf([null, null])).toBeCloseTo(16 / 9);
  });
});
