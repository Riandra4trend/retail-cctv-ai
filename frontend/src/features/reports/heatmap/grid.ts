/**
 * Pure helpers for the movement heatmap (CV-FR-60): cell normalization into RGBA pixels (one
 * pixel per cell, scaled up later with image smoothing), placement of the grid on the stage,
 * cell positions for text alternatives and metre-scale steps.
 *
 * Coordinates follow `contracts/cctv_contracts/geometry.py`: floor space is metres from the
 * plan's top-left corner (x right, y down); image space is the camera frame (x right, y down).
 * Floor grids have `ceil(width / cell) x ceil(height / cell)` cells, so the last row/column may
 * extend past the plan edge; image grids cover the whole frame.
 */
import { HEAT_STOPS, heatColor } from '@/lib/palette';

export type HeatSpace = 'floor' | 'image';

export interface HeatCell {
  ix: number;
  iy: number;
  value: number;
  avg_speed: number | null;
}

export interface HeatGeometry {
  space: HeatSpace;
  gridW: number;
  gridH: number;
  /** metres (floor) or fraction of the frame width (image) */
  cellSize: number;
  /** floor size in metres (floor space; `null` when unknown) */
  widthM: number | null;
  heightM: number | null;
}

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

const positive = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0;

/** The value used to normalize cells: `max_value`, or the largest cell when it is missing/zero. */
export function effectiveMax(cells: readonly HeatCell[], maxValue: number | null | undefined): number {
  if (positive(maxValue)) return maxValue;
  let max = 0;
  for (const c of cells) if (Number.isFinite(c.value) && c.value > max) max = c.value;
  return max;
}

/** Intensity in [0, 1] for a cell value. */
export function normalizeValue(value: number, max: number): number {
  if (!positive(max) || !Number.isFinite(value) || value <= 0) return 0;
  return Math.min(1, value / max);
}

export type ColorFn = (t: number) => [number, number, number, number];

/**
 * RGBA bytes (row-major from the top-left, `gridW x gridH`, non-premultiplied like ImageData)
 * with each cell coloured by its normalized value; empty cells stay transparent.
 */
export function buildHeatPixels(
  gridW: number,
  gridH: number,
  cells: readonly HeatCell[],
  maxValue: number | null | undefined,
  color: ColorFn = heatColor,
): Uint8ClampedArray {
  const w = Math.max(0, Math.floor(gridW));
  const h = Math.max(0, Math.floor(gridH));
  const out = new Uint8ClampedArray(w * h * 4);
  const max = effectiveMax(cells, maxValue);
  for (const c of cells) {
    if (!Number.isInteger(c.ix) || !Number.isInteger(c.iy) || c.ix < 0 || c.iy < 0 || c.ix >= w || c.iy >= h) continue;
    const t = normalizeValue(c.value, max);
    if (t <= 0) continue;
    const [r, g, b, a] = color(t);
    const i = (c.iy * w + c.ix) * 4;
    out[i] = r;
    out[i + 1] = g;
    out[i + 2] = b;
    out[i + 3] = Math.round(Math.min(1, Math.max(0, a)) * 255);
  }
  return out;
}

/** Floor size in metres to map the grid onto (falls back to the grid extent). */
export function floorExtent(geo: HeatGeometry): { widthM: number; heightM: number } {
  return {
    widthM: positive(geo.widthM) ? geo.widthM : Math.max(geo.gridW, 1) * (positive(geo.cellSize) ? geo.cellSize : 1),
    heightM: positive(geo.heightM) ? geo.heightM : Math.max(geo.gridH, 1) * (positive(geo.cellSize) ? geo.cellSize : 1),
  };
}

/**
 * Where the whole grid lands on a stage of `stageW x stageH` (same units as the stage). Image
 * grids fill the frame; floor grids are scaled by `cell / floor size`, so a partial last cell
 * extends past the plan edge (clipped by the canvas).
 */
export function gridPlacement(geo: HeatGeometry, stageW: number, stageH: number): Rect {
  if (geo.space === 'image' || !positive(geo.cellSize)) return { x: 0, y: 0, width: stageW, height: stageH };
  const { widthM, heightM } = floorExtent(geo);
  return {
    x: 0,
    y: 0,
    width: (stageW * geo.gridW * geo.cellSize) / widthM,
    height: (stageH * geo.gridH * geo.cellSize) / heightM,
  };
}

/** Stage rectangle of one cell. */
export function cellRect(geo: HeatGeometry, ix: number, iy: number, stageW: number, stageH: number): Rect {
  const p = gridPlacement(geo, stageW, stageH);
  const cw = p.width / Math.max(1, geo.gridW);
  const ch = p.height / Math.max(1, geo.gridH);
  return { x: p.x + ix * cw, y: p.y + iy * ch, width: cw, height: ch };
}

/**
 * Centre of a cell for text alternatives: metres from the plan's top-left corner (floor) or
 * percent of the frame (image).
 */
export function cellCenter(geo: HeatGeometry, ix: number, iy: number): { x: number; y: number; unit: 'm' | 'pct' } {
  if (geo.space === 'image') {
    return { x: ((ix + 0.5) / Math.max(1, geo.gridW)) * 100, y: ((iy + 0.5) / Math.max(1, geo.gridH)) * 100, unit: 'pct' };
  }
  const { widthM, heightM } = floorExtent(geo);
  const size = positive(geo.cellSize) ? geo.cellSize : 1;
  return { x: Math.min(widthM, (ix + 0.5) * size), y: Math.min(heightM, (iy + 0.5) * size), unit: 'm' };
}

/** The `n` cells with the most person-time (ties: top-to-bottom, left-to-right). */
export function hottestCells(cells: readonly HeatCell[], n = 5): HeatCell[] {
  return cells
    .filter((c) => Number.isFinite(c.value) && c.value > 0)
    .sort((a, b) => b.value - a.value || a.iy - b.iy || a.ix - b.ix)
    .slice(0, Math.max(0, n));
}

/** Number of cells with any recorded presence. */
export function activeCellCount(cells: readonly HeatCell[]): number {
  return cells.reduce((n, c) => (Number.isFinite(c.value) && c.value > 0 ? n + 1 : n), 0);
}

const SCALE_STEPS = [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500];

/** Largest "nice" metre length whose scale bar fits in `maxPx` (the smallest step if none fits). */
export function pickScaleStep(pxPerMetre: number, maxPx = 120): number {
  if (!positive(pxPerMetre)) return 1;
  let best = SCALE_STEPS[0] ?? 1;
  for (const s of SCALE_STEPS) if (s * pxPerMetre <= maxPx) best = s;
  return best;
}

const GRID_STEPS = [1, 2, 5, 10, 20, 50, 100];

/** Metre spacing for background grid lines: the smallest step at least `minPx` apart on screen. */
export function gridLineStep(pxPerMetre: number, minPx = 24): number {
  if (!positive(pxPerMetre)) return 1;
  return GRID_STEPS.find((s) => s * pxPerMetre >= minPx) ?? (GRID_STEPS[GRID_STEPS.length - 1] ?? 100);
}

/** Positions (metres) of interior grid lines `0 < k * step < length`. */
export function gridLinePositions(lengthM: number, step: number): number[] {
  if (!positive(lengthM) || !positive(step)) return [];
  const out: number[] = [];
  for (let k = 1; k * step < lengthM - 1e-9; k += 1) out.push(Math.round(k * step * 1000) / 1000);
  return out;
}

/** CSS gradient of the heat scale (for the colour legend). */
export function heatGradientCss(direction = 'to right'): string {
  return `linear-gradient(${direction}, ${HEAT_STOPS.map(([p, c]) => `${c} ${Math.round(p * 100)}%`).join(', ')})`;
}
