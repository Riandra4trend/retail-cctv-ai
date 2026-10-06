import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  Calibration,
  CalibrationInput,
  Camera,
  CameraCreate,
  CameraUpdate,
  DiscoveredCamera,
  DiscoverRequest,
  ProbeResult,
  SnapshotQuery,
  UUID,
} from './types';

export const listCameras = (storeId: UUID, signal?: AbortSignal) =>
  http.get<Camera[]>('/cameras', { store_id: storeId }, { signal });
export const getCamera = (id: UUID, signal?: AbortSignal) => http.get<Camera>(`/cameras/${seg(id)}`, undefined, { signal });
export const createCamera = (body: CameraCreate) => http.post<Camera>('/cameras', body);
export const updateCamera = (id: UUID, body: CameraUpdate) => http.patch<Camera>(`/cameras/${seg(id)}`, body);
/** Soft delete; the camera's zones are deactivated. */
export const deleteCamera = (id: UUID) => http.delete(`/cameras/${seg(id)}`);

/** ONVIF discovery through the store's edge box (503 `edge_unavailable` / 504 `edge_timeout`). */
export const discoverCameras = (storeId: UUID, body: DiscoverRequest) =>
  http.post<DiscoveredCamera[]>(`/stores/${seg(storeId)}/cameras/discover`, body);
/** Opens a stream URL on the edge and reports resolution/fps/codec plus a snapshot. */
export const probeCamera = (storeId: UUID, url: string) =>
  http.post<ProbeResult>(`/stores/${seg(storeId)}/cameras/probe`, { url });

/**
 * JPEG snapshot through the edge (audited `snapshot.live`). `masked=false` needs
 * `cameras.manage` and is only for the privacy-mask editor.
 */
export const getCameraSnapshot = (id: UUID, query: SnapshotQuery = {}, signal?: AbortSignal) =>
  http.blob(`/cameras/${seg(id)}/snapshot`, { masked: query.masked ?? true, width: query.width ?? 1280 }, { signal });

export const putPrivacyMasks = (id: UUID, masks: [number, number][][]) =>
  http.put<Camera>(`/cameras/${seg(id)}/privacy-masks`, { masks });
export const previewCalibration = (id: UUID, body: CalibrationInput) =>
  http.post<Calibration>(`/cameras/${seg(id)}/calibration/preview`, body);
export const saveCalibration = (id: UUID, body: CalibrationInput) => http.put<Camera>(`/cameras/${seg(id)}/calibration`, body);
export const deleteCalibration = (id: UUID) =>
  http.delete<Camera>(`/cameras/${seg(id)}/calibration`, { responseType: 'json' });
/** Accept the current view as the reference after a "moved" alert. */
export const resetCameraReference = (id: UUID) => http.post<{ ok: boolean }>(`/cameras/${seg(id)}/reset-reference`);

export function useCameras(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.cameras.list(storeId ?? ''),
    queryFn: ({ signal }) => listCameras(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, storeId),
  });
}

export function useCamera(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.cameras.detail(id ?? ''),
    queryFn: ({ signal }) => getCamera(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

/**
 * Snapshot as a Blob (combine with `useObjectUrl` from `lib/hooks`). Not retried: a 503 means
 * the edge box is offline and the UI should say so immediately.
 */
export function useCameraSnapshot(
  id: UUID | null | undefined,
  query: SnapshotQuery = {},
  opts?: QueryOpts,
) {
  const masked = query.masked ?? true;
  const width = query.width ?? 1280;
  return useQuery({
    queryKey: qk.cameras.snapshot(id ?? '', masked, width),
    queryFn: ({ signal }) => getCameraSnapshot(id as UUID, { masked, width }, signal),
    staleTime: 60_000,
    gcTime: 5 * 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

function storeCamera(qc: QueryClient, camera: Camera) {
  qc.setQueryData(qk.cameras.detail(camera.id), camera);
  qc.setQueryData<Camera[]>(qk.cameras.list(camera.store_id), (list) =>
    list ? list.map((c) => (c.id === camera.id ? camera : c)) : list,
  );
}

export function useCreateCamera() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createCamera,
    onSuccess: (camera) => {
      void qc.invalidateQueries({ queryKey: qk.cameras.list(camera.store_id) });
      void qc.invalidateQueries({ queryKey: qk.stores.all });
    },
  });
}

export function useUpdateCamera() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: CameraUpdate }) => updateCamera(id, body),
    onSuccess: (camera) => storeCamera(qc, camera),
  });
}

export function useDeleteCamera() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: UUID; storeId: UUID }) => deleteCamera(id),
    onSuccess: (_v, { id, storeId }) => {
      qc.removeQueries({ queryKey: qk.cameras.detail(id) });
      void qc.invalidateQueries({ queryKey: qk.cameras.list(storeId) });
      void qc.invalidateQueries({ queryKey: qk.zones.all });
      void qc.invalidateQueries({ queryKey: qk.stores.all });
    },
  });
}

export function useDiscoverCameras() {
  return useMutation({
    mutationFn: ({ storeId, body }: { storeId: UUID; body: DiscoverRequest }) => discoverCameras(storeId, body),
  });
}

export function useProbeCamera() {
  return useMutation({
    mutationFn: ({ storeId, url }: { storeId: UUID; url: string }) => probeCamera(storeId, url),
  });
}

export function usePutPrivacyMasks() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, masks }: { id: UUID; masks: [number, number][][] }) => putPrivacyMasks(id, masks),
    onSuccess: (camera) => {
      storeCamera(qc, camera);
      // Masked snapshots change with the masks.
      void qc.invalidateQueries({ queryKey: ['cameras', 'snapshot', camera.id] });
    },
  });
}

export function usePreviewCalibration() {
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: CalibrationInput }) => previewCalibration(id, body),
  });
}

export function useSaveCalibration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: CalibrationInput }) => saveCalibration(id, body),
    onSuccess: (camera) => {
      storeCamera(qc, camera);
      void qc.invalidateQueries({ queryKey: qk.zones.all });
    },
  });
}

export function useDeleteCalibration() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: UUID) => deleteCalibration(id),
    onSuccess: (camera, id) => {
      if (camera) storeCamera(qc, camera);
      else void qc.invalidateQueries({ queryKey: qk.cameras.detail(id) });
      void qc.invalidateQueries({ queryKey: qk.zones.all });
    },
  });
}

export function useResetCameraReference() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: UUID) => resetCameraReference(id),
    onSuccess: (_r, id) => {
      void qc.invalidateQueries({ queryKey: qk.cameras.detail(id) });
      void qc.invalidateQueries({ queryKey: qk.health.all });
    },
  });
}
