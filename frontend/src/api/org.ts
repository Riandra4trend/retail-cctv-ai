import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  EdgeDevice,
  EdgeDeviceWithToken,
  Floor,
  FloorCreate,
  FloorUpdate,
  Organization,
  OrgUpdate,
  Region,
  Store,
  StoreCreate,
  StoreUpdate,
  UUID,
} from './types';

// --- Organization -------------------------------------------------------------------------
export const getOrg = (signal?: AbortSignal) => http.get<Organization>('/org', undefined, { signal });
export const updateOrg = (body: OrgUpdate) => http.patch<Organization>('/org', body);

export function useOrg(opts?: QueryOpts) {
  return useQuery({ queryKey: qk.org, queryFn: ({ signal }) => getOrg(signal), ...pickQueryOpts(opts) });
}

export function useUpdateOrg() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: updateOrg,
    onSuccess: (org) => {
      qc.setQueryData(qk.org, org);
      void qc.invalidateQueries({ queryKey: qk.me });
    },
  });
}

// --- Regions ------------------------------------------------------------------------------
export const listRegions = (signal?: AbortSignal) => http.get<Region[]>('/regions', undefined, { signal });
export const createRegion = (body: { name: string }) => http.post<Region>('/regions', body);
export const updateRegion = (id: UUID, body: { name: string }) => http.patch<Region>(`/regions/${seg(id)}`, body);
export const deleteRegion = (id: UUID) => http.delete(`/regions/${seg(id)}`);

export function useRegions(opts?: QueryOpts) {
  return useQuery({ queryKey: qk.regions, queryFn: ({ signal }) => listRegions(signal), ...pickQueryOpts(opts) });
}

export function useCreateRegion() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: createRegion, onSuccess: () => qc.invalidateQueries({ queryKey: qk.regions }) });
}

export function useUpdateRegion() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: UUID; name: string }) => updateRegion(id, { name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.regions }),
  });
}

export function useDeleteRegion() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: deleteRegion, onSuccess: () => qc.invalidateQueries({ queryKey: qk.regions }) });
}

// --- Stores -------------------------------------------------------------------------------
export const listStores = (signal?: AbortSignal) => http.get<Store[]>('/stores', undefined, { signal });
export const getStore = (id: UUID, signal?: AbortSignal) => http.get<Store>(`/stores/${seg(id)}`, undefined, { signal });
export const createStore = (body: StoreCreate) => http.post<Store>('/stores', body);
export const updateStore = (id: UUID, body: StoreUpdate) => http.patch<Store>(`/stores/${seg(id)}`, body);
export const deleteStore = (id: UUID) => http.delete(`/stores/${seg(id)}`);

export function useStores(opts?: QueryOpts) {
  return useQuery({ queryKey: qk.stores.list(), queryFn: ({ signal }) => listStores(signal), ...pickQueryOpts(opts) });
}

export function useStoreDetail(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.stores.detail(id ?? ''),
    queryFn: ({ signal }) => getStore(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

function invalidateStores(qc: QueryClient) {
  void qc.invalidateQueries({ queryKey: qk.stores.all });
  void qc.invalidateQueries({ queryKey: qk.me });
  void qc.invalidateQueries({ queryKey: qk.regions });
}

export function useCreateStore() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: createStore, onSuccess: () => invalidateStores(qc) });
}

export function useUpdateStore() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: StoreUpdate }) => updateStore(id, body),
    onSuccess: () => invalidateStores(qc),
  });
}

export function useDeleteStore() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: deleteStore, onSuccess: () => invalidateStores(qc) });
}

// --- Floors -------------------------------------------------------------------------------
export const listFloors = (storeId: UUID, signal?: AbortSignal) =>
  http.get<Floor[]>(`/stores/${seg(storeId)}/floors`, undefined, { signal });
export const createFloor = (storeId: UUID, body: FloorCreate) => http.post<Floor>(`/stores/${seg(storeId)}/floors`, body);
export const updateFloor = (id: UUID, body: FloorUpdate) => http.patch<Floor>(`/floors/${seg(id)}`, body);
export const deleteFloor = (id: UUID) => http.delete(`/floors/${seg(id)}`);
/** multipart `file` (png/jpeg/webp ≤ 10 MB) */
export const uploadFloorPlan = (id: UUID, file: File) => {
  const form = new FormData();
  form.append('file', file);
  return http.put<Floor>(`/floors/${seg(id)}/plan`, form);
};

export function useFloors(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.stores.floors(storeId ?? ''),
    queryFn: ({ signal }) => listFloors(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, storeId),
  });
}

export function useCreateFloor() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ storeId, body }: { storeId: UUID; body: FloorCreate }) => createFloor(storeId, body),
    onSuccess: (floor) => qc.invalidateQueries({ queryKey: qk.stores.floors(floor.store_id) }),
  });
}

export function useUpdateFloor() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: FloorUpdate }) => updateFloor(id, body),
    onSuccess: (floor) => qc.invalidateQueries({ queryKey: qk.stores.floors(floor.store_id) }),
  });
}

export function useDeleteFloor() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: UUID; storeId: UUID }) => deleteFloor(id),
    onSuccess: (_v, { storeId }) => qc.invalidateQueries({ queryKey: qk.stores.floors(storeId) }),
  });
}

export function useUploadFloorPlan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, file }: { id: UUID; file: File }) => uploadFloorPlan(id, file),
    onSuccess: (floor) => qc.invalidateQueries({ queryKey: qk.stores.floors(floor.store_id) }),
  });
}

// --- Edge devices -------------------------------------------------------------------------
export const listEdgeDevices = (storeId: UUID, signal?: AbortSignal) =>
  http.get<EdgeDevice[]>(`/stores/${seg(storeId)}/edge-devices`, undefined, { signal });
export const createEdgeDevice = (storeId: UUID, body: { name: string }) =>
  http.post<EdgeDeviceWithToken>(`/stores/${seg(storeId)}/edge-devices`, body);
export const rotateEdgeToken = (id: UUID) => http.post<EdgeDeviceWithToken>(`/edge-devices/${seg(id)}/rotate-token`);
export const deleteEdgeDevice = (id: UUID) => http.delete(`/edge-devices/${seg(id)}`);

export function useEdgeDevices(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.stores.edgeDevices(storeId ?? ''),
    queryFn: ({ signal }) => listEdgeDevices(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, storeId),
  });
}

export function useCreateEdgeDevice() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ storeId, name }: { storeId: UUID; name: string }) => createEdgeDevice(storeId, { name }),
    onSuccess: (device) => qc.invalidateQueries({ queryKey: qk.stores.edgeDevices(device.store_id) }),
  });
}

export function useRotateEdgeToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: rotateEdgeToken,
    onSuccess: (device) => qc.invalidateQueries({ queryKey: qk.stores.edgeDevices(device.store_id) }),
  });
}

export function useDeleteEdgeDevice() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: UUID; storeId: UUID }) => deleteEdgeDevice(id),
    onSuccess: (_v, { storeId }) => qc.invalidateQueries({ queryKey: qk.stores.edgeDevices(storeId) }),
  });
}
