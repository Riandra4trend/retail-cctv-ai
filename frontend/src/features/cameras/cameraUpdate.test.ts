import { describe, expect, it } from 'vitest';
import type { Calibration } from '@/api/types';
import { cameraUpdateBody, floorChangeClearsCalibration } from './cameraUpdate';

const CAMERA = {
  name: 'Entrance',
  floor_id: 'floor-1',
  enabled: true,
  analysis_fps: 5,
  ptz: false,
  overlaps_with: ['cam-2', 'cam-3'],
};
const SETTINGS = { name: 'Entrance', floorId: 'floor-1', enabled: true, analysisFps: '5', ptz: false };

const CALIBRATION: Calibration = {
  floor_id: 'floor-1',
  image_points: [],
  floor_points: [],
  homography: [],
  rmse_m: 0.1,
  point_errors_m: [],
  warnings: [],
  calibrated_at: null,
  calibrated_by: null,
};

describe('cameraUpdateBody', () => {
  it('is empty when nothing changed (overlap order does not matter)', () => {
    expect(cameraUpdateBody(CAMERA, SETTINGS, ['cam-3', 'cam-2'], '  ')).toEqual({});
  });

  it('contains only the changed fields', () => {
    expect(
      cameraUpdateBody(CAMERA, { name: ' Door ', floorId: '', enabled: false, analysisFps: '8', ptz: true }, ['cam-2'], ' rtsp://h/x '),
    ).toEqual({
      name: 'Door',
      floor_id: null,
      enabled: false,
      analysis_fps: 8,
      ptz: true,
      overlaps_with: ['cam-2'],
      stream_url: 'rtsp://h/x',
    });
  });

  it('never sends an empty name or an unparsable fps', () => {
    expect(cameraUpdateBody(CAMERA, { ...SETTINGS, name: '  ', analysisFps: 'abc' }, CAMERA.overlaps_with, '')).toEqual({});
  });
});

describe('floorChangeClearsCalibration', () => {
  it('warns only when a calibrated camera moves to another floor', () => {
    expect(floorChangeClearsCalibration({ floor_id: 'floor-1', calibration: CALIBRATION }, { floor_id: 'floor-2' })).toBe(true);
    expect(floorChangeClearsCalibration({ floor_id: 'floor-1', calibration: CALIBRATION }, { floor_id: null })).toBe(true);
    expect(floorChangeClearsCalibration({ floor_id: 'floor-1', calibration: CALIBRATION }, { name: 'x' })).toBe(false);
    expect(floorChangeClearsCalibration({ floor_id: 'floor-1', calibration: null }, { floor_id: 'floor-2' })).toBe(false);
  });
});
