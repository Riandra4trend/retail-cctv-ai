/**
 * React Query keys. Every key starts with a stable domain prefix so related data can be
 * invalidated together (e.g. `qk.events.all` after a transition).
 */
import type {
  AuditLogFilters,
  Bucket,
  ComparisonQuery,
  DatasetFilters,
  EventFilters,
  HeatmapRole,
  UUID,
  WorkforceGroupBy,
  ZonesQuery,
} from './types';

export interface RangeKey {
  from?: string;
  to?: string;
}

export const qk = {
  authConfig: ['auth-config'] as const,
  me: ['me'] as const,

  org: ['org'] as const,
  regions: ['regions'] as const,
  stores: {
    all: ['stores'] as const,
    list: () => ['stores', 'list'] as const,
    detail: (id: UUID) => ['stores', 'detail', id] as const,
    floors: (storeId: UUID) => ['stores', 'floors', storeId] as const,
    edgeDevices: (storeId: UUID) => ['stores', 'edge-devices', storeId] as const,
  },

  cameras: {
    all: ['cameras'] as const,
    list: (storeId: UUID) => ['cameras', 'list', storeId] as const,
    detail: (id: UUID) => ['cameras', 'detail', id] as const,
    snapshot: (id: UUID, masked: boolean, width: number) => ['cameras', 'snapshot', id, masked, width] as const,
  },

  zones: {
    all: ['zones'] as const,
    list: (q: ZonesQuery) => ['zones', 'list', q] as const,
    detail: (id: UUID) => ['zones', 'detail', id] as const,
    versions: (id: UUID) => ['zones', 'versions', id] as const,
    templates: ['zones', 'templates'] as const,
  },

  shifts: {
    all: ['shifts'] as const,
    list: (storeId: UUID) => ['shifts', 'list', storeId] as const,
  },

  rules: {
    all: ['rules'] as const,
    catalog: ['rules', 'catalog'] as const,
    list: (storeId: UUID | null) => ['rules', 'list', storeId] as const,
    detail: (id: UUID) => ['rules', 'detail', id] as const,
  },

  events: {
    all: ['events'] as const,
    lists: ['events', 'list'] as const,
    list: (filters: EventFilters, limit: number) => ['events', 'list', filters, limit] as const,
    stats: (storeIds: UUID[], range: RangeKey) => ['events', 'stats', storeIds, range] as const,
    detail: (id: UUID) => ['events', 'detail', id] as const,
    media: (id: UUID, kind: 'clip' | 'snapshot') => ['events', 'media', id, kind] as const,
  },

  notifications: {
    all: ['notifications'] as const,
    list: (unreadOnly: boolean) => ['notifications', 'list', unreadOnly] as const,
    unreadCount: ['notifications', 'unread-count'] as const,
  },

  dashboard: (storeId: UUID) => ['dashboard', storeId] as const,

  analytics: {
    all: ['analytics'] as const,
    traffic: (storeIds: UUID[], range: RangeKey, bucket: Bucket) =>
      ['analytics', 'traffic', storeIds, range, bucket] as const,
    occupancy: (storeId: UUID, zoneId: UUID | null, range: RangeKey, bucket: Bucket) =>
      ['analytics', 'occupancy', storeId, zoneId, range, bucket] as const,
    dwell: (storeId: UUID, zoneIds: UUID[], range: RangeKey, role: string | null) =>
      ['analytics', 'dwell', storeId, zoneIds, range, role] as const,
    heatmap: (target: { floor_id?: UUID; camera_id?: UUID }, range: RangeKey, role: HeatmapRole) =>
      ['analytics', 'heatmap', target, range, role] as const,
    queues: (storeId: UUID, zoneId: UUID | null, range: RangeKey, bucket: Bucket) =>
      ['analytics', 'queues', storeId, zoneId, range, bucket] as const,
    peakDays: (storeId: UUID, range: RangeKey) => ['analytics', 'peak-days', storeId, range] as const,
    tables: (storeId: UUID, range: RangeKey) => ['analytics', 'tables', storeId, range] as const,
    kpis: (storeId: UUID, range: RangeKey) => ['analytics', 'kpis', storeId, range] as const,
    manualCounts: (storeId: UUID) => ['analytics', 'manual-counts', storeId] as const,
  },

  reports: {
    all: ['reports'] as const,
    workforce: (storeId: UUID, range: RangeKey, groupBy: WorkforceGroupBy) =>
      ['reports', 'workforce', storeId, range, groupBy] as const,
    timelines: (storeId: UUID, date: string, shiftId: UUID | null) =>
      ['reports', 'timelines', storeId, date, shiftId] as const,
    customer: (storeId: UUID, range: RangeKey) => ['reports', 'customer', storeId, range] as const,
    comparison: (q: ComparisonQuery) => ['reports', 'comparison', q] as const,
    summaries: (storeId: UUID, period: string | null, limit: number | null) =>
      ['reports', 'summaries', storeId, period, limit] as const,
  },

  users: {
    all: ['users'] as const,
    list: (q: string) => ['users', 'list', q] as const,
  },
  audit: {
    all: ['audit-logs'] as const,
    list: (filters: AuditLogFilters, limit: number) => ['audit-logs', 'list', filters, limit] as const,
  },
  retention: ['retention'] as const,
  channels: {
    all: ['notification-channels'] as const,
    list: (storeId: UUID | null) => ['notification-channels', 'list', storeId] as const,
  },
  health: {
    all: ['health'] as const,
    overview: (storeIds: UUID[]) => ['health', 'overview', storeIds] as const,
    cameras: (storeIds: UUID[]) => ['health', 'cameras', storeIds] as const,
  },
  dataset: {
    all: ['dataset'] as const,
    list: (filters: DatasetFilters, limit: number) => ['dataset', 'list', filters, limit] as const,
  },
};
