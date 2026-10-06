import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk, type RangeKey } from './queryKeys';
import type {
  Bucket,
  DwellResponse,
  HeatmapResponse,
  HeatmapRole,
  ManualCount,
  ManualCountCreate,
  OccupancyResponse,
  PeakDaysResponse,
  PilotKpis,
  QueuesResponse,
  TablesResponse,
  TrafficResponse,
  UUID,
} from './types';

export const getTraffic = (q: { store_ids: UUID[]; bucket: Bucket } & RangeKey, signal?: AbortSignal) =>
  http.get<TrafficResponse>('/analytics/traffic', { store_ids: q.store_ids, from: q.from, to: q.to, bucket: q.bucket }, { signal });

export const getOccupancy = (
  q: { store_id: UUID; zone_id?: UUID | null; bucket: Bucket } & RangeKey,
  signal?: AbortSignal,
) =>
  http.get<OccupancyResponse>(
    '/analytics/occupancy',
    { store_id: q.store_id, zone_id: q.zone_id ?? undefined, from: q.from, to: q.to, bucket: q.bucket },
    { signal },
  );

export const getDwell = (
  q: { store_id: UUID; zone_ids?: UUID[]; role?: string | null } & RangeKey,
  signal?: AbortSignal,
) =>
  http.get<DwellResponse>(
    '/analytics/dwell',
    { store_id: q.store_id, zone_ids: q.zone_ids, from: q.from, to: q.to, role: q.role ?? undefined },
    { signal },
  );

export const getHeatmap = (
  q: { floor_id?: UUID; camera_id?: UUID; role?: HeatmapRole } & RangeKey,
  signal?: AbortSignal,
) =>
  http.get<HeatmapResponse>(
    '/analytics/heatmap',
    { floor_id: q.floor_id, camera_id: q.camera_id, from: q.from, to: q.to, role: q.role },
    { signal },
  );

export const getQueues = (q: { store_id: UUID; zone_id?: UUID | null; bucket: Bucket } & RangeKey, signal?: AbortSignal) =>
  http.get<QueuesResponse>(
    '/analytics/queues',
    { store_id: q.store_id, zone_id: q.zone_id ?? undefined, from: q.from, to: q.to, bucket: q.bucket },
    { signal },
  );

export const getPeakDays = (q: { store_id: UUID } & RangeKey, signal?: AbortSignal) =>
  http.get<PeakDaysResponse>('/analytics/peak-days', { store_id: q.store_id, from: q.from, to: q.to }, { signal });

export const getTables = (q: { store_id: UUID } & RangeKey, signal?: AbortSignal) =>
  http.get<TablesResponse>('/analytics/tables', { store_id: q.store_id, from: q.from, to: q.to }, { signal });

export const getKpis = (q: { store_id: UUID } & RangeKey, signal?: AbortSignal) =>
  http.get<PilotKpis>('/analytics/kpis', { store_id: q.store_id, from: q.from, to: q.to }, { signal });

export const listManualCounts = (storeId: UUID, signal?: AbortSignal) =>
  http.get<ManualCount[]>(`/stores/${seg(storeId)}/manual-counts`, undefined, { signal });
/** Upsert per date. */
export const upsertManualCount = (storeId: UUID, body: ManualCountCreate) =>
  http.post<ManualCount>(`/stores/${seg(storeId)}/manual-counts`, body);

const reportDefaults = { placeholderData: keepPreviousData, staleTime: 60_000 } as const;

export function useTraffic(q: { store_ids: UUID[]; bucket: Bucket } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.traffic(q.store_ids, { from: q.from, to: q.to }, q.bucket),
    queryFn: ({ signal }) => getTraffic(q, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: (opts?.enabled ?? true) && q.store_ids.length > 0,
  });
}

export function useOccupancy(q: { store_id: UUID | null | undefined; zone_id?: UUID | null; bucket: Bucket } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.occupancy(q.store_id ?? '', q.zone_id ?? null, { from: q.from, to: q.to }, q.bucket),
    queryFn: ({ signal }) => getOccupancy({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useDwell(q: { store_id: UUID | null | undefined; zone_ids?: UUID[]; role?: string | null } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.dwell(q.store_id ?? '', q.zone_ids ?? [], { from: q.from, to: q.to }, q.role ?? null),
    queryFn: ({ signal }) => getDwell({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useHeatmap(q: { floor_id?: UUID; camera_id?: UUID; role: HeatmapRole } & RangeKey, opts?: QueryOpts) {
  const target = q.floor_id ? { floor_id: q.floor_id } : { camera_id: q.camera_id };
  return useQuery({
    queryKey: qk.analytics.heatmap(target, { from: q.from, to: q.to }, q.role),
    queryFn: ({ signal }) => getHeatmap(q, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: (opts?.enabled ?? true) && Boolean(q.floor_id || q.camera_id),
  });
}

export function useQueues(q: { store_id: UUID | null | undefined; zone_id?: UUID | null; bucket: Bucket } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.queues(q.store_id ?? '', q.zone_id ?? null, { from: q.from, to: q.to }, q.bucket),
    queryFn: ({ signal }) => getQueues({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function usePeakDays(q: { store_id: UUID | null | undefined } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.peakDays(q.store_id ?? '', { from: q.from, to: q.to }),
    queryFn: ({ signal }) => getPeakDays({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useTables(q: { store_id: UUID | null | undefined } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.tables(q.store_id ?? '', { from: q.from, to: q.to }),
    queryFn: ({ signal }) => getTables({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useKpis(q: { store_id: UUID | null | undefined } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.kpis(q.store_id ?? '', { from: q.from, to: q.to }),
    queryFn: ({ signal }) => getKpis({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useManualCounts(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.analytics.manualCounts(storeId ?? ''),
    queryFn: ({ signal }) => listManualCounts(storeId as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, storeId),
  });
}

export function useUpsertManualCount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ storeId, body }: { storeId: UUID; body: ManualCountCreate }) => upsertManualCount(storeId, body),
    onSuccess: (count) => {
      void qc.invalidateQueries({ queryKey: qk.analytics.manualCounts(count.store_id) });
      void qc.invalidateQueries({ queryKey: ['analytics', 'kpis', count.store_id] });
    },
  });
}
