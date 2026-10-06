/**
 * State of the floor-calibration editor (CV-FR-04): numbered pairs of a camera-image point
 * (normalized [0, 1]) and the matching floor point (metres).
 *
 * Clicking the camera image adds an image point, clicking the floor plan adds a floor point.
 * Either order works: a click first completes the pair that is waiting for that side, then
 * replaces the point of a pair that is waiting for the other side, and otherwise starts a new
 * pair. There is therefore at most one incomplete pair at any time.
 */
import type { Calibration, CalibrationInput, UUID } from '@/api/types';
import type { Point } from '@/contracts';
import { roundPoint } from '@/lib/geometry';
import { roundMetres } from './floorCoords';

export const MIN_CALIBRATION_PAIRS = 4;
export const RECOMMENDED_CALIBRATION_PAIRS = 5;
/** Backend limit (`CalibrationIn.image_points` max length). */
export const MAX_CALIBRATION_PAIRS = 64;

export interface CalibrationPair {
  /** Stable id (React key); pair numbers shown to the user are the 1-based positions. */
  id: number;
  /** Normalized image point, or null while waiting for it. */
  image: Point | null;
  /** Floor point in metres, or null while waiting for it. */
  floor: Point | null;
}

export interface CompletePair {
  id: number;
  image: Point;
  floor: Point;
}

export interface CalibrationPairsState {
  pairs: CalibrationPair[];
  selectedId: number | null;
  nextId: number;
}

export type SavedPoints = Pick<Calibration, 'image_points' | 'floor_points'>;

export type CalibrationPairsAction =
  | { type: 'addImagePoint'; point: Point }
  | { type: 'addFloorPoint'; point: Point }
  | { type: 'moveImagePoint'; id: number; point: Point }
  | { type: 'moveFloorPoint'; id: number; point: Point }
  | { type: 'deletePair'; id: number }
  | { type: 'select'; id: number | null }
  | { type: 'selectNext'; delta: 1 | -1 }
  | { type: 'load'; calibration: SavedPoints | null }
  | { type: 'clear' };

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const isFinitePoint = (p: Point) => Number.isFinite(p[0]) && Number.isFinite(p[1]);
const clampImage = (p: Point): Point => [clamp01(p[0]), clamp01(p[1])];

/** Initial state, optionally loaded from a saved calibration. */
export function createPairsState(calibration?: SavedPoints | null): CalibrationPairsState {
  const image = calibration?.image_points ?? [];
  const floor = calibration?.floor_points ?? [];
  const pairs: CalibrationPair[] = [];
  const count = Math.min(image.length, floor.length);
  for (let i = 0; i < count; i += 1) {
    const ip = image[i];
    const fp = floor[i];
    if (!ip || !fp) continue;
    pairs.push({ id: pairs.length + 1, image: clampImage([ip[0], ip[1]]), floor: [fp[0], fp[1]] });
  }
  return { pairs, selectedId: null, nextId: pairs.length + 1 };
}

function setPoint(state: CalibrationPairsState, id: number, side: 'image' | 'floor', point: Point): CalibrationPairsState {
  let changed = false;
  const pairs = state.pairs.map((p) => {
    if (p.id !== id) return p;
    const current = p[side];
    if (current && current[0] === point[0] && current[1] === point[1]) return p;
    changed = true;
    return side === 'image' ? { ...p, image: point } : { ...p, floor: point };
  });
  return changed ? { ...state, pairs } : state;
}

function addPoint(state: CalibrationPairsState, side: 'image' | 'floor', point: Point): CalibrationPairsState {
  const other = side === 'image' ? 'floor' : 'image';
  const target = state.pairs.find((p) => p[side] === null) ?? state.pairs.find((p) => p[other] === null);
  if (target) {
    return { ...setPoint(state, target.id, side, point), selectedId: target.id };
  }
  if (state.pairs.length >= MAX_CALIBRATION_PAIRS) return state;
  const id = state.nextId;
  const pair: CalibrationPair = side === 'image' ? { id, image: point, floor: null } : { id, image: null, floor: point };
  return { pairs: [...state.pairs, pair], selectedId: id, nextId: id + 1 };
}

export function pairsReducer(state: CalibrationPairsState, action: CalibrationPairsAction): CalibrationPairsState {
  switch (action.type) {
    case 'addImagePoint':
      return isFinitePoint(action.point) ? addPoint(state, 'image', clampImage(action.point)) : state;
    case 'addFloorPoint':
      return isFinitePoint(action.point) ? addPoint(state, 'floor', [action.point[0], action.point[1]]) : state;
    case 'moveImagePoint':
      return isFinitePoint(action.point) ? setPoint(state, action.id, 'image', clampImage(action.point)) : state;
    case 'moveFloorPoint':
      return isFinitePoint(action.point) ? setPoint(state, action.id, 'floor', [action.point[0], action.point[1]]) : state;
    case 'deletePair': {
      if (!state.pairs.some((p) => p.id === action.id)) return state;
      return {
        ...state,
        pairs: state.pairs.filter((p) => p.id !== action.id),
        selectedId: state.selectedId === action.id ? null : state.selectedId,
      };
    }
    case 'select': {
      if (action.id !== null && !state.pairs.some((p) => p.id === action.id)) return state;
      return state.selectedId === action.id ? state : { ...state, selectedId: action.id };
    }
    case 'selectNext': {
      const n = state.pairs.length;
      if (n === 0) return state;
      const idx = state.pairs.findIndex((p) => p.id === state.selectedId);
      const next = idx === -1 ? (action.delta === 1 ? 0 : n - 1) : (idx + action.delta + n) % n;
      return { ...state, selectedId: state.pairs[next]?.id ?? null };
    }
    case 'load': {
      const loaded = createPairsState(action.calibration);
      return { ...loaded, nextId: Math.max(loaded.nextId, state.nextId) };
    }
    case 'clear':
      return { pairs: [], selectedId: null, nextId: state.nextId };
    default:
      return state;
  }
}

// ------------------------------------------------------------------------------ derived values

export function completePairs(state: CalibrationPairsState): CompletePair[] {
  const out: CompletePair[] = [];
  for (const p of state.pairs) {
    if (p.image && p.floor) out.push({ id: p.id, image: p.image, floor: p.floor });
  }
  return out;
}

/** The pair still waiting for one of its points, if any. */
export function incompletePair(state: CalibrationPairsState): CalibrationPair | null {
  return state.pairs.find((p) => !p.image || !p.floor) ?? null;
}

/** 1-based number of a pair (its position in the list), or 0 when unknown. */
export function pairNumber(state: CalibrationPairsState, id: number): number {
  return state.pairs.findIndex((p) => p.id === id) + 1;
}

/** At least four complete pairs and nothing half-placed. */
export function isReadyForPreview(state: CalibrationPairsState): boolean {
  return completePairs(state).length >= MIN_CALIBRATION_PAIRS && incompletePair(state) === null;
}

export type CalibrationStep =
  /** Click a spot in the camera image to start pair `number`. */
  | { kind: 'start'; number: number }
  /** Pair `number` has its image point; click the matching spot on the floor plan. */
  | { kind: 'needFloor'; number: number }
  /** Pair `number` has its floor point; click the matching spot in the camera image. */
  | { kind: 'needImage'; number: number }
  /** `complete` pairs placed, fewer than the minimum. */
  | { kind: 'needMore'; complete: number; missing: number }
  /** Enough pairs; `recommended` is false while below the recommended count. */
  | { kind: 'ready'; complete: number; recommended: boolean }
  /** The maximum number of pairs is reached. */
  | { kind: 'full'; complete: number };

/** What the user should do next (drives the instruction text). */
export function calibrationStep(state: CalibrationPairsState): CalibrationStep {
  const pending = incompletePair(state);
  if (pending) {
    const number = pairNumber(state, pending.id);
    return pending.image ? { kind: 'needFloor', number } : { kind: 'needImage', number };
  }
  const complete = completePairs(state).length;
  if (complete === 0) return { kind: 'start', number: 1 };
  if (complete < MIN_CALIBRATION_PAIRS) return { kind: 'needMore', complete, missing: MIN_CALIBRATION_PAIRS - complete };
  if (complete >= MAX_CALIBRATION_PAIRS) return { kind: 'full', complete };
  return { kind: 'ready', complete, recommended: complete >= RECOMMENDED_CALIBRATION_PAIRS };
}

/**
 * Request body for preview/save, or null when the pairs are not ready or no floor is chosen.
 * Image points are rounded to 5 decimals, floor points to millimetres.
 */
export function toCalibrationInput(state: CalibrationPairsState, floorId: UUID | null): CalibrationInput | null {
  if (!floorId || !isReadyForPreview(state)) return null;
  const complete = completePairs(state);
  return {
    floor_id: floorId,
    image_points: complete.map((p) => roundPoint(p.image)),
    floor_points: complete.map((p) => roundMetres(p.floor)),
  };
}

const close = (a: readonly number[], b: readonly number[], tol: number) =>
  Math.abs((a[0] ?? NaN) - (b[0] ?? NaN)) <= tol && Math.abs((a[1] ?? NaN) - (b[1] ?? NaN)) <= tol;

/** True when the editor holds exactly the saved points (no saved calibration = no pairs). */
export function pairsMatchSaved(state: CalibrationPairsState, saved: SavedPoints | null, tolerance = 1e-6): boolean {
  if (!saved) return state.pairs.length === 0;
  if (incompletePair(state)) return false;
  const complete = completePairs(state);
  if (complete.length !== saved.image_points.length || complete.length !== saved.floor_points.length) return false;
  return complete.every((p, i) => {
    const ip = saved.image_points[i];
    const fp = saved.floor_points[i];
    return Boolean(ip && fp) && close(p.image, ip ?? [], tolerance) && close(p.floor, fp ?? [], tolerance);
  });
}
