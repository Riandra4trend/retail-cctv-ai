import { describe, expect, it } from 'vitest';
import { heatColor } from '@/lib/palette';
import {
  activeCellCount,
  buildHeatPixels,
  cellCenter,
  cellRect,
  effectiveMax,
  gridLinePositions,
  gridLineStep,
  gridPlacement,
  heatGradientCss,
  hottestCells,
  normalizeValue,
  pickScaleStep,
  type HeatCell,
  type HeatGeometry,
} from './grid';

const cell = (ix: number, iy: number, value: number, avg_speed: number | null = null): HeatCell => ({ ix, iy, value, avg_speed });

describe('heat grid normalization', () => {
  it('normalizes by max_value, falling back to the largest cell', () => {
    expect(effectiveMax([cell(0, 0, 3)], 10)).toBe(10);
    expect(effectiveMax([cell(0, 0, 3), cell(1, 0, 7)], 0)).toBe(7);
    expect(effectiveMax([], null)).toBe(0);
    expect(normalizeValue(5, 10)).toBe(0.5);
    expect(normalizeValue(20, 10)).toBe(1);
    expect(normalizeValue(-1, 10)).toBe(0);
    expect(normalizeValue(5, 0)).toBe(0);
  });

  it('writes one RGBA pixel per cell, row-major from the top-left', () => {
    const color = (t: number): [number, number, number, number] => [Math.round(t * 100), 0, 0, 1];
    const px = buildHeatPixels(3, 2, [cell(2, 1, 10), cell(0, 0, 5), cell(5, 0, 10), cell(1, 1, 0)], 10, color);
    expect(px).toHaveLength(3 * 2 * 4);
    expect(Array.from(px.slice(0, 4))).toEqual([50, 0, 0, 255]); // (0,0) at half intensity
    expect(Array.from(px.slice(20, 24))).toEqual([100, 0, 0, 255]); // (2,1) = index 5
    expect(Array.from(px.slice(16, 20))).toEqual([0, 0, 0, 0]); // (1,1) zero value stays transparent
  });

  it('uses the shared heat palette by default', () => {
    const px = buildHeatPixels(1, 1, [cell(0, 0, 4)], 4);
    const [r, g, b, a] = heatColor(1);
    expect(Array.from(px)).toEqual([Math.round(r), Math.round(g), Math.round(b), Math.round(a * 255)]);
  });
});

describe('cell to canvas mapping', () => {
  // 10 m x 7.2 m floor with 0.5 m cells -> 20 x 15 cells (the last row extends 0.3 m past the plan)
  const floor: HeatGeometry = { space: 'floor', gridW: 20, gridH: 15, cellSize: 0.5, widthM: 10, heightM: 7.2 };
  const image: HeatGeometry = { space: 'image', gridW: 64, gridH: 36, cellSize: 1 / 64, widthM: null, heightM: null };

  it('scales floor grids by cell size over the floor extent', () => {
    const p = gridPlacement(floor, 1000, 720);
    expect(p.x).toBe(0);
    expect(p.width).toBeCloseTo(1000);
    expect(p.height).toBeCloseTo(750); // 15 * 0.5 = 7.5 m of 7.2 m
    const r = cellRect(floor, 2, 1, 1000, 720);
    expect(r.x).toBeCloseTo(100);
    expect(r.y).toBeCloseTo(50);
    expect(r.width).toBeCloseTo(50);
    expect(r.height).toBeCloseTo(50);
  });

  it('stretches image grids over the whole frame', () => {
    expect(gridPlacement(image, 640, 360)).toEqual({ x: 0, y: 0, width: 640, height: 360 });
    const r = cellRect(image, 63, 35, 640, 360);
    expect(r.x + r.width).toBeCloseTo(640);
    expect(r.y + r.height).toBeCloseTo(360);
  });

  it('falls back to the grid extent when the floor size is unknown', () => {
    const p = gridPlacement({ ...floor, widthM: null, heightM: null }, 400, 300);
    expect(p).toEqual({ x: 0, y: 0, width: 400, height: 300 });
  });

  it('reports cell centres in metres or percent of the frame', () => {
    expect(cellCenter(floor, 3, 1)).toEqual({ x: 1.75, y: 0.75, unit: 'm' });
    expect(cellCenter(floor, 19, 14)).toEqual({ x: 9.75, y: 7.2, unit: 'm' }); // clamped to the plan
    const c = cellCenter(image, 31, 17);
    expect(c.unit).toBe('pct');
    expect(c.x).toBeCloseTo(49.22, 1);
    expect(c.y).toBeCloseTo(48.61, 1);
  });
});

describe('text alternatives and scales', () => {
  it('lists the hottest cells', () => {
    const cells = [cell(0, 0, 5), cell(1, 0, 9), cell(2, 2, 9), cell(3, 0, 0), cell(4, 1, 1)];
    expect(hottestCells(cells, 3).map((c) => [c.ix, c.iy])).toEqual([
      [1, 0],
      [2, 2],
      [0, 0],
    ]);
    expect(activeCellCount(cells)).toBe(4);
  });

  it('picks nice metre steps', () => {
    expect(pickScaleStep(20, 120)).toBe(5);
    expect(pickScaleStep(3, 120)).toBe(20);
    expect(pickScaleStep(400, 120)).toBe(0.5);
    expect(pickScaleStep(0)).toBe(1);
    expect(gridLineStep(30)).toBe(1);
    expect(gridLineStep(10)).toBe(5);
    expect(gridLinePositions(10, 2.5)).toEqual([2.5, 5, 7.5]);
    expect(gridLinePositions(10, 5)).toEqual([5]);
    expect(gridLinePositions(0, 1)).toEqual([]);
  });

  it('builds the legend gradient from the heat stops', () => {
    expect(heatGradientCss()).toMatch(/^linear-gradient\(to right, rgba\(57, 135, 229, 0\) 0%,.*100%\)$/);
  });
});
