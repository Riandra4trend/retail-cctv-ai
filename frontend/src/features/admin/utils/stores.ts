/** Store create / edit form (docs/api.md §3, limits from the backend `StoreCreate` model). */
import type { OccupancyMode, Store, StoreCreate, StoreUpdate, UUID } from '@/api/types';
import { isValidLocalTime, normalizeLocalTime } from '@/contracts';
import { fromTimeWindows, sameWindows, toTimeWindows, windowsIssues, type WindowDraft, type WindowIssue } from './openingHours';
import { sameList } from './staffRoles';
import { canonicalTimeZone, timeZoneIssue } from './timezones';

export const STORE_CODE_RE = /^[A-Za-z0-9][A-Za-z0-9_\-.]*$/;
export const STORE_LIMITS = { nameMax: 200, codeMax: 64, addressMax: 1000, capacityMin: 1, capacityMax: 100_000 } as const;
/** Server defaults for new stores. */
export const DEFAULT_DAY_RESET = '04:00';
export const DEFAULT_OCCUPANCY_MODE: OccupancyMode = 'hybrid';

export interface StoreDraft {
  name: string;
  code: string;
  /** '' = no region */
  region_id: UUID | '';
  address: string;
  timezone: string;
  /** '' = no capacity configured */
  capacity: string;
  occupancy_mode: OccupancyMode;
  day_reset_time: string;
  /** empty = inherit the organization's staff roles */
  staff_roles: string[];
  /** empty = always open */
  opening_hours: WindowDraft[];
}

export function newStoreDraft(timezone: string, regionId: UUID | '' = ''): StoreDraft {
  return {
    name: '',
    code: '',
    region_id: regionId,
    address: '',
    timezone,
    capacity: '',
    occupancy_mode: DEFAULT_OCCUPANCY_MODE,
    day_reset_time: DEFAULT_DAY_RESET,
    staff_roles: [],
    opening_hours: [],
  };
}

export function storeToDraft(s: Store): StoreDraft {
  return {
    name: s.name,
    code: s.code,
    region_id: s.region_id ?? '',
    address: s.address ?? '',
    timezone: s.timezone,
    capacity: s.capacity === null || s.capacity === undefined ? '' : String(s.capacity),
    occupancy_mode: s.occupancy_mode,
    day_reset_time: normalizeLocalTime(s.day_reset_time ?? DEFAULT_DAY_RESET),
    staff_roles: [...(s.staff_roles ?? [])],
    opening_hours: fromTimeWindows(s.opening_hours),
  };
}

export interface StoreIssues {
  name?: 'required' | 'too_long';
  code?: 'required' | 'too_long' | 'pattern';
  address?: 'too_long';
  timezone?: 'required' | 'invalid';
  capacity?: 'integer' | 'range';
  day_reset_time?: 'invalid';
  region_id?: 'required';
  opening_hours?: WindowIssue[][];
  opening_hours_too_many?: true;
}

/** `null` for an empty value, `NaN` for anything that is not a whole number. */
export function parseCapacity(raw: string): number | null {
  const v = raw.trim();
  if (!v) return null;
  return /^\d+$/.test(v) ? Number(v) : Number.NaN;
}

export function validateStoreDraft(d: StoreDraft, opts: { regionRequired?: boolean } = {}): StoreIssues {
  const issues: StoreIssues = {};
  const name = d.name.trim();
  if (!name) issues.name = 'required';
  else if (name.length > STORE_LIMITS.nameMax) issues.name = 'too_long';

  const code = d.code.trim();
  if (!code) issues.code = 'required';
  else if (code.length > STORE_LIMITS.codeMax) issues.code = 'too_long';
  else if (!STORE_CODE_RE.test(code)) issues.code = 'pattern';

  if (d.address.trim().length > STORE_LIMITS.addressMax) issues.address = 'too_long';

  const tz = timeZoneIssue(d.timezone);
  if (tz) issues.timezone = tz;

  const capacity = parseCapacity(d.capacity);
  if (capacity !== null) {
    if (Number.isNaN(capacity)) issues.capacity = 'integer';
    else if (capacity < STORE_LIMITS.capacityMin || capacity > STORE_LIMITS.capacityMax) issues.capacity = 'range';
  }

  if (!isValidLocalTime(d.day_reset_time)) issues.day_reset_time = 'invalid';
  if (opts.regionRequired && !d.region_id) issues.region_id = 'required';

  const windows = windowsIssues(d.opening_hours);
  if (!windows.valid) {
    issues.opening_hours = windows.rows;
    if (windows.tooMany) issues.opening_hours_too_many = true;
  }
  return issues;
}

export function storeIssuesEmpty(issues: StoreIssues): boolean {
  return Object.keys(issues).length === 0;
}

export function buildStoreCreate(d: StoreDraft): StoreCreate {
  return {
    name: d.name.trim(),
    code: d.code.trim(),
    region_id: d.region_id || null,
    address: d.address.trim() || null,
    timezone: canonicalTimeZone(d.timezone) ?? d.timezone.trim(),
    opening_hours: toTimeWindows(d.opening_hours),
    capacity: parseCapacity(d.capacity),
    occupancy_mode: d.occupancy_mode,
    day_reset_time: normalizeLocalTime(d.day_reset_time),
    staff_roles: [...d.staff_roles],
  };
}

/** Changed fields only; `null` when nothing changed. */
export function buildStoreUpdate(s: Store, d: StoreDraft): StoreUpdate | null {
  const next = buildStoreCreate(d);
  const body: StoreUpdate = {};
  if (next.name !== s.name) body.name = next.name;
  if (next.code !== s.code) body.code = next.code;
  if ((next.region_id ?? null) !== (s.region_id ?? null)) body.region_id = next.region_id ?? null;
  if ((next.address ?? null) !== (s.address ?? null)) body.address = next.address ?? null;
  if (next.timezone !== s.timezone) body.timezone = next.timezone;
  if (!sameWindows(next.opening_hours ?? [], s.opening_hours ?? [])) body.opening_hours = next.opening_hours;
  if ((next.capacity ?? null) !== (s.capacity ?? null)) body.capacity = next.capacity ?? null;
  if (next.occupancy_mode !== s.occupancy_mode) body.occupancy_mode = next.occupancy_mode;
  if (next.day_reset_time !== normalizeLocalTime(s.day_reset_time ?? '')) body.day_reset_time = next.day_reset_time;
  if (!sameList(next.staff_roles ?? [], s.staff_roles ?? [])) body.staff_roles = next.staff_roles;
  return Object.keys(body).length > 0 ? body : null;
}
