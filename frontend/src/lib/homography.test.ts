import { describe, expect, it } from 'vitest';
import type { Point } from '@/contracts';
import {
  applyHomography,
  estimateHomography,
  invert3,
  invertHomography,
  multiply3,
  projectFloorGrid,
  reprojectionErrors,
  rmse,
  symmetricEigen,
  type Matrix3,
} from './homography';

// Same ground truth as contracts/tests/test_geometry.py.
const H_TRUE: Matrix3 = [
  [8.0, 1.0, 0.5],
  [0.2, 12.0, 1.0],
  [0.05, 0.9, 1.0],
];

const project = (h: Matrix3, pts: Point[]): Point[] => pts.map((p) => applyHomography(h, p) as Point);

describe('applyHomography', () => {
  it('projects points and rejects points beyond the horizon', () => {
    const p = applyHomography(H_TRUE, [0.5, 0.5]);
    expect(p).not.toBeNull();
    expect(applyHomography(H_TRUE, [0, -2])).toBeNull(); // w = 0.9 * -2 + 1 < 0
  });
});

describe('invert3 / invertHomography', () => {
  it('inverts a matrix', () => {
    const inv = invert3(H_TRUE);
    expect(inv).not.toBeNull();
    const id = multiply3(H_TRUE, inv as Matrix3);
    for (let i = 0; i < 3; i += 1) {
      for (let j = 0; j < 3; j += 1) expect(id[i]![j]).toBeCloseTo(i === j ? 1 : 0, 9);
    }
  });

  it('returns null for singular matrices', () => {
    expect(
      invert3([
        [1, 2, 3],
        [2, 4, 6],
        [0, 0, 1],
      ]),
    ).toBeNull();
  });

  it('round-trips image -> floor -> image', () => {
    const inv = invertHomography(H_TRUE, [5, 5]) as Matrix3;
    const img: Point = [0.42, 0.66];
    const floor = applyHomography(H_TRUE, img) as Point;
    const back = applyHomography(inv, floor) as Point;
    expect(back[0]).toBeCloseTo(img[0], 9);
    expect(back[1]).toBeCloseTo(img[1], 9);
  });
});

describe('symmetricEigen', () => {
  it('diagonalizes a symmetric matrix', () => {
    const m = [
      [4, 1, 2],
      [1, 3, 0],
      [2, 0, 5],
    ];
    const { values, vectors } = symmetricEigen(m);
    for (let k = 0; k < 3; k += 1) {
      const v = vectors.map((row) => row[k]!);
      const mv = m.map((row) => row.reduce((s, x, j) => s + x * v[j]!, 0));
      mv.forEach((x, i) => expect(x).toBeCloseTo(values[k]! * v[i]!, 9));
    }
  });
});

describe('estimateHomography', () => {
  it('recovers a known mapping from 6 points', () => {
    const src: Point[] = [
      [0.1, 0.4],
      [0.9, 0.45],
      [0.85, 0.95],
      [0.15, 0.9],
      [0.5, 0.6],
      [0.3, 0.75],
    ];
    const dst = project(H_TRUE, src);
    const result = estimateHomography(src, dst);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(rmse(reprojectionErrors(result.h, src, dst))).toBeLessThan(1e-6);
    const test: Point = [0.42, 0.66];
    const expected = applyHomography(H_TRUE, test) as Point;
    const got = applyHomography(result.h, test) as Point;
    expect(got[0]).toBeCloseTo(expected[0], 6);
    expect(got[1]).toBeCloseTo(expected[1], 6);
  });

  it('is exact for four points', () => {
    const src: Point[] = [
      [0, 0.5],
      [1, 0.5],
      [1, 1],
      [0, 1],
    ];
    const dst: Point[] = [
      [0, 0],
      [10, 0],
      [10, 5],
      [0, 5],
    ];
    const result = estimateHomography(src, dst);
    expect(result.ok).toBe(true);
    if (result.ok) reprojectionErrors(result.h, src, dst).forEach((e) => expect(e).toBeLessThan(1e-6));
  });

  it('rejects degenerate input like compute_homography', () => {
    const sq: Point[] = [
      [0, 0],
      [1, 0],
      [1, 1],
      [0, 1],
    ];
    const issue = (src: Point[], dst: Point[]) => {
      const r = estimateHomography(src, dst);
      return r.ok ? null : r.issue;
    };
    expect(issue(sq.slice(0, 3), sq.slice(0, 3))).toBe('too_few_points');
    expect(issue(sq, sq.slice(0, 3))).toBe('count_mismatch');
    expect(
      issue(
        [
          [0, 0],
          [0.25, 0.25],
          [0.5, 0.5],
          [1, 1],
        ],
        sq,
      ),
    ).toBe('collinear');
    expect(
      issue(
        [
          [0, 0],
          [0.5, 0],
          [1, 0],
          [0, 1],
        ],
        sq,
      ),
    ).toBe('collinear');
    expect(
      issue(
        [
          [0, 0],
          [0, 0],
          [1, 1],
          [0, 1],
        ],
        sq,
      ),
    ).toBe('degenerate');
  });
});

describe('projectFloorGrid', () => {
  it('projects 1 m grid lines into the image', () => {
    const src: Point[] = [
      [0, 0.5],
      [1, 0.5],
      [1, 1],
      [0, 1],
    ];
    const dst: Point[] = [
      [0, 0],
      [10, 0],
      [10, 5],
      [0, 5],
    ];
    const result = estimateHomography(src, dst);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const inv = invertHomography(result.h, [5, 2.5]) as Matrix3;
    const lines = projectFloorGrid(inv, 10, 5);
    // 11 vertical + 6 horizontal lines, all inside the lower half of the frame.
    expect(lines.length).toBe(17);
    for (const line of lines) {
      for (const p of line) {
        expect(p[0]).toBeGreaterThanOrEqual(-1e-6);
        expect(p[0]).toBeLessThanOrEqual(1 + 1e-6);
        expect(p[1]).toBeGreaterThanOrEqual(0.5 - 1e-6);
        expect(p[1]).toBeLessThanOrEqual(1 + 1e-6);
      }
    }
  });
});
