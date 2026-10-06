import { describe, expect, it } from 'vitest';
import type { Point } from '@/contracts';
import {
  bboxFootPoint,
  bboxIou,
  distanceToPolygon,
  isSimplePolygon,
  lineNormal,
  lineSide,
  pointInPolygon,
  polygonArea,
  polygonCentroid,
  removeVertex,
  segmentIntersectionPoint,
  segmentsIntersect,
  translateWithinFrame,
  validateLine,
  validatePolygon,
} from './geometry';

const SQUARE: Point[] = [
  [0.1, 0.1],
  [0.5, 0.1],
  [0.5, 0.5],
  [0.1, 0.5],
];

describe('pointInPolygon', () => {
  it('handles inside, outside and boundary points', () => {
    expect(pointInPolygon([0.3, 0.3], SQUARE)).toBe(true);
    expect(pointInPolygon([0.6, 0.3], SQUARE)).toBe(false);
    expect(pointInPolygon([0.1, 0.3], SQUARE)).toBe(true); // on an edge
    expect(pointInPolygon([0.5, 0.5], SQUARE)).toBe(true); // on a vertex
    expect(pointInPolygon([0.3, 0.3], [[0, 0], [1, 1]])).toBe(false); // degenerate
  });

  it('works for concave polygons', () => {
    const concave: Point[] = [[0, 0], [1, 0], [1, 1], [0.5, 0.4], [0, 1]];
    expect(pointInPolygon([0.2, 0.5], concave)).toBe(true);
    expect(pointInPolygon([0.5, 0.8], concave)).toBe(false);
  });
});

describe('area and centroid', () => {
  it('computes shoelace area and centroid', () => {
    expect(polygonArea(SQUARE)).toBeCloseTo(0.16, 10);
    const [cx, cy] = polygonCentroid(SQUARE);
    expect(cx).toBeCloseTo(0.3, 10);
    expect(cy).toBeCloseTo(0.3, 10);
    expect(polygonArea([[0, 0], [1, 1]])).toBe(0);
  });
});

describe('isSimplePolygon', () => {
  it('detects self-intersections, repeated and collinear vertices', () => {
    expect(isSimplePolygon(SQUARE)).toBe(true);
    expect(isSimplePolygon([[0, 0], [1, 1], [1, 0], [0, 1]])).toBe(false); // bow-tie
    expect(isSimplePolygon([[0, 0], [0, 0], [1, 1]])).toBe(false);
    expect(isSimplePolygon([[0, 0], [0.5, 0.5], [1, 1]])).toBe(false); // collinear triangle
  });
});

describe('segments', () => {
  it('intersects and computes the crossing point', () => {
    expect(segmentsIntersect([0, 0], [1, 1], [0, 1], [1, 0])).toBe(true);
    expect(segmentsIntersect([0, 0], [1, 0], [0, 1], [1, 1])).toBe(false);
    expect(segmentsIntersect([0, 0], [1, 0], [1, 0], [2, 0])).toBe(true); // touching endpoints
    const p = segmentIntersectionPoint([0, 0], [1, 1], [0, 1], [1, 0]);
    expect(p?.[0]).toBeCloseTo(0.5);
    expect(p?.[1]).toBeCloseTo(0.5);
    expect(segmentIntersectionPoint([0, 0], [1, 0], [0, 1], [1, 1])).toBeNull();
  });
});

describe('line sides (screen convention, y down)', () => {
  it('below a left-to-right line is the right-hand side', () => {
    const a: Point = [0, 0.5];
    const b: Point = [1, 0.5];
    expect(lineSide(a, b, [0.5, 0.9])).toBe(1);
    expect(lineSide(a, b, [0.5, 0.1])).toBe(-1);
    expect(lineSide(a, b, [0.5, 0.5])).toBe(0);
  });

  it('lineNormal points to the requested side', () => {
    const a: Point = [0.2, 0.5];
    const b: Point = [0.8, 0.5];
    const right = lineNormal(a, b, 'right');
    expect(right[0]).toBeCloseTo(0);
    expect(right[1]).toBeCloseTo(1);
    const mid: Point = [0.5 + right[0] * 0.1, 0.5 + right[1] * 0.1];
    expect(lineSide(a, b, mid)).toBe(1);
    const left = lineNormal(a, b, 'left');
    expect(lineSide(a, b, [0.5 + left[0] * 0.1, 0.5 + left[1] * 0.1])).toBe(-1);
  });
});

describe('bbox helpers', () => {
  it('computes foot point and IoU', () => {
    const foot = bboxFootPoint([0.2, 0.1, 0.4, 0.9]);
    expect(foot[0]).toBeCloseTo(0.3);
    expect(foot[1]).toBeCloseTo(0.9);
    expect(bboxIou([0, 0, 1, 1], [0, 0, 1, 1])).toBeCloseTo(1);
    expect(bboxIou([0, 0, 1, 1], [2, 2, 3, 3])).toBe(0);
    expect(bboxIou([0, 0, 2, 2], [1, 1, 3, 3])).toBeCloseTo(1 / 7);
  });
});

describe('distanceToPolygon', () => {
  it('is zero inside and the edge distance outside', () => {
    expect(distanceToPolygon([0.3, 0.3], SQUARE)).toBe(0);
    expect(distanceToPolygon([0.6, 0.3], SQUARE)).toBeCloseTo(0.1);
  });
});

describe('validatePolygon (mirrors the backend)', () => {
  it('reports the same errors as validate_polygon', () => {
    const issue = (pts: Point[]) => {
      const r = validatePolygon(pts);
      return r.ok ? null : r.issue.code;
    };
    expect(issue([[0, 0], [1, 1]])).toBe('too_few_points');
    expect(issue([[0, 0], [1.5, 0], [1, 1]])).toBe('out_of_frame');
    expect(issue([[0, 0], [1, 1], [1, 0], [0, 1]])).toBe('self_intersecting');
    expect(issue([[0, 0], [0.001, 0], [0.001, 0.001]])).toBe('too_small');
    expect(issue([[0, 0], [Number.NaN, 0], [1, 1]])).toBe('non_finite');
    const many = Array.from({ length: 65 }, (_, i): Point => {
      const a = (i / 65) * Math.PI * 2;
      return [0.5 + 0.4 * Math.cos(a), 0.5 + 0.4 * Math.sin(a)];
    });
    expect(issue(many)).toBe('too_many_points');
  });

  it('clamps tiny overshoots from UI rounding', () => {
    const r = validatePolygon([[0, 0], [1.0000001, 0], [1, 1]]);
    expect(r.ok).toBe(true);
    if (r.ok) expect(r.points[1]).toEqual([1, 0]);
  });

  it('accepts a smaller minimum area for privacy masks', () => {
    const tiny: Point[] = [[0, 0], [0.006, 0], [0.006, 0.006]];
    expect(validatePolygon(tiny).ok).toBe(false);
    expect(validatePolygon(tiny, { minArea: 1e-5 }).ok).toBe(true);
  });
});

describe('validateLine', () => {
  it('validates point count and length', () => {
    expect(validateLine([[0.1, 0.5], [0.9, 0.5]])).toEqual({ ok: true, points: [[0.1, 0.5], [0.9, 0.5]] });
    const three = validateLine([[0, 0], [1, 1], [0.5, 0.5]]);
    expect(three.ok ? null : three.issue.code).toBe('line_point_count');
    const short = validateLine([[0.5, 0.5], [0.505, 0.5]]);
    expect(short.ok ? null : short.issue.code).toBe('line_too_short');
  });
});

describe('editing helpers', () => {
  it('keeps translated shapes inside the frame', () => {
    const moved = translateWithinFrame(SQUARE, 0.8, -0.5);
    expect(Math.max(...moved.map((p) => p[0]))).toBeCloseTo(1);
    expect(Math.min(...moved.map((p) => p[1]))).toBeCloseTo(0);
    expect(polygonArea(moved)).toBeCloseTo(polygonArea(SQUARE));
  });

  it('never removes below three vertices', () => {
    const tri: Point[] = [[0, 0], [1, 0], [0, 1]];
    expect(removeVertex(tri, 0)).toHaveLength(3);
    expect(removeVertex(SQUARE, 0)).toHaveLength(3);
  });
});
