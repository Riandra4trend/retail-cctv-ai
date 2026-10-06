/**
 * Canvas rendering of a live tile: the frame letterboxed into the canvas, then zones (polygons
 * and entrance lines with their direction arrow), person boxes coloured by role with a phone
 * marker and an "outside assigned zone" highlight, and finally all text labels on dark backings
 * so they stay legible on any picture. Everything is drawn in device pixels (`unit` = DPR).
 */
import type { Zone } from '@/api/types';
import { isLineZoneType, type LiveFrameMeta } from '@/contracts';
import { polygonCentroid } from '@/lib/geometry';
import { ROLE_COLORS } from '@/lib/palette';
import type { DecodedImage } from './decode';
import { DEFAULT_OVERLAYS, type OverlayToggles } from './liveStream';
import {
  entranceArrow,
  fitContain,
  hexToRgba,
  labelFontSize,
  mapBox,
  mapPoint,
  placeBoxLabel,
  placeCenteredLabel,
  trackLabel,
  zoneLabel,
  type Pt,
  type Rect,
  type TrackLabelText,
} from './overlay';

export interface OverlayText extends TrackLabelText {
  /** Tag for people outside their assigned zone. */
  outside: string;
  /** Label at the tip of an entrance line's arrow ("IN"). */
  inSide: string;
  /** BCP 47 locale for lower-casing activity names. */
  locale: string;
  formatCount: (n: number) => string;
}

export interface LiveScene {
  /** Canvas size in device pixels. */
  width: number;
  height: number;
  /** Device pixels per CSS pixel. */
  unit: number;
  image: DecodedImage | null;
  meta: LiveFrameMeta | null;
  zones: readonly Zone[];
  toggles: OverlayToggles;
  text: OverlayText;
}

export const VIDEO_BG = '#0f0f0e';
/** Bright red that reads on dark and light pictures (paired with a dash pattern and a text tag). */
export const OUTSIDE_STROKE = '#ff5c5c';
const OUTSIDE_TAG_BG = '#c62828';
const LABEL_BG = 'rgba(12, 12, 11, 0.82)';
const LABEL_FG = '#ffffff';
const HALO = 'rgba(0, 0, 0, 0.55)';
const FALLBACK_ZONE_COLOR = '#9a988f';
const FONT_STACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

interface LabelLine {
  text: string;
  bg: string;
  /** Colour stripe on the left (role or zone colour). */
  accent: string | null;
}

type PendingLabel = { kind: 'center'; at: Pt; line: LabelLine } | { kind: 'box'; box: Rect; lines: LabelLine[] };

function roundRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  ctx.beginPath();
  if (typeof ctx.roundRect === 'function') ctx.roundRect(x, y, w, h, r);
  else ctx.rect(x, y, w, h);
}

function polyline(ctx: CanvasRenderingContext2D, pts: readonly Pt[], close: boolean): void {
  ctx.beginPath();
  pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p[0], p[1]) : ctx.lineTo(p[0], p[1])));
  if (close) ctx.closePath();
}

function strokeWithHalo(ctx: CanvasRenderingContext2D, color: string, width: number, haloWidth: number): void {
  ctx.strokeStyle = HALO;
  ctx.lineWidth = haloWidth;
  ctx.stroke();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
}

function drawZones(ctx: CanvasRenderingContext2D, rect: Rect, scene: LiveScene, labels: PendingLabel[]): void {
  const u = scene.unit;
  const counts = scene.meta?.zone_counts ?? {};
  ctx.setLineDash([]);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  for (const zone of scene.zones) {
    if (!Array.isArray(zone.points) || zone.points.length < 2) continue;
    const color = hexToRgba(zone.color || FALLBACK_ZONE_COLOR, 1);
    const name = zoneLabel(zone.name, counts[zone.id], scene.text.formatCount);
    const pts = zone.points.map((p) => mapPoint(rect, p));
    if (isLineZoneType(zone.type)) {
      const a = pts[0]!;
      const b = pts[1]!;
      polyline(ctx, [a, b], false);
      strokeWithHalo(ctx, color, 3 * u, 5.5 * u);
      const arrow = entranceArrow(a, b, zone.in_side === 'left' ? 'left' : 'right', 28 * u, 10 * u);
      const shaftEnd: Pt = [arrow.tip[0] - arrow.normal[0] * 8 * u, arrow.tip[1] - arrow.normal[1] * 8 * u];
      polyline(ctx, [arrow.from, shaftEnd], false);
      strokeWithHalo(ctx, color, 2.5 * u, 5 * u);
      polyline(ctx, [arrow.tip, arrow.head[0], arrow.head[1]], true);
      ctx.strokeStyle = HALO;
      ctx.lineWidth = 2 * u;
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.fill();
      labels.push({
        kind: 'center',
        at: [arrow.tip[0] + arrow.normal[0] * 12 * u, arrow.tip[1] + arrow.normal[1] * 12 * u],
        line: { text: scene.text.inSide, bg: LABEL_BG, accent: color },
      });
      labels.push({
        kind: 'center',
        at: [arrow.from[0] - arrow.normal[0] * 18 * u, arrow.from[1] - arrow.normal[1] * 18 * u],
        line: { text: name, bg: LABEL_BG, accent: color },
      });
    } else {
      if (pts.length < 3) continue;
      polyline(ctx, pts, true);
      ctx.fillStyle = hexToRgba(zone.color || FALLBACK_ZONE_COLOR, 0.14);
      ctx.fill();
      strokeWithHalo(ctx, color, 2 * u, 4 * u);
      labels.push({ kind: 'center', at: mapPoint(rect, polygonCentroid(zone.points)), line: { text: name, bg: LABEL_BG, accent: color } });
    }
  }
}

function drawPhoneMarker(ctx: CanvasRenderingContext2D, box: Rect, bounds: Rect, u: number): void {
  const size = 18 * u;
  const pad = 3 * u;
  const inside = box.width >= size * 2 && box.height >= size * 2;
  const x = Math.max(bounds.x, Math.min(inside ? box.x + box.width - size - pad : box.x + box.width + pad, bounds.x + bounds.width - size));
  const y = Math.max(bounds.y, Math.min(inside ? box.y + pad : box.y, bounds.y + bounds.height - size));
  ctx.setLineDash([]);
  roundRectPath(ctx, x, y, size, size, 4 * u);
  ctx.fillStyle = LABEL_BG;
  ctx.fill();
  // Phone glyph (same shape as the `phone` icon).
  const w = 7.5 * u;
  const h = 12 * u;
  const gx = x + (size - w) / 2;
  const gy = y + (size - h) / 2;
  ctx.strokeStyle = LABEL_FG;
  ctx.lineWidth = 1.5 * u;
  roundRectPath(ctx, gx, gy, w, h, 1.5 * u);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(gx + w * 0.35, gy + h - 2.5 * u);
  ctx.lineTo(gx + w * 0.65, gy + h - 2.5 * u);
  ctx.stroke();
}

function drawTracks(ctx: CanvasRenderingContext2D, rect: Rect, scene: LiveScene, meta: LiveFrameMeta, labels: PendingLabel[]): void {
  const u = scene.unit;
  ctx.lineJoin = 'miter';
  for (const track of meta.tracks) {
    const box = mapBox(rect, track.bbox);
    if (box.width < 1 || box.height < 1) continue;
    const color = ROLE_COLORS[track.role] ?? ROLE_COLORS.unknown;
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.rect(box.x, box.y, box.width, box.height);
    strokeWithHalo(ctx, color, 2 * u, 4 * u);

    const outside = track.outside_assigned_zone === true;
    let labelBox = box;
    if (outside) {
      const pad = 4 * u;
      labelBox = { x: box.x - pad, y: box.y - pad, width: box.width + pad * 2, height: box.height + pad * 2 };
      ctx.beginPath();
      ctx.rect(labelBox.x, labelBox.y, labelBox.width, labelBox.height);
      ctx.strokeStyle = HALO;
      ctx.lineWidth = 5 * u;
      ctx.stroke();
      ctx.setLineDash([7 * u, 5 * u]);
      ctx.strokeStyle = OUTSIDE_STROKE;
      ctx.lineWidth = 3 * u;
      ctx.stroke();
      ctx.setLineDash([]);
    }
    if (track.phone) drawPhoneMarker(ctx, box, rect, u);

    const lines: LabelLine[] = [];
    if (outside) lines.push({ text: scene.text.outside, bg: OUTSIDE_TAG_BG, accent: null });
    lines.push({ text: trackLabel(track, scene.text, scene.text.locale), bg: LABEL_BG, accent: color });
    labels.push({ kind: 'box', box: labelBox, lines });
  }
}

/** Shortens `text` with an ellipsis until it fits `maxWidth`. */
function fitText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (maxWidth <= 0 || ctx.measureText(text).width <= maxWidth) return text;
  let lo = 0;
  let hi = text.length;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (ctx.measureText(`${text.slice(0, mid)}…`).width <= maxWidth) lo = mid;
    else hi = mid - 1;
  }
  return `${text.slice(0, Math.max(1, lo))}…`;
}

function drawLabels(ctx: CanvasRenderingContext2D, labels: PendingLabel[], bounds: Rect, u: number): void {
  const fontPx = labelFontSize(bounds.width / u) * u;
  const padX = 6 * u;
  const stripe = 3 * u;
  const gap = 2 * u;
  const lineH = Math.round(fontPx * 1.55);
  const maxTextWidth = Math.max(0, bounds.width - padX * 2 - stripe);
  ctx.setLineDash([]);
  ctx.font = `600 ${fontPx}px ${FONT_STACK}`;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';

  const prepare = (line: LabelLine) => {
    const text = fitText(ctx, line.text, maxTextWidth);
    return { line, text, width: ctx.measureText(text).width + padX * 2 + (line.accent ? stripe : 0) };
  };
  const paint = (item: ReturnType<typeof prepare>, x: number, y: number) => {
    roundRectPath(ctx, x, y, item.width, lineH, 3 * u);
    ctx.fillStyle = item.line.bg;
    ctx.fill();
    if (item.line.accent) {
      ctx.fillStyle = item.line.accent;
      ctx.fillRect(x, y, stripe, lineH);
    }
    ctx.fillStyle = LABEL_FG;
    ctx.fillText(item.text, x + padX + (item.line.accent ? stripe : 0), y + lineH / 2 + 0.5 * u);
  };

  for (const label of labels) {
    if (label.kind === 'center') {
      const item = prepare(label.line);
      const pos = placeCenteredLabel(label.at, { width: item.width, height: lineH }, bounds);
      paint(item, pos.x, pos.y);
    } else {
      const items = label.lines.map(prepare);
      const width = Math.max(...items.map((i) => i.width));
      const height = items.length * lineH + (items.length - 1) * gap;
      const pos = placeBoxLabel(label.box, { width, height }, bounds, gap);
      items.forEach((item, i) => paint(item, pos.x, pos.y + i * (lineH + gap)));
    }
  }
}

export function drawLiveScene(ctx: CanvasRenderingContext2D, scene: LiveScene): void {
  const { width, height, image } = scene;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = 1;
  ctx.fillStyle = VIDEO_BG;
  ctx.fillRect(0, 0, width, height);
  if (!image || !(image.width > 0) || !(image.height > 0) || width <= 0 || height <= 0) return;

  const rect = fitContain(image.width, image.height, width, height);
  ctx.drawImage(image.source, rect.x, rect.y, rect.width, rect.height);

  const labels: PendingLabel[] = [];
  if (scene.toggles.zones) drawZones(ctx, rect, scene, labels);
  if (scene.toggles.boxes && scene.meta) drawTracks(ctx, rect, scene, scene.meta, labels);
  if (scene.toggles.labels && labels.length > 0) drawLabels(ctx, labels, rect, scene.unit);
}

const requestFrame = (cb: () => void): number =>
  typeof window.requestAnimationFrame === 'function' ? window.requestAnimationFrame(cb) : window.setTimeout(cb, 16);
const cancelFrame = (id: number): void => {
  if (typeof window.cancelAnimationFrame === 'function') window.cancelAnimationFrame(id);
  else window.clearTimeout(id);
};

/**
 * Draws one tile's canvas. It keeps only the most recent decoded frame (closing the previous one
 * as soon as a newer frame replaces it, and the last one on dispose) so resizes, full screen and
 * overlay toggles redraw instantly — also for a stalled stream — without ever holding a backlog.
 */
export class LiveCanvasRenderer {
  private readonly ctx: CanvasRenderingContext2D | null;
  private image: DecodedImage | null = null;
  private meta: LiveFrameMeta | null = null;
  private zones: readonly Zone[] = [];
  private toggles: OverlayToggles = DEFAULT_OVERLAYS;
  private text: OverlayText | null = null;
  private unit = 1;
  private frameRequest: number | null = null;
  private disposed = false;

  constructor(private readonly canvas: HTMLCanvasElement) {
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext('2d', { alpha: false });
    } catch {
      ctx = null;
    }
    this.ctx = ctx;
  }

  get hasFrame(): boolean {
    return this.image !== null;
  }

  /** Takes ownership of `image`; the previously shown frame is closed. */
  setFrame(image: DecodedImage, meta: LiveFrameMeta): void {
    if (this.disposed) {
      image.close();
      return;
    }
    this.image?.close();
    this.image = image;
    this.meta = meta;
    this.schedule();
  }

  setOverlay(zones: readonly Zone[], toggles: OverlayToggles, text: OverlayText): void {
    this.zones = zones;
    this.toggles = toggles;
    this.text = text;
    this.schedule();
  }

  /** Sizes the backing store to the element × devicePixelRatio (max 2) and redraws at once. */
  resize(cssWidth: number, cssHeight: number, devicePixelRatio: number): void {
    if (this.disposed) return;
    const unit = Math.min(2, Math.max(1, Number.isFinite(devicePixelRatio) ? devicePixelRatio : 1));
    const w = Math.max(1, Math.round(cssWidth * unit));
    const h = Math.max(1, Math.round(cssHeight * unit));
    this.unit = unit;
    if (this.canvas.width !== w) this.canvas.width = w;
    if (this.canvas.height !== h) this.canvas.height = h;
    // Resizing cleared the canvas: redraw synchronously to avoid a flash.
    this.render();
  }

  render(): void {
    if (this.disposed || !this.ctx || !this.text) return;
    drawLiveScene(this.ctx, {
      width: this.canvas.width,
      height: this.canvas.height,
      unit: this.unit,
      image: this.image,
      meta: this.meta,
      zones: this.zones,
      toggles: this.toggles,
      text: this.text,
    });
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    if (this.frameRequest !== null) cancelFrame(this.frameRequest);
    this.frameRequest = null;
    this.image?.close();
    this.image = null;
    this.meta = null;
  }

  private schedule(): void {
    if (this.disposed || this.frameRequest !== null) return;
    this.frameRequest = requestFrame(() => {
      this.frameRequest = null;
      this.render();
    });
  }
}
