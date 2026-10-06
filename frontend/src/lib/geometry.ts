/**
 * Planar geometry ported from `contracts/cctv_contracts/geometry.py` so the zone and mask
 * editors validate exactly like the backend (CV-FR-10..13, CV-FR-03).
 *
 * Image space is normalized [0, 1] with y pointing DOWN. Line sides are "left"/"right" as seen
 * on screen when walking from A to B.
 */
import {
  MAX_POLYGON_POINTS,
  MIN_LINE_LENGTH,
  MIN_POLYGON_AREA,
  type LineSide,
  type Point,
} from '@/contracts';

export type PointLike = readonly [number, number] | readonly number[];

const EPS = 1e-9;

/** Twice the signed area of triangle abc (cross product ab x ac). */
export function orient(a: PointLike, b: PointLike, c: PointLike): number {
  return (b[0]! - a[0]!) * (c[1]! - a[1]!) - (b[1]! - a[1]!) * (c[0]! - a[0]!);
}

export function dist(a: PointLike, b: PointLike): number {
  return Math.hypot(b[0]! - a[0]!, b[1]! - a[1]!);
}

/** True if `p` lies on the closed segment ab (within eps). */
export function onSegment(a: PointLike, b: PointLike, p: PointLike, eps = 1e-9): boolean {
  const length = dist(a, b);
  if (length < eps) return dist(a, p) <= eps;
  if (Math.abs(orient(a, b, p)) / length > eps) return false;
  return (
    Math.min(a[0]!, b[0]!) - eps <= p[0]! &&
    p[0]! <= Math.max(a[0]!, b[0]!) + eps &&
    Math.min(a[1]!, b[1]!) - eps <= p[1]! &&
    p[1]! <= Math.max(a[1]!, b[1]!) + eps
  );
}

/** True if closed segments p1p2 and q1q2 intersect (including touching / collinear overlap). */
export function segmentsIntersect(p1: PointLike, p2: PointLike, q1: PointLike, q2: PointLike): boolean {
  const d1 = orient(q1, q2, p1);
  const d2 = orient(q1, q2, p2);
  const d3 = orient(p1, p2, q1);
  const d4 = orient(p1, p2, q2);
  if (
    ((d1 > EPS && d2 < -EPS) || (d1 < -EPS && d2 > EPS)) &&
    ((d3 > EPS && d4 < -EPS) || (d3 < -EPS && d4 > EPS))
  ) {
    return true;
  }
  return (
    (Math.abs(d1) <= EPS && onSegment(q1, q2, p1)) ||
    (Math.abs(d2) <= EPS && onSegment(q1, q2, p2)) ||
    (Math.abs(d3) <= EPS && onSegment(p1, p2, q1)) ||
    (Math.abs(d4) <= EPS && onSegment(p1, p2, q2))
  );
}

/** Intersection point of two segments, or `null` if they do not cross (or are parallel). */
export function segmentIntersectionPoint(p1: PointLike, p2: PointLike, q1: PointLike, q2: PointLike): Point | null {
  const r = [p2[0]! - p1[0]!, p2[1]! - p1[1]!] as const;
  const s = [q2[0]! - q1[0]!, q2[1]! - q1[1]!] as const;
  const denom = r[0] * s[1] - r[1] * s[0];
  if (Math.abs(denom) < EPS) return null;
  const qp = [q1[0]! - p1[0]!, q1[1]! - p1[1]!] as const;
  const t = (qp[0] * s[1] - qp[1] * s[0]) / denom;
  const u = (qp[0] * r[1] - qp[1] * r[0]) / denom;
  if (t >= -EPS && t <= 1 + EPS && u >= -EPS && u <= 1 + EPS) {
    return [p1[0]! + t * r[0], p1[1]! + t * r[1]];
  }
  return null;
}

/**
 * Side of `p` relative to the directed line A->B (y down): +1 right-hand side as seen on screen
 * when walking from A to B, -1 left, 0 on the line.
 */
export function lineSide(a: PointLike, b: PointLike, p: PointLike, eps = 1e-9): -1 | 0 | 1 {
  const cross = orient(a, b, p);
  if (cross > eps) return 1;
  if (cross < -eps) return -1;
  return 0;
}

export function sideNameToSign(side: LineSide): 1 | -1 {
  return side === 'right' ? 1 : -1;
}

/**
 * Unit normal of A->B pointing to `side` in image space (y down). The right-hand normal of
 * direction (dx, dy) is (-dy, dx).
 */
export function lineNormal(a: PointLike, b: PointLike, side: LineSide): Point {
  const dx = b[0]! - a[0]!;
  const dy = b[1]! - a[1]!;
  const len = Math.hypot(dx, dy) || 1;
  const right: Point = [-dy / len, dx / len];
  return side === 'right' ? right : [-right[0], -right[1]];
}

/** Unsigned area (shoelace). */
export function polygonArea(poly: readonly PointLike[]): number {
  const n = poly.length;
  if (n < 3) return 0;
  let s = 0;
  for (let i = 0; i < n; i += 1) {
    const p = poly[i]!;
    const q = poly[(i + 1) % n]!;
    s += p[0]! * q[1]! - q[0]! * p[1]!;
  }
  return Math.abs(s) / 2;
}

/** Area centroid; falls back to the vertex mean for degenerate polygons. */
export function polygonCentroid(poly: readonly PointLike[]): Point {
  const n = poly.length;
  if (n === 0) throw new Error('empty polygon');
  let a = 0;
  let cx = 0;
  let cy = 0;
  for (let i = 0; i < n; i += 1) {
    const p = poly[i]!;
    const q = poly[(i + 1) % n]!;
    const f = p[0]! * q[1]! - q[0]! * p[1]!;
    a += f;
    cx += (p[0]! + q[0]!) * f;
    cy += (p[1]! + q[1]!) * f;
  }
  if (Math.abs(a) < EPS) {
    return [poly.reduce((s, p) => s + p[0]!, 0) / n, poly.reduce((s, p) => s + p[1]!, 0) / n];
  }
  a *= 0.5;
  return [cx / (6 * a), cy / (6 * a)];
}

/** Ray casting point-in-polygon test; points on the boundary count as inside. */
export function pointInPolygon(pt: PointLike, poly: readonly PointLike[]): boolean {
  const n = poly.length;
  if (n < 3) return false;
  const x = pt[0]!;
  const y = pt[1]!;
  let inside = false;
  let j = n - 1;
  for (let i = 0; i < n; i += 1) {
    const xi = poly[i]![0]!;
    const yi = poly[i]![1]!;
    const xj = poly[j]![0]!;
    const yj = poly[j]![1]!;
    if (onSegment([xi, yi], [xj, yj], [x, y])) return true;
    if (yi > y !== yj > y) {
      const xInt = ((xj - xi) * (y - yi)) / (yj - yi) + xi;
      if (x < xInt) inside = !inside;
    }
    j = i;
  }
  return inside;
}

export function distancePointSegment(p: PointLike, a: PointLike, b: PointLike): number {
  const ax = a[0]!;
  const ay = a[1]!;
  const dx = b[0]! - ax;
  const dy = b[1]! - ay;
  const l2 = dx * dx + dy * dy;
  if (l2 < EPS * EPS) return dist(p, a);
  const t = Math.max(0, Math.min(1, ((p[0]! - ax) * dx + (p[1]! - ay) * dy) / l2));
  return Math.hypot(p[0]! - (ax + t * dx), p[1]! - (ay + t * dy));
}

/** Euclidean distance from `pt` to the polygon boundary (0 if inside). */
export function distanceToPolygon(pt: PointLike, poly: readonly PointLike[]): number {
  if (pointInPolygon(pt, poly)) return 0;
  let best = Number.POSITIVE_INFINITY;
  for (let i = 0; i < poly.length; i += 1) {
    best = Math.min(best, distancePointSegment(pt, poly[i]!, poly[(i + 1) % poly.length]!));
  }
  return best;
}

/** True if no two non-adjacent edges intersect and no consecutive vertices coincide. */
export function isSimplePolygon(poly: readonly PointLike[]): boolean {
  const n = poly.length;
  if (n < 3) return false;
  for (let i = 0; i < n; i += 1) {
    if (dist(poly[i]!, poly[(i + 1) % n]!) < EPS) return false;
  }
  if (n === 3) return Math.abs(orient(poly[0]!, poly[1]!, poly[2]!)) > EPS;
  for (let i = 0; i < n; i += 1) {
    for (let j = i + 1; j < n; j += 1) {
      if (j === i + 1 || (i === 0 && j === n - 1)) continue;
      if (segmentsIntersect(poly[i]!, poly[(i + 1) % n]!, poly[j]!, poly[(j + 1) % n]!)) return false;
    }
  }
  return true;
}

/** Bottom-centre of a box – the point that touches the floor for a standing person. */
export function bboxFootPoint(xyxy: readonly number[]): Point {
  return [(xyxy[0]! + xyxy[2]!) / 2, xyxy[3]!];
}

export function bboxIou(a: readonly number[], b: readonly number[]): number {
  const ix1 = Math.max(a[0]!, b[0]!);
  const iy1 = Math.max(a[1]!, b[1]!);
  const ix2 = Math.min(a[2]!, b[2]!);
  const iy2 = Math.min(a[3]!, b[3]!);
  const inter = Math.max(0, ix2 - ix1) * Math.max(0, iy2 - iy1);
  if (inter <= 0) return 0;
  const ua = (a[2]! - a[0]!) * (a[3]! - a[1]!) + (b[2]! - b[0]!) * (b[3]! - b[1]!) - inter;
  return ua > 0 ? inter / ua : 0;
}

// --------------------------------------------------------------------------------------------
// Validation (mirrors validate_polygon / validate_line)
// --------------------------------------------------------------------------------------------

export type GeometryIssueCode =
  | 'too_few_points'
  | 'too_many_points'
  | 'invalid_point'
  | 'non_finite'
  | 'out_of_frame'
  | 'self_intersecting'
  | 'too_small'
  | 'line_point_count'
  | 'line_too_short';

export interface GeometryIssue {
  code: GeometryIssueCode;
  /** Offending point index, when relevant. */
  index?: number;
  /** English message equivalent to the backend's (UI translates by `code`). */
  message: string;
}

export type GeometryResult = { ok: true; points: Point[] } | { ok: false; issue: GeometryIssue };

function checkPoints(points: readonly PointLike[], normalized: boolean): GeometryResult {
  const out: Point[] = [];
  for (let idx = 0; idx < points.length; idx += 1) {
    const p = points[idx]!;
    if (p.length !== 2) {
      return { ok: false, issue: { code: 'invalid_point', index: idx, message: `point ${idx} must have exactly two coordinates` } };
    }
    let x = Number(p[0]);
    let y = Number(p[1]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      return { ok: false, issue: { code: 'non_finite', index: idx, message: `point ${idx} has a non-finite coordinate` } };
    }
    if (normalized && !(x >= -1e-6 && x <= 1 + 1e-6 && y >= -1e-6 && y <= 1 + 1e-6)) {
      return {
        ok: false,
        issue: {
          code: 'out_of_frame',
          index: idx,
          message: `point ${idx} (${x.toFixed(4)}, ${y.toFixed(4)}) is outside the frame; coordinates must be in [0, 1]`,
        },
      };
    }
    if (normalized) {
      x = Math.min(1, Math.max(0, x));
      y = Math.min(1, Math.max(0, y));
    }
    out.push([x, y]);
  }
  return { ok: true, points: out };
}

/** Validate a zone / privacy-mask polygon; returns clamped points or the first issue. */
export function validatePolygon(
  points: readonly PointLike[],
  options: { normalized?: boolean; minArea?: number } = {},
): GeometryResult {
  const normalized = options.normalized ?? true;
  const minArea = options.minArea ?? MIN_POLYGON_AREA;
  if (points.length < 3) return { ok: false, issue: { code: 'too_few_points', message: 'a polygon needs at least 3 points' } };
  if (points.length > MAX_POLYGON_POINTS) {
    return {
      ok: false,
      issue: { code: 'too_many_points', message: `a polygon can have at most ${MAX_POLYGON_POINTS} points` },
    };
  }
  const checked = checkPoints(points, normalized);
  if (!checked.ok) return checked;
  if (!isSimplePolygon(checked.points)) {
    return { ok: false, issue: { code: 'self_intersecting', message: 'the polygon edges cross each other or repeat a vertex' } };
  }
  if (polygonArea(checked.points) < minArea) {
    return { ok: false, issue: { code: 'too_small', message: 'the polygon is too small' } };
  }
  return checked;
}

/** Validate a counting line (exactly two distinct points). */
export function validateLine(points: readonly PointLike[], options: { normalized?: boolean } = {}): GeometryResult {
  const normalized = options.normalized ?? true;
  if (points.length !== 2) {
    return { ok: false, issue: { code: 'line_point_count', message: 'a counting line needs exactly 2 points' } };
  }
  const checked = checkPoints(points, normalized);
  if (!checked.ok) return checked;
  if (dist(checked.points[0]!, checked.points[1]!) < (normalized ? MIN_LINE_LENGTH : EPS)) {
    return { ok: false, issue: { code: 'line_too_short', message: 'the counting line is too short' } };
  }
  return checked;
}

// --------------------------------------------------------------------------------------------
// Editing helpers
// --------------------------------------------------------------------------------------------

export function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}

export function clampPoint(p: PointLike): Point {
  return [clamp01(p[0]!), clamp01(p[1]!)];
}

export function midpoint(a: PointLike, b: PointLike): Point {
  return [(a[0]! + b[0]!) / 2, (a[1]! + b[1]!) / 2];
}

/** Rounds normalized coordinates to 5 decimals (≈ 0.02 px on a 4K frame). */
export function roundPoint(p: PointLike, decimals = 5): Point {
  const f = 10 ** decimals;
  return [Math.round(p[0]! * f) / f, Math.round(p[1]! * f) / f];
}

/** Moves all points by (dx, dy) while keeping every point inside the frame. */
export function translateWithinFrame(points: readonly PointLike[], dx: number, dy: number): Point[] {
  if (points.length === 0) return [];
  const xs = points.map((p) => p[0]!);
  const ys = points.map((p) => p[1]!);
  const cdx = Math.min(Math.max(dx, -Math.min(...xs)), 1 - Math.max(...xs));
  const cdy = Math.min(Math.max(dy, -Math.min(...ys)), 1 - Math.max(...ys));
  return points.map((p) => [p[0]! + cdx, p[1]! + cdy]);
}

export function insertVertex(points: readonly Point[], afterIndex: number, point: Point): Point[] {
  const out = points.slice();
  out.splice(afterIndex + 1, 0, point);
  return out;
}

/** Removes a vertex unless that would leave fewer than `minPoints`. */
export function removeVertex(points: readonly Point[], index: number, minPoints = 3): Point[] {
  if (points.length <= minPoints) return points.slice();
  return points.filter((_, i) => i !== index);
}

export function replaceVertex(points: readonly Point[], index: number, point: Point): Point[] {
  return points.map((p, i) => (i === index ? point : p));
}
