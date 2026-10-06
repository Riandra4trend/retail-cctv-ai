/** Pure helpers for the rules list and the template gallery. */
import type { Rule, RuleCatalog } from '@/api/types';
import type { CanFn } from '@/auth/permissions';
import { SEVERITY_RANK, type RuleTemplateDict, type Severity } from '@/contracts';
import { findMetric, isMetricAvailable } from '@/lib/ruleBuilder';

export type EnabledFilter = 'all' | 'enabled' | 'disabled';

export interface RuleFilters {
  q: string;
  severities: Severity[];
  enabled: EnabledFilter;
}

export const EMPTY_FILTERS: RuleFilters = { q: '', severities: [], enabled: 'all' };

export function hasActiveFilters(f: RuleFilters): boolean {
  return f.q.trim() !== '' || f.severities.length > 0 || f.enabled !== 'all';
}

/** Search in name, generated description, notes and template (key or localized name). */
export function filterRules(rules: readonly Rule[], f: RuleFilters, templateName?: (key: string) => string | undefined): Rule[] {
  const q = f.q.trim().toLowerCase();
  return rules.filter((r) => {
    if (f.severities.length > 0 && !f.severities.includes(r.severity)) return false;
    if (f.enabled === 'enabled' && !r.enabled) return false;
    if (f.enabled === 'disabled' && r.enabled) return false;
    if (!q) return true;
    const haystack = [r.name, r.description_text, r.description ?? '', r.template ?? '', r.template ? (templateName?.(r.template) ?? '') : '']
      .join('\n')
      .toLowerCase();
    return haystack.includes(q);
  });
}

export type RuleSortKey = 'name' | 'severity' | 'events' | 'precision' | 'updated';
export type SortDir = 'asc' | 'desc';

/** Sorted copy; ties fall back to the name. Missing precision always sorts last. */
export function sortRules(rules: readonly Rule[], key: RuleSortKey, dir: SortDir, locale: string): Rule[] {
  const sign = dir === 'asc' ? 1 : -1;
  const byName = (a: Rule, b: Rule) => a.name.localeCompare(b.name, locale, { sensitivity: 'base' });
  return [...rules].sort((a, b) => {
    let diff = 0;
    switch (key) {
      case 'name':
        return sign * byName(a, b);
      case 'severity':
        diff = (SEVERITY_RANK[a.severity] ?? 0) - (SEVERITY_RANK[b.severity] ?? 0);
        break;
      case 'events':
        diff = a.stats.events_7d - b.stats.events_7d;
        break;
      case 'precision': {
        const pa = a.stats.precision_30d;
        const pb = b.stats.precision_30d;
        if (pa === null && pb === null) diff = 0;
        else if (pa === null) return 1;
        else if (pb === null) return -1;
        else diff = pa - pb;
        break;
      }
      case 'updated':
        diff = Date.parse(a.updated_at) - Date.parse(b.updated_at);
        break;
    }
    return diff !== 0 ? sign * diff : byName(a, b);
  });
}

/** Org-wide rules need `rules.manage` at organization level; store rules need it for the store. */
export function canManageRule(rule: Pick<Rule, 'store_id'>, can: CanFn, orgManage: boolean): boolean {
  return rule.store_id === null ? orgManage : can('rules.manage', rule.store_id);
}

/** A template is unavailable when its metric is behind a feature flag that is switched off. */
export function isTemplateAvailable(template: RuleTemplateDict, catalog: Pick<RuleCatalog, 'metrics' | 'feature_flags'>): boolean {
  const metric = findMetric(catalog.metrics, template.spec.metric);
  return metric ? isMetricAvailable(metric, catalog.feature_flags) : true;
}

/** Starter templates first (catalog order kept inside each group). */
export function splitTemplates(templates: readonly RuleTemplateDict[]): { starter: RuleTemplateDict[]; more: RuleTemplateDict[] } {
  return {
    starter: templates.filter((t) => t.starter),
    more: templates.filter((t) => !t.starter),
  };
}

/** How many rules were created from each template key. */
export function templateUsage(rules: readonly Pick<Rule, 'template'>[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const r of rules) if (r.template) out.set(r.template, (out.get(r.template) ?? 0) + 1);
  return out;
}

/** Replaces one rule in a cached list (after PATCH) or removes it (after DELETE). */
export function patchRuleList(list: readonly Rule[] | undefined, id: string, next: Rule | null): Rule[] | undefined {
  if (!list) return list;
  return next ? list.map((r) => (r.id === id ? next : r)) : list.filter((r) => r.id !== id);
}
