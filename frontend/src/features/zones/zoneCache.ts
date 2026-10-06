/**
 * Pure helpers for optimistic updates of a cached `Zone[]` list (`qk.zones.list({ camera_id })`).
 * Every helper returns `undefined` for an uncached list (React Query then leaves the cache
 * alone) and keeps the backend's ordering (name, then creation time).
 *
 * Rollbacks patch only the affected zone instead of restoring a whole-list snapshot, so
 * concurrent mutations on other zones are not undone.
 */
import type { Zone, ZoneCreate, ZoneUpdate } from '@/api/types';
import { defaultZoneColor } from './zoneDraft';

const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

export function compareZones(a: Zone, b: Zone): number {
  return collator.compare(a.name, b.name) || a.created_at.localeCompare(b.created_at);
}

/** Replaces the zone with the same id, or inserts it at its sorted position. */
export function upsertZone(list: readonly Zone[] | undefined, zone: Zone): Zone[] | undefined {
  if (!list) return undefined;
  const idx = list.findIndex((z) => z.id === zone.id);
  if (idx >= 0) return list.map((z, i) => (i === idx ? zone : z));
  const at = list.findIndex((z) => compareZones(zone, z) < 0);
  const next = list.slice();
  next.splice(at === -1 ? next.length : at, 0, zone);
  return next;
}

/** Swaps the entry `id` (e.g. an optimistic zone with a local id) for `zone`. */
export function replaceZone(list: readonly Zone[] | undefined, id: string, zone: Zone): Zone[] | undefined {
  if (!list) return undefined;
  if (!list.some((z) => z.id === id)) return upsertZone(list, zone);
  return list.filter((z) => z.id === id || z.id !== zone.id).map((z) => (z.id === id ? zone : z));
}

export function removeZone(list: readonly Zone[] | undefined, id: string): Zone[] | undefined {
  if (!list) return undefined;
  return list.some((z) => z.id === id) ? list.filter((z) => z.id !== id) : list.slice();
}

/** Puts a deleted zone back at its previous index (rollback of an optimistic delete). */
export function restoreZone(list: readonly Zone[] | undefined, zone: Zone, index: number): Zone[] | undefined {
  if (!list) return undefined;
  if (list.some((z) => z.id === zone.id)) return list.slice();
  const next = list.slice();
  next.splice(Math.max(0, Math.min(index, next.length)), 0, zone);
  return next;
}

/** Optimistic copy of a zone that is being created (mirrors the backend defaults). */
export function zoneFromCreate(body: ZoneCreate, id: string, storeId: string, now: string): Zone {
  return {
    id,
    store_id: storeId,
    camera_id: body.camera_id,
    name: body.name,
    type: body.type,
    version: 1,
    points: body.points,
    in_side: body.in_side ?? 'right',
    counting_group: body.counting_group ?? null,
    capacity: body.capacity ?? null,
    role: body.role ?? null,
    is_table: body.is_table ?? false,
    seats: body.seats ?? null,
    phone_exempt: body.type === 'break_room' ? true : (body.phone_exempt ?? false),
    color: body.color ?? defaultZoneColor(body.type),
    floor_points: null,
    area_m2: null,
    active: true,
    created_at: now,
    updated_at: now,
  };
}

/** Optimistic result of a PATCH: changed fields applied, version bumped for geometry changes. */
export function applyZoneUpdate(zone: Zone, body: ZoneUpdate, now: string): Zone {
  const createsVersion = body.points !== undefined || body.type !== undefined || body.in_side !== undefined;
  const next: Zone = { ...zone, updated_at: now };
  if (body.name !== undefined) next.name = body.name;
  if (body.type !== undefined) next.type = body.type;
  if (body.points !== undefined) next.points = body.points;
  if (body.in_side !== undefined) next.in_side = body.in_side;
  if (body.counting_group !== undefined) next.counting_group = body.counting_group;
  if (body.capacity !== undefined) next.capacity = body.capacity;
  if (body.role !== undefined) next.role = body.role;
  if (body.is_table !== undefined) next.is_table = body.is_table;
  if (body.seats !== undefined) next.seats = body.seats;
  if (body.phone_exempt !== undefined) next.phone_exempt = body.phone_exempt;
  if (body.color !== undefined) next.color = body.color;
  if (next.type !== 'seating') {
    next.is_table = false;
    next.seats = null;
  }
  if (next.type === 'break_room') next.phone_exempt = true;
  if (createsVersion) next.version = zone.version + 1;
  return next;
}
