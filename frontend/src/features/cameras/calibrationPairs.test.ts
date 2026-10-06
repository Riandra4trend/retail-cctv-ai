import { describe, expect, it } from 'vitest';
import {
  calibrationStep,
  completePairs,
  createPairsState,
  incompletePair,
  isReadyForPreview,
  MAX_CALIBRATION_PAIRS,
  pairsMatchSaved,
  pairsReducer,
  toCalibrationInput,
  type CalibrationPairsAction,
  type CalibrationPairsState,
} from './calibrationPairs';

const run = (state: CalibrationPairsState, ...actions: CalibrationPairsAction[]) => actions.reduce(pairsReducer, state);

const SAVED = {
  image_points: [
    [0.1, 0.8],
    [0.9, 0.8],
    [0.7, 0.3],
    [0.3, 0.3],
  ] as [number, number][],
  floor_points: [
    [0, 0],
    [4, 0],
    [4, 6],
    [0, 6],
  ] as [number, number][],
};

/** Four complete pairs placed image-first. */
function fourPairs(): CalibrationPairsState {
  let s = createPairsState();
  SAVED.image_points.forEach((p, i) => {
    s = run(s, { type: 'addImagePoint', point: p }, { type: 'addFloorPoint', point: SAVED.floor_points[i] ?? [0, 0] });
  });
  return s;
}

describe('adding points', () => {
  it('pairs an image click with the next floor click', () => {
    const s = run(createPairsState(), { type: 'addImagePoint', point: [0.2, 0.4] });
    expect(s.pairs).toEqual([{ id: 1, image: [0.2, 0.4], floor: null }]);
    expect(s.selectedId).toBe(1);
    expect(calibrationStep(s)).toEqual({ kind: 'needFloor', number: 1 });

    const t = pairsReducer(s, { type: 'addFloorPoint', point: [1.5, 2] });
    expect(t.pairs).toEqual([{ id: 1, image: [0.2, 0.4], floor: [1.5, 2] }]);
    expect(incompletePair(t)).toBeNull();
    expect(calibrationStep(t)).toEqual({ kind: 'needMore', complete: 1, missing: 3 });
  });

  it('replaces the waiting image point when the camera image is clicked again', () => {
    const s = run(createPairsState(), { type: 'addImagePoint', point: [0.2, 0.4] }, { type: 'addImagePoint', point: [0.3, 0.5] });
    expect(s.pairs).toEqual([{ id: 1, image: [0.3, 0.5], floor: null }]);
  });

  it('also works floor first', () => {
    const s = run(createPairsState(), { type: 'addFloorPoint', point: [3, 4] });
    expect(calibrationStep(s)).toEqual({ kind: 'needImage', number: 1 });
    const t = pairsReducer(s, { type: 'addImagePoint', point: [0.5, 0.5] });
    expect(completePairs(t)).toEqual([{ id: 1, image: [0.5, 0.5], floor: [3, 4] }]);
  });

  it('clamps image points into the frame and ignores non-finite points', () => {
    const s = run(createPairsState(), { type: 'addImagePoint', point: [1.2, -0.1] });
    expect(s.pairs[0]?.image).toEqual([1, 0]);
    expect(pairsReducer(s, { type: 'addFloorPoint', point: [Number.NaN, 1] })).toBe(s);
  });

  it('stops at the maximum number of pairs', () => {
    let s = createPairsState();
    for (let i = 0; i < MAX_CALIBRATION_PAIRS; i += 1) {
      s = run(s, { type: 'addImagePoint', point: [i / 100, 0.5] }, { type: 'addFloorPoint', point: [i, 1] });
    }
    expect(s.pairs).toHaveLength(MAX_CALIBRATION_PAIRS);
    expect(pairsReducer(s, { type: 'addImagePoint', point: [0.9, 0.9] })).toBe(s);
    expect(calibrationStep(s)).toEqual({ kind: 'full', complete: MAX_CALIBRATION_PAIRS });
  });
});

describe('moving, selecting and deleting', () => {
  it('moves image and floor points of a pair', () => {
    const s = run(fourPairs(), { type: 'moveImagePoint', id: 2, point: [0.95, 0.85] }, { type: 'moveFloorPoint', id: 2, point: [4.2, 0.1] });
    expect(s.pairs[1]).toEqual({ id: 2, image: [0.95, 0.85], floor: [4.2, 0.1] });
  });

  it('returns the same state when nothing changes', () => {
    const s = fourPairs();
    expect(pairsReducer(s, { type: 'moveImagePoint', id: 2, point: [0.9, 0.8] })).toBe(s);
    expect(pairsReducer(s, { type: 'moveImagePoint', id: 99, point: [0.5, 0.5] })).toBe(s);
  });

  it('deletes a pair, renumbers the rest and clears the selection', () => {
    const s = run(fourPairs(), { type: 'select', id: 2 }, { type: 'deletePair', id: 2 });
    expect(s.pairs.map((p) => p.id)).toEqual([1, 3, 4]);
    expect(s.selectedId).toBeNull();
    // New pairs get fresh ids.
    const t = pairsReducer(s, { type: 'addImagePoint', point: [0.5, 0.5] });
    expect(t.pairs[3]?.id).toBe(5);
    expect(calibrationStep(t)).toEqual({ kind: 'needFloor', number: 4 });
  });

  it('selects pairs and cycles through them', () => {
    let s = run(fourPairs(), { type: 'select', id: null });
    s = pairsReducer(s, { type: 'selectNext', delta: 1 });
    expect(s.selectedId).toBe(1);
    s = pairsReducer(s, { type: 'selectNext', delta: -1 });
    expect(s.selectedId).toBe(4);
    expect(pairsReducer(s, { type: 'select', id: 42 })).toBe(s);
  });
});

describe('readiness', () => {
  it('needs four complete pairs and no half-placed pair', () => {
    const s = fourPairs();
    expect(isReadyForPreview(s)).toBe(true);
    expect(calibrationStep(s)).toEqual({ kind: 'ready', complete: 4, recommended: false });

    const pending = pairsReducer(s, { type: 'addImagePoint', point: [0.5, 0.6] });
    expect(isReadyForPreview(pending)).toBe(false);
    expect(toCalibrationInput(pending, 'floor-1')).toBeNull();

    const five = pairsReducer(pending, { type: 'addFloorPoint', point: [2, 3] });
    expect(calibrationStep(five)).toEqual({ kind: 'ready', complete: 5, recommended: true });
  });

  it('is not ready with three pairs', () => {
    const s = pairsReducer(fourPairs(), { type: 'deletePair', id: 1 });
    expect(isReadyForPreview(s)).toBe(false);
  });
});

describe('toCalibrationInput', () => {
  it('builds the request body with rounded points', () => {
    const s = run(fourPairs(), { type: 'moveImagePoint', id: 1, point: [0.1234567, 0.8] }, { type: 'moveFloorPoint', id: 1, point: [0.00049, 0.0006] });
    expect(toCalibrationInput(s, 'floor-1')).toEqual({
      floor_id: 'floor-1',
      image_points: [[0.12346, 0.8], ...SAVED.image_points.slice(1)],
      floor_points: [[0, 0.001], ...SAVED.floor_points.slice(1)],
    });
  });

  it('needs a floor', () => {
    expect(toCalibrationInput(fourPairs(), null)).toBeNull();
  });
});

describe('loading and comparing with the saved calibration', () => {
  it('loads saved points as complete pairs', () => {
    const s = createPairsState(SAVED);
    expect(completePairs(s)).toHaveLength(4);
    expect(pairsMatchSaved(s, SAVED)).toBe(true);
    expect(isReadyForPreview(s)).toBe(true);
  });

  it('detects edits', () => {
    const s = createPairsState(SAVED);
    expect(pairsMatchSaved(pairsReducer(s, { type: 'moveFloorPoint', id: 3, point: [4, 6.5] }), SAVED)).toBe(false);
    expect(pairsMatchSaved(pairsReducer(s, { type: 'deletePair', id: 3 }), SAVED)).toBe(false);
    expect(pairsMatchSaved(pairsReducer(s, { type: 'addImagePoint', point: [0.5, 0.5] }), SAVED)).toBe(false);
  });

  it('treats "no calibration" as matching an empty editor', () => {
    expect(pairsMatchSaved(createPairsState(), null)).toBe(true);
    expect(pairsMatchSaved(fourPairs(), null)).toBe(false);
  });

  it('reloads and clears while keeping ids unique', () => {
    const s = run(fourPairs(), { type: 'clear' });
    expect(s.pairs).toEqual([]);
    const loaded = pairsReducer(s, { type: 'load', calibration: SAVED });
    expect(loaded.pairs).toHaveLength(4);
    expect(loaded.nextId).toBeGreaterThanOrEqual(5);
    expect(pairsReducer(loaded, { type: 'load', calibration: null }).pairs).toEqual([]);
  });
});
