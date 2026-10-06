/**
 * Zone editor model (CV-FR-10..15): an editable draft per zone, client-side validation that
 * mirrors the backend (`backend/app/schemas/zones.py`, `validate_zone_geometry`) and the
 * draft -> `ZoneCreate` / `ZoneUpdate` payloads (an update only carries the changed fields).
 */
import type { Zone, ZoneCreate, ZoneUpdate } from '@/api/types';
import {
  CAPACITY,
  COUNTING_GROUP_MAX,
  isLineZoneType,
  normalizeRole,
  SEATS,
  ZONE_TYPES,
  type LineSide,
  type Point,
  type ZoneType,
} from '@/contracts';
import { clampPoint, roundPoint, validateLine, validatePolygon, type GeometryIssue } from '@/lib/geometry';
import { ZONE_TYPE_COLORS } from '@/lib/palette';

/** Area types (everything except the entrance line). */
export const POLYGON_ZONE_TYPES: readonly ZoneType[] = ZONE_TYPES.filter((type) => !isLineZoneType(type));
/** Types that can be tied to a staff role (CV-FR-12). */
export const ROLE_ZONE_TYPES: readonly ZoneType[] = ['work', 'counter'];
export const ZONE_NAME_MAX = 200;
/** Points are stored with 6 decimals by the backend. */
const POINT_DECIMALS = 6;
const POINT_EPS = 5e-7;
const FALLBACK_COLOR = '#3b82f6';
const COLOR_RE = /^#[0-9a-f]{6}$/i;
/** Prefix of local ids for zones that are not saved yet. */
export const LOCAL_ID_PREFIX = 'new-';

export function isLocalId(id: string): boolean {
  return id.startsWith(LOCAL_ID_PREFIX);
}

export function zoneKind(type: ZoneType): 'polygon' | 'line' {
  return isLineZoneType(type) ? 'line' : 'polygon';
}

export function defaultZoneColor(type: ZoneType): string {
  return ZONE_TYPE_COLORS[type] ?? FALLBACK_COLOR;
}

export function supportsRole(type: ZoneType): boolean {
  return ROLE_ZONE_TYPES.includes(type);
}

/** Editable values of a zone. Numeric fields are kept as strings while typing. */
export interface ZoneDraft {
  /** Shape id: the zone id, or a local `new-<n>` id for an unsaved zone. */
  id: string;
  /** Saved zone this draft edits; `null` for a new zone. */
  zoneId: string | null;
  name: string;
  /** True while the name is the generated default (it then follows type changes). */
  autoName: boolean;
  type: ZoneType;
  points: Point[];
  inSide: LineSide;
  color: string;
  capacity: string;
  role: string;
  isTable: boolean;
  seats: string;
  phoneExempt: boolean;
  countingGroup: string;
}

export function draftFromZone(zone: Zone): ZoneDraft {
  return {
    id: zone.id,
    zoneId: zone.id,
    name: zone.name,
    autoName: false,
    type: zone.type,
    points: zone.points.map((p): Point => [p[0], p[1]]),
    inSide: zone.in_side,
    color: zone.color.toLowerCase(),
    capacity: zone.capacity === null ? '' : String(zone.capacity),
    role: zone.role ?? '',
    isTable: zone.is_table,
    seats: zone.seats === null ? '' : String(zone.seats),
    phoneExempt: zone.phone_exempt,
    countingGroup: zone.counting_group ?? '',
  };
}

/** Draft for a freshly drawn shape: lines become entrance lines, polygons work zones. */
export function newDraft(id: string, kind: 'polygon' | 'line', points: readonly Point[], name: string): ZoneDraft {
  const type: ZoneType = kind === 'line' ? 'entrance_line' : 'work';
  return {
    id,
    zoneId: null,
    name,
    autoName: true,
    type,
    points: points.map((p): Point => [p[0], p[1]]),
    inSide: 'right',
    color: defaultZoneColor(type),
    capacity: '',
    role: '',
    isTable: false,
    seats: '',
    phoneExempt: false,
    countingGroup: '',
  };
}

/**
 * Type change: a line cannot become an area (and vice versa); the colour follows the type
 * unless it was customised; fields that do not apply to the new type are cleared; break rooms
 * always allow phone use.
 */
export function withZoneType(draft: ZoneDraft, type: ZoneType, autoName?: (type: ZoneType) => string): ZoneDraft {
  if (type === draft.type || isLineZoneType(type) !== isLineZoneType(draft.type)) return draft;
  const next: ZoneDraft = { ...draft, type };
  if (draft.color.toLowerCase() === defaultZoneColor(draft.type).toLowerCase()) next.color = defaultZoneColor(type);
  if (!supportsRole(type)) next.role = '';
  if (type !== 'seating') {
    next.isTable = false;
    next.seats = '';
  }
  if (type === 'break_room') next.phoneExempt = true;
  else if (draft.type === 'break_room') next.phoneExempt = false;
  if (draft.autoName && autoName) next.name = autoName(type);
  return next;
}

/** `''` -> `null`, a whole number -> that number, anything else -> `NaN`. */
export function parseOptionalInt(value: string): number | null {
  const v = value.trim();
  if (v === '') return null;
  const n = Number(v);
  return Number.isInteger(n) ? n : Number.NaN;
}

/** Draft values as the API sees them (backend-enforced rules applied). */
export interface NormalizedZone {
  name: string;
  type: ZoneType;
  points: Point[];
  in_side: LineSide;
  color: string;
  capacity: number | null;
  role: string | null;
  is_table: boolean;
  seats: number | null;
  phone_exempt: boolean;
  counting_group: string | null;
}

export function normalizeDraft(draft: ZoneDraft): NormalizedZone {
  const seating = draft.type === 'seating';
  const role = draft.role.trim();
  const group = draft.countingGroup.trim();
  return {
    name: draft.name.trim(),
    type: draft.type,
    points: draft.points.map((p) => roundPoint(clampPoint(p), POINT_DECIMALS)),
    in_side: draft.inSide,
    color: draft.color.toLowerCase(),
    capacity: parseOptionalInt(draft.capacity),
    role: role ? (normalizeRole(role) ?? role) : null,
    is_table: seating ? draft.isTable : false,
    seats: seating ? parseOptionalInt(draft.seats) : null,
    phone_exempt: draft.type === 'break_room' ? true : draft.phoneExempt,
    counting_group: group || null,
  };
}

// ------------------------------------------------------------------------------- validation

export interface DraftIssues {
  name?: 'required' | 'tooLong';
  capacity?: 'range';
  seats?: 'range';
  countingGroup?: 'tooLong';
  color?: 'invalid';
  /** First geometry problem (translate with `geometry.<code>`). */
  geometry?: GeometryIssue;
}

/** Same checks as the backend: polygons via `validate_polygon`, entrance lines via `validate_line`. */
export function geometryIssue(type: ZoneType, points: readonly Point[]): GeometryIssue | null {
  const result = isLineZoneType(type) ? validateLine(points) : validatePolygon(points);
  return result.ok ? null : result.issue;
}

function inRange(value: number | null, min: number, max: number): boolean {
  return value === null || (Number.isInteger(value) && value >= min && value <= max);
}

export function validateDraft(draft: ZoneDraft): DraftIssues {
  const issues: DraftIssues = {};
  const name = draft.name.trim();
  if (!name) issues.name = 'required';
  else if (name.length > ZONE_NAME_MAX) issues.name = 'tooLong';
  if (!inRange(parseOptionalInt(draft.capacity), CAPACITY.min, CAPACITY.max)) issues.capacity = 'range';
  if (draft.type === 'seating' && !inRange(parseOptionalInt(draft.seats), SEATS.min, SEATS.max)) issues.seats = 'range';
  if (draft.countingGroup.trim().length > COUNTING_GROUP_MAX) issues.countingGroup = 'tooLong';
  if (!COLOR_RE.test(draft.color)) issues.color = 'invalid';
  const geometry = geometryIssue(draft.type, draft.points);
  if (geometry) issues.geometry = geometry;
  return issues;
}

export function hasIssues(issues: DraftIssues): boolean {
  return Object.keys(issues).length > 0;
}

// --------------------------------------------------------------------------------- payloads

export function buildZoneCreate(draft: ZoneDraft, cameraId: string): ZoneCreate {
  const n = normalizeDraft(draft);
  const body: ZoneCreate = { camera_id: cameraId, name: n.name, type: n.type, points: n.points, color: n.color };
  if (isLineZoneType(n.type)) {
    body.in_side = n.in_side;
    if (n.counting_group) body.counting_group = n.counting_group;
    return body;
  }
  if (n.capacity !== null) body.capacity = n.capacity;
  if (n.role && supportsRole(n.type)) body.role = n.role;
  if (n.type === 'seating') {
    body.is_table = n.is_table;
    if (n.seats !== null) body.seats = n.seats;
  }
  body.phone_exempt = n.phone_exempt;
  return body;
}

export function samePoints(a: readonly Point[], b: readonly Point[], eps = POINT_EPS): boolean {
  if (a.length !== b.length) return false;
  return a.every((p, i) => {
    const q = b[i];
    return q !== undefined && Math.abs(p[0] - q[0]) <= eps && Math.abs(p[1] - q[1]) <= eps;
  });
}

export interface ZoneDiff {
  /** Only the fields that differ from the saved zone. */
  body: ZoneUpdate;
  /** Points, type or in-side changed: the backend closes the current version and opens N+1. */
  createsVersion: boolean;
  changed: boolean;
}

export function diffZone(draft: ZoneDraft, zone: Zone): ZoneDiff {
  const n = normalizeDraft(draft);
  const body: ZoneUpdate = {};
  if (n.name !== zone.name) body.name = n.name;
  if (n.type !== zone.type) body.type = n.type;
  if (!samePoints(n.points, zone.points)) body.points = n.points;
  if (n.in_side !== zone.in_side) body.in_side = n.in_side;
  if (n.color !== zone.color.toLowerCase()) body.color = n.color;
  if (n.capacity !== zone.capacity) body.capacity = n.capacity;
  if (n.role !== zone.role) body.role = n.role;
  if (n.is_table !== zone.is_table) body.is_table = n.is_table;
  if (n.seats !== zone.seats) body.seats = n.seats;
  if (n.phone_exempt !== zone.phone_exempt) body.phone_exempt = n.phone_exempt;
  if (n.counting_group !== zone.counting_group) body.counting_group = n.counting_group;
  const createsVersion = body.type !== undefined || body.points !== undefined || body.in_side !== undefined;
  return { body, createsVersion, changed: Object.keys(body).length > 0 };
}

/** A new zone is always dirty; a saved one when its draft differs from the server copy. */
export function isDraftDirty(draft: ZoneDraft, zone: Zone | null | undefined): boolean {
  return !zone || diffZone(draft, zone).changed;
}
