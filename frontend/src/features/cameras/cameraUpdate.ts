/** Builds the PATCH body of the edit-camera dialog: only fields that actually changed. */
import type { Camera, CameraUpdate } from '@/api/types';
import { parseFps, type CameraSettings } from './cameraSettings';

function sameSet(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  const set = new Set(b);
  return a.every((v) => set.has(v));
}

export function cameraUpdateBody(
  camera: Pick<Camera, 'name' | 'floor_id' | 'enabled' | 'analysis_fps' | 'ptz' | 'overlaps_with'>,
  settings: CameraSettings,
  overlaps: readonly string[],
  newStreamUrl: string,
): CameraUpdate {
  const body: CameraUpdate = {};
  const name = settings.name.trim();
  if (name && name !== camera.name) body.name = name;
  const floorId = settings.floorId || null;
  if (floorId !== camera.floor_id) body.floor_id = floorId;
  if (settings.enabled !== camera.enabled) body.enabled = settings.enabled;
  const fps = parseFps(settings.analysisFps);
  if (fps !== null && fps !== camera.analysis_fps) body.analysis_fps = fps;
  if (settings.ptz !== camera.ptz) body.ptz = settings.ptz;
  if (!sameSet(overlaps, camera.overlaps_with)) body.overlaps_with = [...overlaps];
  const url = newStreamUrl.trim();
  if (url) body.stream_url = url;
  return body;
}

/** True when changing the floor will drop the camera's calibration (the backend clears it). */
export function floorChangeClearsCalibration(camera: Pick<Camera, 'floor_id' | 'calibration'>, body: CameraUpdate): boolean {
  return Boolean(camera.calibration) && body.floor_id !== undefined && body.floor_id !== camera.calibration?.floor_id;
}
