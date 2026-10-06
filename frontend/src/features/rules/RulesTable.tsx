/** Rules of the selected store (store-specific + organization-wide): search, filters, sort, toggle, delete. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { Rule, RuleCatalog, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { RelativeTime } from '@/components/DateTime';
import { MultiSelect } from '@/components/MultiSelect';
import { Badge, SeverityBadge } from '@/components/status';
import { Button, IconButton, buttonClass } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/Feedback';
import { Field, SearchInput, Select, Switch } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { SEVERITIES, type Severity } from '@/contracts';
import { formatNumber, formatRatio } from '@/lib/format';
import {
  EMPTY_FILTERS,
  filterRules,
  hasActiveFilters,
  sortRules,
  type EnabledFilter,
  type RuleFilters,
  type RuleSortKey,
  type SortDir,
} from './rulesListLogic';

const ENABLED_FILTERS: readonly EnabledFilter[] = ['all', 'enabled', 'disabled'];

export interface RulesTableProps {
  rules: Rule[];
  catalog: RuleCatalog | undefined;
  storeId: UUID;
  canManage: (rule: Rule) => boolean;
  /** Optimistic `enabled` values while a toggle is being saved. */
  pending: Record<string, boolean>;
  onToggle: (rule: Rule, enabled: boolean) => void;
  onDelete: (rule: Rule) => void;
}

export function RulesTable({ rules, catalog, storeId, canManage, pending, onToggle, onDelete }: RulesTableProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const [filters, setFilters] = useState<RuleFilters>(EMPTY_FILTERS);
  const [sort, setSort] = useState<{ key: RuleSortKey; dir: SortDir }>({ key: 'name', dir: 'asc' });

  const templateName = useMemo(() => {
    const names = new Map((catalog?.templates ?? []).map((tpl) => [tpl.key, lang === 'id' ? tpl.name_id : tpl.name_en]));
    return (key: string) => names.get(key);
  }, [catalog, lang]);

  const visible = useMemo(
    () => sortRules(filterRules(rules, filters, templateName), sort.key, sort.dir, lang),
    [rules, filters, templateName, sort, lang],
  );
  const filtered = hasActiveFilters(filters);

  const enabledLabel = (f: EnabledFilter) => {
    switch (f) {
      case 'enabled':
        return t('rules.list.enabledOnly');
      case 'disabled':
        return t('rules.list.disabledOnly');
      default:
        return t('rules.list.allStatuses');
    }
  };

  const sortHeader = (key: RuleSortKey, label: string, numeric = false) => {
    const active = sort.key === key;
    return (
      <th scope="col" className={numeric ? 'num' : undefined} aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
        <button
          type="button"
          className="th-sort"
          onClick={() =>
            setSort((prev) => (prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: key === 'name' ? 'asc' : 'desc' }))
          }
        >
          {label}
          <Icon name={active ? (sort.dir === 'asc' ? 'arrowUp' : 'arrowDown') : 'sort'} size={12} />
        </button>
      </th>
    );
  };

  return (
    <div className="stack">
      <div className="toolbar">
        <SearchInput
          label={t('rules.list.search')}
          value={filters.q}
          onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
          className="rules-toolbar__search"
        />
        <MultiSelect<Severity>
          label={t('rules.list.severity')}
          options={SEVERITIES.map((s) => ({ value: s, label: t(`enums.severity.${s}`) }))}
          value={filters.severities}
          onChange={(severities) => setFilters((f) => ({ ...f, severities }))}
          placeholder={t('rules.list.allSeverities')}
          size="sm"
          width={220}
        />
        <Field label={t('rules.list.status')}>
          <Select
            selectSize="sm"
            value={filters.enabled}
            onChange={(e) => setFilters((f) => ({ ...f, enabled: ENABLED_FILTERS.find((v) => v === e.target.value) ?? 'all' }))}
          >
            {ENABLED_FILTERS.map((f) => (
              <option key={f} value={f}>
                {enabledLabel(f)}
              </option>
            ))}
          </Select>
        </Field>
        {filtered ? (
          <Button variant="ghost" size="sm" icon="x" onClick={() => setFilters(EMPTY_FILTERS)}>
            {t('common.clearFilters')}
          </Button>
        ) : null}
      </div>

      <p className="text-sm muted" role="status">
        {filtered ? t('rules.list.filteredCount', { count: visible.length, total: rules.length }) : t('rules.list.count', { count: rules.length })}
      </p>

      {visible.length === 0 ? (
        <EmptyState
          compact
          icon="filter"
          title={t('rules.list.noMatch')}
          action={
            <Button size="sm" onClick={() => setFilters(EMPTY_FILTERS)}>
              {t('common.clearFilters')}
            </Button>
          }
        />
      ) : (
        <div className="table-wrap">
          <table className="table rules-table">
            <caption className="sr-only">{t('rules.list.caption')}</caption>
            <thead>
              <tr>
                <th scope="col">{t('rules.list.columns.enabled')}</th>
                {sortHeader('name', t('rules.list.columns.rule'))}
                {sortHeader('severity', t('rules.list.columns.severity'))}
                {sortHeader('events', t('rules.list.columns.events'), true)}
                {sortHeader('precision', t('rules.list.columns.precision'), true)}
                {sortHeader('updated', t('rules.list.columns.updated'))}
                <th scope="col">
                  <span className="sr-only">{t('common.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {visible.map((rule) => {
                const manage = canManage(rule);
                const pendingValue = pending[rule.id];
                const enabled = pendingValue ?? rule.enabled;
                const tplName = rule.template ? (templateName(rule.template) ?? rule.template) : null;
                return (
                  <tr key={rule.id} className={enabled ? undefined : 'rules-table__row--off'}>
                    <td>
                      <Switch
                        label={t('rules.list.toggleLabel', { name: rule.name })}
                        hideLabel
                        checked={enabled}
                        disabled={!manage || pendingValue !== undefined}
                        aria-busy={pendingValue !== undefined || undefined}
                        onChange={(checked) => onToggle(rule, checked)}
                      />
                    </td>
                    <td className="rules-table__rule">
                      <Link to={`/rules/${rule.id}`} className="rules-table__name">
                        {rule.name}
                      </Link>
                      <div className="text-sm muted">{rule.description_text}</div>
                      <div className="row-wrap gap-1 mt-1">
                        {rule.store_id === null ? (
                          <Badge tone="accent" icon="building" size="sm">
                            {t('common.orgWide')}
                          </Badge>
                        ) : (
                          <Badge tone="outline" icon="store" size="sm">
                            {t('rules.list.storeRule')}
                          </Badge>
                        )}
                        {tplName ? (
                          <Badge tone="outline" icon="tag" size="sm" title={rule.template ?? undefined}>
                            {t('rules.list.templateBadge', { name: tplName })}
                          </Badge>
                        ) : null}
                        {!enabled ? (
                          <Badge size="sm" icon="minus">
                            {t('common.disabled')}
                          </Badge>
                        ) : null}
                      </div>
                    </td>
                    <td>
                      <SeverityBadge severity={rule.severity} size="sm" />
                    </td>
                    <td className="num nums">{formatNumber(rule.stats.events_7d, lang)}</td>
                    <td className="num nums">{formatRatio(rule.stats.precision_30d, lang)}</td>
                    <td className="nowrap">
                      <RelativeTime value={rule.updated_at} storeId={storeId} />
                    </td>
                    <td>
                      <div className="row gap-1 rules-table__actions">
                        <Link to={`/rules/${rule.id}`} className={buttonClass('ghost', 'sm')} aria-label={manage ? t('rules.list.editLabel', { name: rule.name }) : t('rules.list.viewLabel', { name: rule.name })}>
                          <Icon name={manage ? 'edit' : 'eye'} size={15} />
                          <span className="hide-sm">{manage ? t('common.edit') : t('common.view')}</span>
                        </Link>
                        {manage ? (
                          <IconButton icon="trash" size="sm" label={t('rules.list.deleteLabel', { name: rule.name })} onClick={() => onDelete(rule)} />
                        ) : null}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs muted">{t('rules.list.precisionNote')}</p>
    </div>
  );
}
