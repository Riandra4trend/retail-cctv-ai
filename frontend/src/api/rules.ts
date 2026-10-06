import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { http, seg } from './client';
import { enabledWith, pickQueryOpts, type QueryOpts } from './common';
import { qk } from './queryKeys';
import type {
  Rule,
  RuleCatalog,
  RuleCreate,
  RuleFromTextRequest,
  RuleFromTextResponse,
  RuleSpec,
  RuleUpdate,
  RuleValidateResponse,
  UUID,
} from './types';

export const getRuleCatalog = (signal?: AbortSignal) => http.get<RuleCatalog>('/rules/catalog', undefined, { signal });
/** Store-specific + org-wide applicable rules. */
export const listRules = (storeId: UUID | null, signal?: AbortSignal) =>
  http.get<Rule[]>('/rules', { store_id: storeId ?? undefined }, { signal });
export const getRule = (id: UUID, signal?: AbortSignal) => http.get<Rule>(`/rules/${seg(id)}`, undefined, { signal });
export const createRule = (body: RuleCreate) => http.post<Rule>('/rules', body);
/** The whole object is re-validated; version + 1. */
export const updateRule = (id: UUID, body: RuleUpdate) => http.patch<Rule>(`/rules/${seg(id)}`, body);
export const deleteRule = (id: UUID) => http.delete(`/rules/${seg(id)}`);
export const validateRule = (rule: RuleSpec, signal?: AbortSignal) =>
  http.post<RuleValidateResponse>('/rules/validate', { rule }, { signal });
/** Never saved; the user confirms by POSTing `/rules`. */
export const ruleFromText = (body: RuleFromTextRequest) => http.post<RuleFromTextResponse>('/rules/from-text', body);

export function useRuleCatalog(opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.rules.catalog,
    queryFn: ({ signal }) => getRuleCatalog(signal),
    staleTime: 10 * 60_000,
    ...pickQueryOpts(opts),
  });
}

export function useRules(storeId: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.rules.list(storeId ?? null),
    queryFn: ({ signal }) => listRules(storeId ?? null, signal),
    ...pickQueryOpts(opts),
  });
}

export function useRule(id: UUID | null | undefined, opts?: QueryOpts) {
  return useQuery({
    queryKey: qk.rules.detail(id ?? ''),
    queryFn: ({ signal }) => getRule(id as UUID, signal),
    ...pickQueryOpts(opts),
    enabled: enabledWith(opts, id),
  });
}

export function useCreateRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createRule,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['rules', 'list'] }),
  });
}

export function useUpdateRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: UUID; body: RuleUpdate }) => updateRule(id, body),
    onSuccess: (rule) => {
      qc.setQueryData(qk.rules.detail(rule.id), rule);
      void qc.invalidateQueries({ queryKey: ['rules', 'list'] });
    },
  });
}

export function useDeleteRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: deleteRule,
    onSuccess: (_v, id) => {
      qc.removeQueries({ queryKey: qk.rules.detail(id) });
      void qc.invalidateQueries({ queryKey: ['rules', 'list'] });
    },
  });
}

export function useRuleFromText() {
  return useMutation({ mutationFn: ruleFromText });
}
