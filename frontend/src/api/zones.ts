import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  Shift,
  ShiftCreate,
  ShiftUpdate,
  UUID,
  Zone,
  ZoneCreate,
  ZonesQuery,
  ZoneTemplate,
  ZoneUpdate,
  ZoneVersion,
} from './types';

// --- Zones --------------------------------------------------------------------------------
export const listZones = (q: ZonesQuery, signal?: AbortSignal) =>
  http.get<Zone[]>(
    '/zones',
    { store_id: q.store_id, camera_id: q.camera_id, include_inactive: q.include_inactive ? true : undefined },
    { signal },
  );
export const getZone = (id: UUID, signal?: AbortSignal) => http.get<Zone>(`/zones/${seg(id)}`, undefined, { signal });
/** 400 `invalid_geometry` with a user-safe message. */
export const createZone = (body: ZoneCreate) => http.post<Zone>('/zones', body);
/** Changing points/type/in_side creates a new version. */
export const updateZone = (id: UUID, body: ZoneUpdate) => http.patch<Zone>(`/zones/${seg(id)}`, body);
/** Soft delete (`active=false`, version closed). */
export const deleteZone = (id: UUID) => http.delete(`/zones/${seg(id)}`);
/** Newest first. */
export const listZoneVersions = (id: UUID, signal?: AbortSignal) =>
  http.get<ZoneVersion[]>(`/zones/${seg(id)}/versions`, undefined, { signal });

export const listZoneTemplates = (signal?: AbortSignal) => http.get<ZoneTemplate[]>('/zone-templates', undefined, { signal });
/** Snapshot of the camera's active zones. */
export const createZoneTemplate = (body: { name: string; camera_id: UUID }) => http.post<ZoneTemplate>('/zone-templates', body);
export const applyZoneTemplate = (id: UUID, body: { camera_id: UUID; replace_existing?: boolean }) =>
  http.post<Zone[]>(`/zone-templates/${seg(id)}/apply`, body);
export const deleteZoneTemplate = (id: UUID) => http.delete(`/zone-templates/${seg(id)}`);

export function useZones(q: ZonesQuery, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.zones.list(q),
    queryFn: ({ signal }) => listZones(q, signal),
    ...pickQueryOpts(opts),
    enabled: (opts?.enabled ?? true) && Boolean(q.store_id || q.camera_id),
  });
}

export function useZone(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.zones.detail(id ?? ''),
    queryFn: ({ signal }) => getZone(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

export function useZoneVersions(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.zones.versions(id ?? ''),
    queryFn: ({ signal }) => listZoneVersions(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

export function useZoneTemplates(opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.zones.templates,
    queryFn: ({ signal }) => listZoneTemplates(signal),
    ...pickQueryOpts(opts),
  });
}

/**
 * Plain mutations that refresh zone lists afterwards. The zone editor layers optimistic
 * updates on top (see `features/zones`).
 */
export function useCreateZone() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createZone,
    onSettled: () => qc.invalidateQueries({ queryKey: ['zones', 'list'] }),
  });
}

export function useUpdateZone() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: ZoneUpdate }) => updateZone(id, body),
    onSuccess: (zone) => {
      qc.setQueryData(qk.zones.detail(zone.id), zone);
      void qc.invalidateQueries({ queryKey: qk.zones.versions(zone.id) });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ['zones', 'list'] }),
  });
}

export function useDeleteZone() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: UUID) => deleteZone(id),
    onSettled: () => qc.invalidateQueries({ queryKey: ['zones', 'list'] }),
  });
}

export function useCreateZoneTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createZoneTemplate,
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.zones.templates }),
  });
}

export function useApplyZoneTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, cameraId, replace }: { id: UUID; cameraId: UUID; replace: boolean }) =>
      applyZoneTemplate(id, { camera_id: cameraId, replace_existing: replace }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['zones', 'list'] }),
  });
}

export function useDeleteZoneTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: deleteZoneTemplate,
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.zones.templates }),
  });
}

// --- Shifts -------------------------------------------------------------------------------
export const listShifts = (storeId: UUID, signal?: AbortSignal) =>
  http.get<Shift[]>('/shifts', { store_id: storeId }, { signal });
/** Zones must be work/counter zones of the store. */
export const createShift = (body: ShiftCreate) => http.post<Shift>('/shifts', body);
export const updateShift = (id: UUID, body: ShiftUpdate) => http.patch<Shift>(`/shifts/${seg(id)}`, body);
export const deleteShift = (id: UUID) => http.delete(`/shifts/${seg(id)}`);

export function useShifts(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.shifts.list(storeId ?? ''),
    queryFn: ({ signal }) => listShifts(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, storeId),
  });
}

export function useCreateShift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createShift,
    onSuccess: (shift) => qc.invalidateQueries({ queryKey: qk.shifts.list(shift.store_id) }),
  });
}

export function useUpdateShift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: ShiftUpdate }) => updateShift(id, body),
    onSuccess: (shift) => qc.invalidateQueries({ queryKey: qk.shifts.list(shift.store_id) }),
  });
}

export function useDeleteShift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: UUID; storeId: UUID }) => deleteShift(id),
    onSuccess: (_v, { storeId }) => qc.invalidateQueries({ queryKey: qk.shifts.list(storeId) }),
  });
}
