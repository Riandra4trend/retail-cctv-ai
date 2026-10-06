import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  AssignmentInput,
  AuditLog,
  AuditLogFilters,
  CameraHealthRow,
  ChannelTestResult,
  DatasetExportRequest,
  DatasetExportResponse,
  DatasetFilters,
  DatasetItem,
  DatasetItemUpdate,
  HealthOverview,
  NotificationChannel,
  NotificationChannelCreate,
  NotificationChannelUpdate,
  Page,
  RetentionSettings,
  UserCreate,
  UserUpdate,
  UserWithAssignments,
  UUID,
} from './types';

// --- Users --------------------------------------------------------------------------------
export const listUsers = (q: string, signal?: AbortSignal) =>
  http.get<UserWithAssignments[]>('/users', { q: q.trim() || undefined }, { signal });
/** 409 `duplicate` when the e-mail exists. */
export const createUser = (body: UserCreate) => http.post<UserWithAssignments>('/users', body);
export const updateUser = (id: UUID, body: UserUpdate) => http.patch<UserWithAssignments>(`/users/${seg(id)}`, body);
/** 409 when removing the last org owner. */
export const putUserAssignments = (id: UUID, assignments: AssignmentInput[]) =>
  http.put<UserWithAssignments>(`/users/${seg(id)}/assignments`, { assignments });

export function useUsers(q: string, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.users.list(q.trim()),
    queryFn: ({ signal }) => listUsers(q, signal),
    placeholderData: keepPreviousData,
    ...pickQueryOpts(opts),
  });
}

export function useCreateUser() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: createUser, onSuccess: () => qc.invalidateQueries({ queryKey: qk.users.all }) });
}

export function useUpdateUser() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: UserUpdate }) => updateUser(id, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.users.all }),
  });
}

export function usePutUserAssignments() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, assignments }: { id: UUID; assignments: AssignmentInput[] }) => putUserAssignments(id, assignments),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.users.all });
      void qc.invalidateQueries({ queryKey: qk.me });
    },
  });
}

// --- Audit log ----------------------------------------------------------------------------
export const listAuditLogs = (filters: AuditLogFilters, cursor: string | null, limit = 50, signal?: AbortSignal) =>
  http.get<Page<AuditLog>>(
    '/audit-logs',
    {
      user_id: filters.user_id,
      action: filters.action,
      resource_type: filters.resource_type,
      store_id: filters.store_id,
      from: filters.from,
      to: filters.to,
      limit,
      cursor,
    },
    { signal },
  );

export function useAuditLogs(filters: AuditLogFilters, opts?: QueryOpts & { limit?: number }) {
  const limit = opts?.limit ?? 50;
  return useInfiniteQuery({
    queryKey: qk.audit.list(filters, limit),
    queryFn: ({ pageParam, signal }) => listAuditLogs(filters, pageParam, limit, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...pickQueryOpts(opts),
  });
}

// --- Retention ----------------------------------------------------------------------------
export const getRetention = (signal?: AbortSignal) => http.get<RetentionSettings>('/retention', undefined, { signal });
export const putRetention = (body: RetentionSettings) => http.put<RetentionSettings>('/retention', body);

export function useRetention(opts?: QueryOpts) {
  return useQuery({ queryKey: qk.retention, queryFn: ({ signal }) => getRetention(signal), ...pickQueryOpts(opts) });
}

export function usePutRetention() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: putRetention, onSuccess: (r) => qc.setQueryData(qk.retention, r) });
}

// --- Notification channels ----------------------------------------------------------------
export const listChannels = (storeId: UUID | null, signal?: AbortSignal) =>
  http.get<NotificationChannel[]>('/notification-channels', { store_id: storeId ?? undefined }, { signal });
export const createChannel = (body: NotificationChannelCreate) => http.post<NotificationChannel>('/notification-channels', body);
export const updateChannel = (id: UUID, body: NotificationChannelUpdate) =>
  http.patch<NotificationChannel>(`/notification-channels/${seg(id)}`, body);
export const deleteChannel = (id: UUID) => http.delete(`/notification-channels/${seg(id)}`);
export const testChannel = (id: UUID) => http.post<ChannelTestResult>(`/notification-channels/${seg(id)}/test`);

export function useChannels(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.channels.list(storeId ?? null),
    queryFn: ({ signal }) => listChannels(storeId ?? null, signal),
    ...pickQueryOpts(opts),
  });
}

export function useCreateChannel() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: createChannel, onSuccess: () => qc.invalidateQueries({ queryKey: qk.channels.all }) });
}

export function useUpdateChannel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: NotificationChannelUpdate }) => updateChannel(id, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.channels.all }),
  });
}

export function useDeleteChannel() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: deleteChannel, onSuccess: () => qc.invalidateQueries({ queryKey: qk.channels.all }) });
}

export function useTestChannel() {
  return useMutation({ mutationFn: testChannel });
}

// --- Health -------------------------------------------------------------------------------
export const getHealthOverview = (storeIds: UUID[], signal?: AbortSignal) =>
  http.get<HealthOverview>('/health/overview', { store_ids: storeIds }, { signal });
export const getHealthCameras = (storeIds: UUID[], signal?: AbortSignal) =>
  http.get<CameraHealthRow[]>('/health/cameras', { store_ids: storeIds }, { signal });

export function useHealthOverview(storeIds: UUID[], opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.health.overview(storeIds),
    queryFn: ({ signal }) => getHealthOverview(storeIds, signal),
    refetchInterval: 30_000,
    ...pickQueryOpts(opts),
  });
}

export function useHealthCameras(storeIds: UUID[], opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.health.cameras(storeIds),
    queryFn: ({ signal }) => getHealthCameras(storeIds, signal),
    refetchInterval: 30_000,
    ...pickQueryOpts(opts),
  });
}

// --- Dataset ------------------------------------------------------------------------------
export const listDatasetItems = (filters: DatasetFilters, cursor: string | null, limit = 50, signal?: AbortSignal) =>
  http.get<Page<DatasetItem>>(
    '/dataset/items',
    { status: filters.status, source: filters.source, store_id: filters.store_id, limit, cursor },
    { signal },
  );
export const updateDatasetItem = (id: UUID, body: DatasetItemUpdate) => http.patch<DatasetItem>(`/dataset/items/${seg(id)}`, body);
/** Audited `dataset.export`. */
export const exportDataset = (body: DatasetExportRequest) => http.post<DatasetExportResponse>('/dataset/export', body);

export function useDatasetItems(filters: DatasetFilters, opts?: QueryOpts & { limit?: number }) {
  const limit = opts?.limit ?? 50;
  return useInfiniteQuery({
    queryKey: qk.dataset.list(filters, limit),
    queryFn: ({ pageParam, signal }) => listDatasetItems(filters, pageParam, limit, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...pickQueryOpts(opts),
  });
}

export function useUpdateDatasetItem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: DatasetItemUpdate }) => updateDatasetItem(id, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.dataset.all }),
  });
}

export function useExportDataset() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: exportDataset, onSuccess: () => qc.invalidateQueries({ queryKey: qk.dataset.all }) });
}
