/**
 * Privacy-mask editing helpers (CV-FR-03). Masks are normalized polygons that the edge blacks
 * out before analysis or storage; they are validated like the backend (`validate_polygon` with
 * `min_area=1e-5`, at most 32 masks).
 */
import type { Point } from '@/contracts';
import { MAX_PRIVACY_MASKS, MIN_MASK_AREA } from '@/contracts';
import { roundPoint, validatePolygon, type GeometryIssue } from '@/lib/geometry';

export interface MaskDraft {
  id: string;
  points: Point[];
}

type SavedMasks = readonly (readonly (readonly number[])[])[];

/** Editor drafts from the camera's saved masks (ids `saved-<n>`). */
export function masksToDrafts(masks: SavedMasks): MaskDraft[] {
  return masks.map((poly, i) => ({
    id: `saved-${i + 1}`,
    points: poly.map((p): Point => [Number(p[0]), Number(p[1])]),
  }));
}

/** Request payload for `PUT /cameras/{id}/privacy-masks` (coordinates rounded to 5 decimals). */
export function draftsToMasks(drafts: readonly MaskDraft[]): [number, number][][] {
  return drafts.map((d) => d.points.map((p) => roundPoint(p)));
}

/** Validation issue per mask id (only invalid masks are present). */
export function maskIssues(drafts: readonly MaskDraft[]): Map<string, GeometryIssue> {
  const out = new Map<string, GeometryIssue>();
  for (const d of drafts) {
    const result = validatePolygon(d.points, { minArea: MIN_MASK_AREA });
    if (!result.ok) out.set(d.id, result.issue);
  }
  return out;
}

export function canAddMask(count: number): boolean {
  return count < MAX_PRIVACY_MASKS;
}

/** True when the drafts describe exactly the saved masks (same order, within `tolerance`). */
export function masksMatchSaved(drafts: readonly MaskDraft[], saved: SavedMasks, tolerance = 1e-6): boolean {
  if (drafts.length !== saved.length) return false;
  return drafts.every((d, i) => {
    const poly = saved[i];
    if (!poly || poly.length !== d.points.length) return false;
    return d.points.every((p, j) => {
      const q = poly[j];
      return Boolean(q) && Math.abs(p[0] - Number(q?.[0])) <= tolerance && Math.abs(p[1] - Number(q?.[1])) <= tolerance;
    });
  });
}
