/**
 * Homography helpers for floor calibration (CV-FR-04).
 *
 * The backend is authoritative (`POST /cameras/{id}/calibration/preview` returns the matrix,
 * RMSE and warnings). These helpers let the calibration editor draw a projected 1 m floor grid
 * onto the camera image: we invert the image -> floor matrix and project floor lines back into
 * the frame. `estimateHomography` (normalized DLT, like `compute_homography`) gives a live local
 * estimate while points are being placed.
 */
import type { Point } from '@/contracts';

export type Matrix3 = number[][];

const EPS = 1e-9;

export function isMatrix3(m: unknown): m is Matrix3 {
  return (
    Array.isArray(m) &&
    m.length === 3 &&
    m.every((row) => Array.isArray(row) && row.length === 3 && row.every((v) => typeof v === 'number' && Number.isFinite(v)))
  );
}

export function determinant3(m: Matrix3): number {
  const [a, b, c] = m as [number[], number[], number[]];
  return (
    a[0]! * (b[1]! * c[2]! - b[2]! * c[1]!) -
    a[1]! * (b[0]! * c[2]! - b[2]! * c[0]!) +
    a[2]! * (b[0]! * c[1]! - b[1]! * c[0]!)
  );
}

/** Inverse of a 3x3 matrix, or `null` when it is (numerically) singular. */
export function invert3(m: Matrix3): Matrix3 | null {
  if (!isMatrix3(m)) return null;
  const det = determinant3(m);
  if (!Number.isFinite(det) || Math.abs(det) < 1e-15) return null;
  const [a, b, c] = m as [number[], number[], number[]];
  const inv: Matrix3 = [
    [b[1]! * c[2]! - b[2]! * c[1]!, a[2]! * c[1]! - a[1]! * c[2]!, a[1]! * b[2]! - a[2]! * b[1]!],
    [b[2]! * c[0]! - b[0]! * c[2]!, a[0]! * c[2]! - a[2]! * c[0]!, a[2]! * b[0]! - a[0]! * b[2]!],
    [b[0]! * c[1]! - b[1]! * c[0]!, a[1]! * c[0]! - a[0]! * c[1]!, a[0]! * b[1]! - a[1]! * b[0]!],
  ];
  return inv.map((row) => row.map((v) => v / det));
}

export function multiply3(a: Matrix3, b: Matrix3): Matrix3 {
  const out: Matrix3 = [
    [0, 0, 0],
    [0, 0, 0],
    [0, 0, 0],
  ];
  for (let i = 0; i < 3; i += 1) {
    for (let j = 0; j < 3; j += 1) {
      let s = 0;
      for (let k = 0; k < 3; k += 1) s += a[i]![k]! * b[k]![j]!;
      out[i]![j] = s;
    }
  }
  return out;
}

/** Projects a point; `null` when it maps beyond the horizon (w <= 0) or is not finite. */
export function applyHomography(h: Matrix3, p: readonly [number, number] | readonly number[]): Point | null {
  const x = p[0]!;
  const y = p[1]!;
  const u = h[0]![0]! * x + h[0]![1]! * y + h[0]![2]!;
  const v = h[1]![0]! * x + h[1]![1]! * y + h[1]![2]!;
  const w = h[2]![0]! * x + h[2]![1]! * y + h[2]![2]!;
  if (!(w > EPS)) return null;
  const out: Point = [u / w, v / w];
  return Number.isFinite(out[0]) && Number.isFinite(out[1]) ? out : null;
}

/**
 * Inverse of an image -> floor homography (floor metres -> normalized image). The sign is
 * chosen so that w > 0 for points in front of the camera, matching `applyHomography`.
 */
export function invertHomography(h: Matrix3, floorReference?: readonly [number, number]): Matrix3 | null {
  const inv = invert3(h);
  if (!inv) return null;
  if (floorReference) {
    const w = inv[2]![0]! * floorReference[0] + inv[2]![1]! * floorReference[1] + inv[2]![2]!;
    if (w < 0) return inv.map((row) => row.map((v) => -v));
  }
  return inv;
}

/** Per-pair distance between projected `src` and `dst` (Infinity for invalid projections). */
export function reprojectionErrors(h: Matrix3, src: readonly Point[], dst: readonly Point[]): number[] {
  return src.map((p, i) => {
    const q = applyHomography(h, p);
    const d = dst[i];
    if (!q || !d) return Number.POSITIVE_INFINITY;
    return Math.hypot(q[0] - d[0], q[1] - d[1]);
  });
}

export function rmse(errors: readonly number[]): number {
  if (errors.length === 0 || errors.some((e) => !Number.isFinite(e))) return Number.POSITIVE_INFINITY;
  return Math.sqrt(errors.reduce((s, e) => s + e * e, 0) / errors.length);
}

// --------------------------------------------------------------------------------------------
// Estimation (normalized DLT)
// --------------------------------------------------------------------------------------------

export type HomographyIssue = 'count_mismatch' | 'too_few_points' | 'non_finite' | 'degenerate' | 'collinear' | 'horizon';

export type HomographyResult = { ok: true; h: Matrix3 } | { ok: false; issue: HomographyIssue };

function normalizationTransform(pts: readonly Point[]): Matrix3 | null {
  const n = pts.length;
  const cx = pts.reduce((s, p) => s + p[0], 0) / n;
  const cy = pts.reduce((s, p) => s + p[1], 0) / n;
  const meanDist = pts.reduce((s, p) => s + Math.hypot(p[0] - cx, p[1] - cy), 0) / n;
  if (meanDist < EPS) return null;
  const s = Math.SQRT2 / meanDist;
  return [
    [s, 0, -s * cx],
    [0, s, -s * cy],
    [0, 0, 1],
  ];
}

function generalPositionIssue(pts: readonly Point[]): HomographyIssue | null {
  const uniq: Point[] = [];
  for (const p of pts) {
    if (!uniq.some((q) => Math.abs(q[0] - p[0]) < 1e-9 && Math.abs(q[1] - p[1]) < 1e-9)) uniq.push(p);
  }
  if (uniq.length < 4) return 'degenerate';
  const xs = uniq.map((p) => p[0]);
  const ys = uniq.map((p) => p[1]);
  const extent = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
  if (extent < EPS) return 'degenerate';
  // All points on one line: the 2x2 covariance has a ~zero eigenvalue.
  const mx = xs.reduce((a, b) => a + b, 0) / xs.length;
  const my = ys.reduce((a, b) => a + b, 0) / ys.length;
  let sxx = 0;
  let syy = 0;
  let sxy = 0;
  for (const p of uniq) {
    sxx += (p[0] - mx) ** 2;
    syy += (p[1] - my) ** 2;
    sxy += (p[0] - mx) * (p[1] - my);
  }
  const tr = sxx + syy;
  const disc = Math.sqrt(Math.max(0, ((sxx - syy) / 2) ** 2 + sxy * sxy));
  const l1 = tr / 2 + disc;
  const l2 = tr / 2 - disc;
  if (Math.sqrt(Math.max(0, l2)) < 1e-6 * Math.max(1, Math.sqrt(l1))) return 'collinear';
  if (uniq.length === 4) {
    const tol = 1e-4 * extent * extent;
    const idx = [
      [0, 1, 2],
      [0, 1, 3],
      [0, 2, 3],
      [1, 2, 3],
    ];
    for (const [i, j, k] of idx) {
      const a = uniq[i!]!;
      const b = uniq[j!]!;
      const c = uniq[k!]!;
      const o = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
      if (Math.abs(o) < tol) return 'collinear';
    }
  }
  return null;
}

/** Jacobi eigen-decomposition of a symmetric matrix; returns eigenvalues and column vectors. */
export function symmetricEigen(matrix: readonly number[][]): { values: number[]; vectors: number[][] } {
  const n = matrix.length;
  const a = matrix.map((row) => row.slice());
  const v: number[][] = Array.from({ length: n }, (_, i) => Array.from({ length: n }, (__, j) => (i === j ? 1 : 0)));
  for (let sweep = 0; sweep < 100; sweep += 1) {
    let off = 0;
    for (let p = 0; p < n; p += 1) for (let q = p + 1; q < n; q += 1) off += a[p]![q]! ** 2;
    if (off < 1e-30) break;
    for (let p = 0; p < n; p += 1) {
      for (let q = p + 1; q < n; q += 1) {
        const apq = a[p]![q]!;
        if (Math.abs(apq) < 1e-300) continue;
        const theta = (a[q]![q]! - a[p]![p]!) / (2 * apq);
        const t = (theta >= 0 ? 1 : -1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
        const c = 1 / Math.sqrt(t * t + 1);
        const s = t * c;
        for (let k = 0; k < n; k += 1) {
          const akp = a[k]![p]!;
          const akq = a[k]![q]!;
          a[k]![p] = c * akp - s * akq;
          a[k]![q] = s * akp + c * akq;
        }
        for (let k = 0; k < n; k += 1) {
          const apk = a[p]![k]!;
          const aqk = a[q]![k]!;
          a[p]![k] = c * apk - s * aqk;
          a[q]![k] = s * apk + c * aqk;
        }
        for (let k = 0; k < n; k += 1) {
          const vkp = v[k]![p]!;
          const vkq = v[k]![q]!;
          v[k]![p] = c * vkp - s * vkq;
          v[k]![q] = s * vkp + c * vkq;
        }
      }
    }
  }
  return { values: a.map((row, i) => row[i]!), vectors: v };
}

/**
 * Least-squares homography mapping `src` -> `dst` (needs >= 4 pairs in general position).
 * Mirrors `compute_homography`: Hartley normalization, DLT, unit Frobenius norm, w > 0 at the
 * source centroid, and every source point on the valid side of the horizon.
 */
export function estimateHomography(src: readonly Point[], dst: readonly Point[]): HomographyResult {
  if (src.length !== dst.length) return { ok: false, issue: 'count_mismatch' };
  if (src.length < 4) return { ok: false, issue: 'too_few_points' };
  if ([...src, ...dst].some((p) => !Number.isFinite(p[0]) || !Number.isFinite(p[1]))) {
    return { ok: false, issue: 'non_finite' };
  }
  const issue = generalPositionIssue(src) ?? generalPositionIssue(dst);
  if (issue) return { ok: false, issue };

  const ts = normalizationTransform(src);
  const td = normalizationTransform(dst);
  if (!ts || !td) return { ok: false, issue: 'degenerate' };
  const norm = (t: Matrix3, p: Point): Point => [t[0]![0]! * p[0] + t[0]![2]!, t[1]![1]! * p[1] + t[1]![2]!];

  // Accumulate AᵀA (9x9) from the DLT rows.
  const ata = Array.from({ length: 9 }, () => new Array<number>(9).fill(0));
  for (let i = 0; i < src.length; i += 1) {
    const [x, y] = norm(ts, src[i]!);
    const [u, v] = norm(td, dst[i]!);
    const rows = [
      [-x, -y, -1, 0, 0, 0, u * x, u * y, u],
      [0, 0, 0, -x, -y, -1, v * x, v * y, v],
    ];
    for (const r of rows) {
      for (let a = 0; a < 9; a += 1) {
        for (let b = 0; b < 9; b += 1) ata[a]![b]! += r[a]! * r[b]!;
      }
    }
  }
  const { values, vectors } = symmetricEigen(ata);
  let minIdx = 0;
  for (let i = 1; i < 9; i += 1) if (values[i]! < values[minIdx]!) minIdx = i;
  const hv = vectors.map((row) => row[minIdx]!);
  const hn: Matrix3 = [hv.slice(0, 3), hv.slice(3, 6), hv.slice(6, 9)];
  const tdInv = invert3(td);
  if (!tdInv) return { ok: false, issue: 'degenerate' };
  let h = multiply3(multiply3(tdInv, hn), ts);
  const fro = Math.sqrt(h.flat().reduce((s, x) => s + x * x, 0));
  if (!Number.isFinite(fro) || fro < EPS) return { ok: false, issue: 'degenerate' };
  h = h.map((row) => row.map((x) => x / fro));
  const cx = src.reduce((s, p) => s + p[0], 0) / src.length;
  const cy = src.reduce((s, p) => s + p[1], 0) / src.length;
  if (h[2]![0]! * cx + h[2]![1]! * cy + h[2]![2]! < 0) h = h.map((row) => row.map((x) => -x));
  if (Math.abs(determinant3(h)) < 1e-15) return { ok: false, issue: 'degenerate' };
  for (const p of src) {
    if (!(h[2]![0]! * p[0] + h[2]![1]! * p[1] + h[2]![2]! > EPS)) return { ok: false, issue: 'horizon' };
  }
  return { ok: true, h };
}

// --------------------------------------------------------------------------------------------
// Floor grid overlay
// --------------------------------------------------------------------------------------------

/**
 * Polylines (normalized image coordinates) of a floor grid with lines every `step` metres
 * across `widthM` x `heightM`, projected through `floorToImage`. Lines are split where they
 * pass beyond the horizon or far outside the frame.
 */
export function projectFloorGrid(
  floorToImage: Matrix3,
  widthM: number,
  heightM: number,
  options: { step?: number; sample?: number; bounds?: number } = {},
): Point[][] {
  const step = options.step ?? 1;
  const sample = options.sample ?? Math.max(0.05, Math.min(widthM, heightM) / 200);
  const bounds = options.bounds ?? 1.5;
  const lines: Point[][] = [];
  const inBounds = (p: Point) => p[0] >= -bounds && p[0] <= 1 + bounds && p[1] >= -bounds && p[1] <= 1 + bounds;

  const trace = (from: Point, to: Point) => {
    const length = Math.hypot(to[0] - from[0], to[1] - from[1]);
    const steps = Math.max(1, Math.ceil(length / sample));
    let current: Point[] = [];
    for (let i = 0; i <= steps; i += 1) {
      const t = i / steps;
      const q = applyHomography(floorToImage, [from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t]);
      if (q && inBounds(q)) {
        current.push(q);
      } else if (current.length > 0) {
        if (current.length > 1) lines.push(current);
        current = [];
      }
    }
    if (current.length > 1) lines.push(current);
  };

  if (!(widthM > 0) || !(heightM > 0) || !(step > 0)) return lines;
  for (let x = 0; x <= widthM + 1e-9; x += step) trace([x, 0], [x, heightM]);
  for (let y = 0; y <= heightM + 1e-9; y += step) trace([0, y], [widthM, y]);
  return lines;
}
