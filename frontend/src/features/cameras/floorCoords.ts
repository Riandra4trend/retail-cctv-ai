/**
 * Floor-plan coordinate conversions for the calibration editor (CV-FR-04).
 *
 * Floor space is metres from the plan's top-left corner (x right, y down). When a plan image is
 * uploaded, a click is converted click position -> natural plan pixels -> metres using
 * `width_m / plan_width_px` (x) and `height_m / plan_height_px` (y); the two scales may differ.
 * Without a plan the editor shows a blank canvas of `width_m` x `height_m` where positions map
 * directly to metres.
 *
 * "Stage" coordinates are normalized [0, 1] positions inside the displayed floor stage.
 */
import type { Point } from '@/contracts';

export interface FloorGeometry {
  width_m: number;
  height_m: number;
  plan_width_px: number | null;
  plan_height_px: number | null;
}

/** Natural size of the plan image in pixels. */
export interface PlanSize {
  width: number;
  height: number;
}

const positive = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0;

/** The plan's pixel size when both dimensions are known and positive, else null. */
export function planSizeOf(floor: Pick<FloorGeometry, 'plan_width_px' | 'plan_height_px'>): PlanSize | null {
  return positive(floor.plan_width_px) && positive(floor.plan_height_px)
    ? { width: floor.plan_width_px, height: floor.plan_height_px }
    : null;
}

/** Natural plan pixels -> metres. */
export function planPixelToMetres(px: Point, floor: Pick<FloorGeometry, 'width_m' | 'height_m'>, plan: PlanSize): Point {
  return [px[0] * (floor.width_m / plan.width), px[1] * (floor.height_m / plan.height)];
}

/** Metres -> natural plan pixels (for drawing points on the plan). */
export function metresToPlanPixel(m: Point, floor: Pick<FloorGeometry, 'width_m' | 'height_m'>, plan: PlanSize): Point {
  return [m[0] * (plan.width / floor.width_m), m[1] * (plan.height / floor.height_m)];
}

/** Normalized stage position -> metres (through plan pixels when a plan is shown). */
export function stageToMetres(stage: Point, floor: Pick<FloorGeometry, 'width_m' | 'height_m'>, plan: PlanSize | null): Point {
  if (plan) return planPixelToMetres([stage[0] * plan.width, stage[1] * plan.height], floor, plan);
  return [stage[0] * floor.width_m, stage[1] * floor.height_m];
}

/** Metres -> normalized stage position (values outside [0, 1] lie outside the plan). */
export function metresToStage(m: Point, floor: Pick<FloorGeometry, 'width_m' | 'height_m'>, plan: PlanSize | null): Point {
  if (plan) {
    const px = metresToPlanPixel(m, floor, plan);
    return [px[0] / plan.width, px[1] / plan.height];
  }
  return [m[0] / floor.width_m, m[1] / floor.height_m];
}

/** Width / height of the floor stage: the plan's pixel ratio, or the floor's metre ratio without a plan. */
export function floorStageAspect(floor: Pick<FloorGeometry, 'width_m' | 'height_m'>, plan: PlanSize | null): number {
  const ratio = plan ? plan.width / plan.height : floor.width_m / floor.height_m;
  return Number.isFinite(ratio) && ratio > 0 ? ratio : 16 / 9;
}

/** Rounds metres to `decimals` places (default millimetres). */
export function roundMetres(p: Point, decimals = 3): Point {
  const f = 10 ** decimals;
  return [Math.round(p[0] * f) / f, Math.round(p[1] * f) / f];
}

const NICE_STEPS = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000];

/**
 * Grid spacing in metres: 1 m unless that would draw more than `maxLines` lines in total, in
 * which case the next "nice" step (2, 5, 10, …) is used.
 */
export function gridStepFor(widthM: number, heightM: number, maxLines = 120): number {
  if (!positive(widthM) || !positive(heightM)) return 1;
  for (const step of NICE_STEPS) {
    if (widthM / step + heightM / step <= maxLines) return step;
  }
  return NICE_STEPS[NICE_STEPS.length - 1] ?? 1000;
}

/** Positions 0, step, 2·step, … up to and including `length` (within a small tolerance). */
export function gridTicks(length: number, step: number): number[] {
  if (!positive(length) || !positive(step)) return [];
  const out: number[] = [];
  const count = Math.floor(length / step + 1e-9);
  for (let i = 0; i <= count; i += 1) out.push(Math.round(i * step * 1e6) / 1e6);
  return out;
}
