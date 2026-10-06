/** Small display helpers shared by the camera pages. */
import type { Camera, Floor, Locale } from '@/api/types';
import type { DiscoveredCamera } from '@/contracts';
import { EMPTY, formatNumber } from '@/lib/format';

export function formatFps(value: number | null | undefined, lang: Locale): string {
  return formatNumber(value, lang, { maximumFractionDigits: 1 });
}

/** `1920×1080`, or an em dash when unknown. */
export function formatResolution(width: number | null | undefined, height: number | null | undefined): string {
  return width && height ? `${width}×${height}` : EMPTY;
}

export function floorLabel(floors: readonly Floor[] | undefined, floorId: string | null | undefined): string | null {
  if (!floorId) return null;
  return floors?.find((f) => f.id === floorId)?.name ?? null;
}

/** Name suggested for a discovered ONVIF device: its name, else manufacturer + model, else the address. */
export function suggestedDeviceName(device: Pick<DiscoveredCamera, 'name' | 'manufacturer' | 'model' | 'address'>): string {
  const name = device.name?.trim();
  if (name) return name;
  const makeModel = [device.manufacturer, device.model]
    .map((v) => v?.trim())
    .filter(Boolean)
    .join(' ');
  return makeModel || device.address;
}

/** Counts per status for the list summary. */
export function statusCounts(cameras: readonly Pick<Camera, 'status'>[]): Record<'online' | 'degraded' | 'offline' | 'other', number> {
  const out = { online: 0, degraded: 0, offline: 0, other: 0 };
  for (const c of cameras) {
    if (c.status === 'online' || c.status === 'degraded' || c.status === 'offline') out[c.status] += 1;
    else out.other += 1;
  }
  return out;
}

/** Aspect ratio from known dimensions (falls back to 16:9). */
export function aspectOf(...candidates: [number | null | undefined, number | null | undefined][]): number {
  for (const [w, h] of candidates) {
    if (w && h && w > 0 && h > 0) return w / h;
  }
  return 16 / 9;
}
