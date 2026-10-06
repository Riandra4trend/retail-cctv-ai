import { describe, expect, it } from 'vitest';
import {
  floorStageAspect,
  gridStepFor,
  gridTicks,
  metresToPlanPixel,
  metresToStage,
  planPixelToMetres,
  planSizeOf,
  roundMetres,
  stageToMetres,
} from './floorCoords';

// 20 m x 10 m floor drawn on a 1000 x 800 px plan: x scale 0.02 m/px, y scale 0.0125 m/px.
const FLOOR = { width_m: 20, height_m: 10, plan_width_px: 1000, plan_height_px: 800 };
const PLAN = { width: 1000, height: 800 };

describe('planSizeOf', () => {
  it('returns the plan size only when both dimensions are positive', () => {
    expect(planSizeOf(FLOOR)).toEqual(PLAN);
    expect(planSizeOf({ plan_width_px: null, plan_height_px: 800 })).toBeNull();
    expect(planSizeOf({ plan_width_px: 0, plan_height_px: 800 })).toBeNull();
  });
});

describe('plan pixels <-> metres', () => {
  it('uses width_m / plan_width_px for x and height_m / plan_height_px for y', () => {
    expect(planPixelToMetres([500, 400], FLOOR, PLAN)).toEqual([10, 5]);
    expect(planPixelToMetres([100, 80], FLOOR, PLAN)).toEqual([2, 1]);
    expect(metresToPlanPixel([2, 1], FLOOR, PLAN)).toEqual([100, 80]);
  });

  it('round-trips', () => {
    const m: [number, number] = [7.25, 3.4];
    const back = planPixelToMetres(metresToPlanPixel(m, FLOOR, PLAN), FLOOR, PLAN);
    expect(back[0]).toBeCloseTo(m[0], 9);
    expect(back[1]).toBeCloseTo(m[1], 9);
  });
});

describe('stage <-> metres', () => {
  it('converts a click on the plan through natural pixels', () => {
    // Click 25 % across and 50 % down the displayed plan -> pixel (250, 400) -> (5 m, 5 m).
    expect(stageToMetres([0.25, 0.5], FLOOR, PLAN)).toEqual([5, 5]);
    expect(metresToStage([5, 5], FLOOR, PLAN)).toEqual([0.25, 0.5]);
  });

  it('maps directly to metres without a plan', () => {
    expect(stageToMetres([0.5, 0.25], FLOOR, null)).toEqual([10, 2.5]);
    expect(metresToStage([10, 2.5], FLOOR, null)).toEqual([0.5, 0.25]);
  });

  it('places points outside the floor outside [0, 1]', () => {
    const s = metresToStage([25, -1], FLOOR, null);
    expect(s[0]).toBeGreaterThan(1);
    expect(s[1]).toBeLessThan(0);
  });
});

describe('floorStageAspect', () => {
  it('uses the plan ratio when there is a plan, else the floor ratio', () => {
    expect(floorStageAspect(FLOOR, PLAN)).toBeCloseTo(1.25);
    expect(floorStageAspect(FLOOR, null)).toBeCloseTo(2);
  });
});

describe('roundMetres', () => {
  it('rounds to millimetres by default', () => {
    expect(roundMetres([1.23456, 2.0004])).toEqual([1.235, 2]);
    expect(roundMetres([1.26, 2.24], 1)).toEqual([1.3, 2.2]);
  });
});

describe('grid helpers', () => {
  it('uses 1 m steps for normal floors and coarser steps for very large ones', () => {
    expect(gridStepFor(20, 15)).toBe(1);
    expect(gridStepFor(150, 80)).toBe(2);
    expect(gridStepFor(400, 300)).toBe(10);
  });

  it('lists ticks including both ends', () => {
    expect(gridTicks(3, 1)).toEqual([0, 1, 2, 3]);
    expect(gridTicks(2.5, 1)).toEqual([0, 1, 2]);
    expect(gridTicks(0, 1)).toEqual([]);
  });
});
