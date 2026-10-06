/**
 * Pure geometry and text helpers for the live overlays. Overlay coordinates are normalized to the
 * camera frame ([0, 1], y down) and are mapped onto the rectangle the frame is drawn into, which
 * is letterboxed inside the canvas so the picture keeps its aspect ratio.
 */
import type { ActivityState, LiveTrack, PersonRole } from '@/contracts';
import { lineNormal } from '@/lib/geometry';

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type Pt = [number, number];

/** Largest rectangle with the source aspect ratio that fits (centred) in the destination. */
export function fitContain(srcWidth: number, srcHeight: number, dstWidth: number, dstHeight: number): Rect {
  const width = Math.max(0, dstWidth);
  const height = Math.max(0, dstHeight);
  if (!(srcWidth > 0) || !(srcHeight > 0) || width === 0 || height === 0) return { x: 0, y: 0, width, height };
  const scale = Math.min(width / srcWidth, height / srcHeight);
  const w = srcWidth * scale;
  const h = srcHeight * scale;
  return { x: (width - w) / 2, y: (height - h) / 2, width: w, height: h };
}

/** Normalized point → canvas pixels inside the drawn image rectangle. */
export function mapPoint(rect: Rect, p: readonly number[]): Pt {
  return [rect.x + (p[0] ?? 0) * rect.width, rect.y + (p[1] ?? 0) * rect.height];
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** Normalized `xyxy` box → canvas rectangle (corners may come in any order; clamped to the frame). */
export function mapBox(rect: Rect, bbox: readonly number[]): Rect {
  const [ax = 0, ay = 0, bx = 0, by = 0] = bbox;
  const x1 = clamp01(Math.min(ax, bx));
  const y1 = clamp01(Math.min(ay, by));
  const x2 = clamp01(Math.max(ax, bx));
  const y2 = clamp01(Math.max(ay, by));
  return { x: rect.x + x1 * rect.width, y: rect.y + y1 * rect.height, width: (x2 - x1) * rect.width, height: (y2 - y1) * rect.height };
}

export interface Size {
  width: number;
  height: number;
}

/**
 * Where a label of `size` goes for a box: just above its top-left corner, or inside the top edge
 * when there is no room above; always kept inside `bounds` so it never leaves the picture.
 */
export function placeBoxLabel(box: Rect, size: Size, bounds: Rect, gap: number): { x: number; y: number } {
  let y = box.y - gap - size.height;
  if (y < bounds.y) y = box.y + gap;
  const maxX = bounds.x + bounds.width - size.width;
  const maxY = bounds.y + bounds.height - size.height;
  return { x: Math.max(bounds.x, Math.min(box.x, maxX)), y: Math.max(bounds.y, Math.min(y, maxY)) };
}

/** A label centred on a point, kept inside `bounds`. */
export function placeCenteredLabel(center: Pt, size: Size, bounds: Rect): { x: number; y: number } {
  const maxX = bounds.x + bounds.width - size.width;
  const maxY = bounds.y + bounds.height - size.height;
  return {
    x: Math.max(bounds.x, Math.min(center[0] - size.width / 2, maxX)),
    y: Math.max(bounds.y, Math.min(center[1] - size.height / 2, maxY)),
  };
}

export interface LineArrow {
  /** Midpoint of A→B (arrow tail). */
  from: Pt;
  /** Arrow tip on the "in" side. */
  tip: Pt;
  /** The two back corners of the arrow head. */
  head: [Pt, Pt];
  /** Unit normal pointing to the "in" side. */
  normal: Pt;
}

/** Direction arrow of an entrance line, computed in canvas pixels so it looks perpendicular. */
export function entranceArrow(a: Pt, b: Pt, inSide: 'left' | 'right', length: number, headSize: number): LineArrow {
  const from: Pt = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  const n = lineNormal(a, b, inSide);
  const tip: Pt = [from[0] + n[0] * length, from[1] + n[1] * length];
  const back: Pt = [tip[0] - n[0] * headSize, tip[1] - n[1] * headSize];
  const half = headSize * 0.6;
  // Perpendicular to the normal = along the line.
  const head: [Pt, Pt] = [
    [back[0] - n[1] * half, back[1] + n[0] * half],
    [back[0] + n[1] * half, back[1] - n[0] * half],
  ];
  return { from, tip, head, normal: n };
}

export interface TrackLabelText {
  role: Record<PersonRole, string>;
  state: Record<ActivityState, string>;
}

/**
 * "Staff · walking" / "Staf · berjalan": the role always comes first, so role is never conveyed
 * by colour alone. Unknown activity states are left out.
 */
export function trackLabel(track: Pick<LiveTrack, 'role' | 'state'>, text: TrackLabelText, locale: string): string {
  const role = text.role[track.role] ?? text.role.unknown;
  if (!track.state || track.state === 'unknown') return role;
  const state = text.state[track.state];
  return state ? `${role} · ${state.toLocaleLowerCase(locale)}` : role;
}

/** "Bar · 3" — the live head-count is appended when the frame reports one. */
export function zoneLabel(name: string, count: number | undefined, formatCount: (n: number) => string): string {
  return typeof count === 'number' && Number.isFinite(count) ? `${name} · ${formatCount(count)}` : name;
}

/** `#RRGGBB` (or `#RGB`) + alpha → `rgba()`; anything else falls back to a neutral grey. */
export function hexToRgba(hex: string, alpha: number): string {
  const raw = hex.trim().replace(/^#/, '');
  const full = /^[0-9a-f]{3}$/i.test(raw) ? raw.replace(/./g, (c) => c + c) : raw;
  const a = Math.min(1, Math.max(0, alpha));
  if (!/^[0-9a-f]{6}$/i.test(full)) return `rgba(154, 152, 143, ${a})`;
  const n = parseInt(full, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

/** Label font size in CSS px for a picture `cssWidth` wide (bigger tiles get bigger labels). */
export function labelFontSize(cssWidth: number): number {
  return Math.min(15, Math.max(11, cssWidth / 70));
}
