import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { http } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk, type RangeKey } from './queryKeys';
import type {
  ChatRequest,
  ChatResponse,
  ComparisonQuery,
  ComparisonRow,
  CustomerReport,
  LocalDate,
  Summary,
  SummaryGenerateRequest,
  TimelineTrack,
  UUID,
  WorkforceGroupBy,
  WorkforceReport,
} from './types';

/** Always aggregate; never per-person. */
export const getWorkforceReport = (
  q: { store_id: UUID; group_by: WorkforceGroupBy } & RangeKey,
  signal?: AbortSignal,
) =>
  http.get<WorkforceReport>(
    '/reports/workforce',
    { store_id: q.store_id, from: q.from, to: q.to, group_by: q.group_by },
    { signal },
  );

/** Needs `reports.workforce_individual` + org `hr_individual_reports` (403 `individual_reports_disabled`). */
export const getWorkforceTimelines = (
  q: { store_id: UUID; date: LocalDate; shift_id?: UUID | null },
  signal?: AbortSignal,
) =>
  http.get<{ tracks: TimelineTrack[] }>(
    '/reports/workforce/timelines',
    { store_id: q.store_id, date: q.date, shift_id: q.shift_id ?? undefined },
    { signal },
  );

export const getCustomerReport = (q: { store_id: UUID } & RangeKey, signal?: AbortSignal) =>
  http.get<CustomerReport>('/reports/customer', { store_id: q.store_id, from: q.from, to: q.to }, { signal });

export const getComparison = (q: ComparisonQuery, signal?: AbortSignal) =>
  http.get<{ stores: ComparisonRow[] }>(
    '/reports/comparison',
    { store_ids: q.store_ids, region_id: q.region_id, from: q.from, to: q.to, sort: q.sort },
    { signal },
  );

export const listSummaries = (
  q: { store_id: UUID; period?: 'daily' | 'weekly' | null; limit?: number | null },
  signal?: AbortSignal,
) =>
  http.get<Summary[]>(
    '/reports/summaries',
    { store_id: q.store_id, period: q.period ?? undefined, limit: q.limit ?? undefined },
    { signal },
  );

/** Gemini, or template fallback. */
export const generateSummary = (body: SummaryGenerateRequest) => http.post<Summary>('/reports/summaries/generate', body);

export const sendChat = (body: ChatRequest) => http.post<ChatResponse>('/chat', body);

const reportDefaults = { placeholderData: keepPreviousData, staleTime: 60_000 } as const;

export function useWorkforceReport(
  q: { store_id: UUID | null | undefined; group_by: WorkforceGroupBy } & RangeKey,
  opts?: QueryOpts,
) {
  return useQuery({
    queryKey: qk.reports.workforce(q.store_id ?? '', { from: q.from, to: q.to }, q.group_by),
    queryFn: ({ signal }) => getWorkforceReport({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useWorkforceTimelines(
  q: { store_id: UUID | null | undefined; date: LocalDate | null | undefined; shift_id?: UUID | null },
  opts?: QueryOpts,
) {
  return useQuery({
    queryKey: qk.reports.timelines(q.store_id ?? '', q.date ?? '', q.shift_id ?? null),
    queryFn: ({ signal }) =>
      getWorkforceTimelines({ store_id: q.store_id as UUID, date: q.date as LocalDate, shift_id: q.shift_id }, signal),
    ...reportDefaults,
    retry: false,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id, q.date),
  });
}

export function useCustomerReport(q: { store_id: UUID | null | undefined } & RangeKey, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.reports.customer(q.store_id ?? '', { from: q.from, to: q.to }),
    queryFn: ({ signal }) => getCustomerReport({ ...q, store_id: q.store_id as UUID }, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useComparison(q: ComparisonQuery, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.reports.comparison(q),
    queryFn: ({ signal }) => getComparison(q, signal),
    ...reportDefaults,
    ...pickQueryOpts(opts),
  });
}

export function useSummaries(
  q: { store_id: UUID | null | undefined; period?: 'daily' | 'weekly' | null; limit?: number | null },
  opts?: QueryOpts,
) {
  return useQuery({
    queryKey: qk.reports.summaries(q.store_id ?? '', q.period ?? null, q.limit ?? null),
    queryFn: ({ signal }) => listSummaries({ ...q, store_id: q.store_id as UUID }, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, q.store_id),
  });
}

export function useGenerateSummary() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: generateSummary,
    onSuccess: (summary) => qc.invalidateQueries({ queryKey: ['reports', 'summaries', summary.store_id] }),
  });
}

export function useChat() {
  return useMutation({ mutationFn: sendChat });
}
