/** Mirror of the parts of `contracts/cctv_contracts/messages.py` the web app sees. */
import type { ActivityState, CameraHealthFlag, CameraStatus, PersonRole } from './enums';

type UUID = string;
type ISODate = string;

/** One tracked person in a live frame (never persisted). */
export interface LiveTrack {
  track_id: string;
  /** normalized xyxy */
  bbox: [number, number, number, number];
  role: PersonRole;
  role_confidence: number;
  state: ActivityState;
  phone: boolean;
  zone_ids: UUID[];
  outside_assigned_zone: boolean | null;
}

/** JSON header of each binary live frame: `[uint32 BE len][LiveFrameMeta JSON][JPEG]`. */
export interface LiveFrameMeta {
  camera_id: UUID;
  ts: ISODate;
  width: number;
  height: number;
  seq: number;
  tracks: LiveTrack[];
  /** zone id -> people */
  zone_counts: Record<string, number>;
}

export interface CameraHealth {
  camera_id: UUID;
  status: CameraStatus;
  input_fps: number | null;
  analysis_fps: number | null;
  width: number | null;
  height: number | null;
  codec: string | null;
  last_frame_at: ISODate | null;
  flags: CameraHealthFlag[];
  brightness: number | null;
  sharpness: number | null;
  drift_score: number | null;
  reconnects: number;
  error: string | null;
}

export interface DeviceHealth {
  version: string;
  config_version: string | null;
  uptime_seconds: number;
  cpu_pct: number | null;
  mem_pct: number | null;
  disk_free_gb: number | null;
  gpu_util_pct: number | null;
  gpu_mem_pct: number | null;
  gpu_temp_c: number | null;
  pipeline_fps: number | null;
  inference_ms_p50: number | null;
  inference_ms_p95: number | null;
  outbox_depth: number;
  outbox_oldest_age_seconds: number;
  outbox_dropped: number;
  config_error: string | null;
}
