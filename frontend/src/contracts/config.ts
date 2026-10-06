/** Field bounds from `contracts/cctv_contracts/config.py` used for client-side validation. */

export const ALLOWED_STREAM_SCHEMES = [
  'rtsp://',
  'rtsps://',
  'rtmp://',
  'http://',
  'https://',
  'file://',
  'sim://',
] as const;

export function hasAllowedStreamScheme(url: string): boolean {
  const lower = url.trim().toLowerCase();
  return ALLOWED_STREAM_SCHEMES.some((s) => lower.startsWith(s));
}

/** The UI offers 1-15 fps (the contract allows 0.5-15). */
export const ANALYSIS_FPS = { min: 1, max: 15, default: 5 } as const;
export const CAPACITY = { min: 1, max: 100_000 } as const;
export const SEATS = { min: 1, max: 100 } as const;
export const REQUIRED_STAFF = { min: 0, max: 100 } as const;
export const COUNTING_GROUP_MAX = 64;
export const FLOOR_SIZE_M = { min: 0.1, max: 10_000 } as const;
