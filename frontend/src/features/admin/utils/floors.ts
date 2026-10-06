/** Floors and floor plans (docs/api.md §3; limits from the backend `FloorCreate` model). */
import type { Floor, FloorCreate, FloorUpdate } from '@/api/types';

export const PLAN_MIME_TYPES = ['image/png', 'image/jpeg', 'image/webp'] as const;
export const PLAN_ACCEPT = PLAN_MIME_TYPES.join(',');
/** `PUT /floors/{id}/plan` accepts files up to 10 MB. */
export const PLAN_MAX_BYTES = 10 * 1024 * 1024;
/** Image vs floor proportions may differ by up to 5 % before we warn. */
export const ASPECT_TOLERANCE = 0.05;

export const FLOOR_LIMITS = { nameMax: 200, levelMin: -20, levelMax: 200, sizeMax: 10_000 } as const;

export type PlanFileIssue = 'empty' | 'type' | 'size';

export function planFileIssue(file: { name: string; type: string; size: number }): PlanFileIssue | null {
  if (file.size <= 0) return 'empty';
  const type = file.type.toLowerCase();
  const okType = (PLAN_MIME_TYPES as readonly string[]).includes(type) || (!type && /\.(png|jpe?g|webp)$/i.test(file.name));
  if (!okType) return 'type';
  if (file.size > PLAN_MAX_BYTES) return 'size';
  return null;
}

/**
 * Relative difference between the image aspect ratio and the floor's metric aspect ratio
 * (0.1 = 10 %), or `null` when any dimension is unknown.
 */
export function aspectMismatch(
  pxWidth: number | null | undefined,
  pxHeight: number | null | undefined,
  widthM: number | null | undefined,
  heightM: number | null | undefined,
): number | null {
  const values = [pxWidth, pxHeight, widthM, heightM];
  if (values.some((v) => typeof v !== 'number' || !Number.isFinite(v) || v <= 0)) return null;
  const image = (pxWidth as number) / (pxHeight as number);
  const floor = (widthM as number) / (heightM as number);
  return Math.abs(image - floor) / floor;
}

export interface FloorDraft {
  name: string;
  level: string;
  width_m: string;
  height_m: string;
}

export interface FloorIssues {
  name?: 'required' | 'too_long';
  level?: 'integer' | 'range';
  width_m?: 'positive' | 'range';
  height_m?: 'positive' | 'range';
}

export function newFloorDraft(level = 0): FloorDraft {
  return { name: '', level: String(level), width_m: '', height_m: '' };
}

export function floorToDraft(f: Floor): FloorDraft {
  return { name: f.name, level: String(f.level), width_m: String(f.width_m), height_m: String(f.height_m) };
}

function sizeIssue(raw: string): 'positive' | 'range' | undefined {
  const value = raw.trim() === '' ? Number.NaN : Number(raw);
  if (!Number.isFinite(value) || value <= 0) return 'positive';
  if (value > FLOOR_LIMITS.sizeMax) return 'range';
  return undefined;
}

export function validateFloorDraft(d: FloorDraft): FloorIssues {
  const issues: FloorIssues = {};
  const name = d.name.trim();
  if (!name) issues.name = 'required';
  else if (name.length > FLOOR_LIMITS.nameMax) issues.name = 'too_long';

  const level = d.level.trim();
  if (!/^-?\d+$/.test(level)) issues.level = 'integer';
  else if (Number(level) < FLOOR_LIMITS.levelMin || Number(level) > FLOOR_LIMITS.levelMax) issues.level = 'range';

  const w = sizeIssue(d.width_m);
  if (w) issues.width_m = w;
  const h = sizeIssue(d.height_m);
  if (h) issues.height_m = h;
  return issues;
}

export function buildFloorCreate(d: FloorDraft): FloorCreate {
  return { name: d.name.trim(), level: Number(d.level.trim()), width_m: Number(d.width_m), height_m: Number(d.height_m) };
}

export function buildFloorUpdate(f: Floor, d: FloorDraft): FloorUpdate | null {
  const next = buildFloorCreate(d);
  const body: FloorUpdate = {};
  if (next.name !== f.name) body.name = next.name;
  if (next.level !== f.level) body.level = next.level;
  if (next.width_m !== f.width_m) body.width_m = next.width_m;
  if (next.height_m !== f.height_m) body.height_m = next.height_m;
  return Object.keys(body).length > 0 ? body : null;
}
