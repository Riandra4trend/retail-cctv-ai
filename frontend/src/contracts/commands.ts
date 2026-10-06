/** Mirror of the parts of `contracts/cctv_contracts/commands.py` exposed through the API. */

/** ONVIF device found on the store LAN (CV-FR-01). */
export interface DiscoveredCamera {
  address: string;
  xaddr: string | null;
  manufacturer: string | null;
  model: string | null;
  name: string | null;
  hardware: string | null;
  /** RTSP URIs per media profile */
  stream_urls: string[];
  requires_auth: boolean;
}

export interface ProbeResult {
  ok: boolean;
  width: number | null;
  height: number | null;
  fps: number | null;
  codec: string | null;
  error: string | null;
  snapshot_jpeg_b64: string | null;
}

export const DISCOVER_TIMEOUT = { min: 1, max: 30, default: 4 } as const;
export const PROBE_URL_LENGTH = { min: 6, max: 2048 } as const;
