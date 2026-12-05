/** Sortable store comparison table with outlier highlighting (CV-FR-94). */
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { ComparisonRow } from '@/api/types';
import { useLanguage } from '@/app/language';
import { Icon } from '@/components/ui/Icon';
import { formatDuration, formatNumber, formatPercent, formatRatio, formatSignedPercent, NOT_SET } from '@/lib/format';
import {
  COMPARISON_METRIC_KEYS,
  nextSort,
  type ComparisonMetricKey,
  type ComparisonSort,
  type ComparisonSortKey,
  type OutlierFlag,
  type RowOutliers,
} from './comparisonUtils';

interface Column {
  key: ComparisonSortKey;
  label: string;
  numeric: boolean;
  render: (row: ComparisonRow) => ReactNode;
}

const METRIC_SET = new Set<string>(COMPARISON_METRIC_KEYS);
const isMetric = (key: ComparisonSortKey): key is ComparisonMetricKey => METRIC_SET.has(key);

/** A plain hyphen for sighted users, "no data" for screen readers. */
export function NoData() {
  const { t } = useTranslation();
  return (
    <>
      <span aria-hidden="true" className="faint">
        {NOT_SET}
      </span>
      <span className="sr-only">{t('comparison.noData')}</span>
    </>
  );
}

/** Signed change with an up/down icon (sign and icon carry the meaning, colour only supports it). */
export function ChangeValue({ value }: { value: number | null }) {
  const { lang } = useLanguage();
  if (value === null || !Number.isFinite(value)) return <NoData />;
  const dir = value > 0 ? 'up' : value < 0 ? 'down' : 'flat';
  return (
    <span className={`comparison-change comparison-change--${dir}`}>
      <Icon name={dir === 'up' ? 'arrowUp' : dir === 'down' ? 'arrowDown' : 'minus'} size={12} />
      {formatSignedPercent(value, lang)}
    </span>
  );
}

export interface ComparisonTableProps {
  /** Rows in display order (already sorted). */
  rows: readonly ComparisonRow[];
  outliers: ReadonlyMap<string, RowOutliers>;
  sort: ComparisonSort;
  onSortChange: (next: ComparisonSort) => void;
  /** Store codes by id, shown under the name to tell similar names apart. */
  storeCodes?: ReadonlyMap<string, string>;
}

export function ComparisonTable({ rows, outliers, sort, onSortChange, storeCodes }: ComparisonTableProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const [announcement, setAnnouncement] = useState('');

  const value = (v: number | null, format: (n: number) => string): ReactNode => (v === null || !Number.isFinite(v) ? <NoData /> : format(v));

  const columns: Column[] = [
    { key: 'rank', label: t('comparison.columns.rank'), numeric: true, render: (r) => formatNumber(r.rank, lang) },
    {
      key: 'store_name',
      label: t('comparison.columns.store'),
      numeric: false,
      render: (r) => r.store_name,
    },
    {
      key: 'region_name',
      label: t('comparison.columns.region'),
      numeric: false,
      render: (r) => r.region_name ?? <span className="faint">{t('comparison.noRegion')}</span>,
    },
    { key: 'entries', label: t('comparison.columns.entries'), numeric: true, render: (r) => formatNumber(r.entries, lang) },
    { key: 'entries_change_pct', label: t('comparison.columns.change'), numeric: true, render: (r) => <ChangeValue value={r.entries_change_pct} /> },
    {
      key: 'avg_occupancy_pct',
      label: t('comparison.columns.occupancy'),
      numeric: true,
      render: (r) => value(r.avg_occupancy_pct, (n) => formatPercent(n, lang)),
    },
    {
      key: 'median_dwell_seconds',
      label: t('comparison.columns.dwell'),
      numeric: true,
      render: (r) => value(r.median_dwell_seconds, (n) => formatDuration(n, lang)),
    },
    {
      key: 'avg_queue_wait_seconds',
      label: t('comparison.columns.queueWait'),
      numeric: true,
      render: (r) => value(r.avg_queue_wait_seconds, (n) => formatDuration(n, lang)),
    },
    {
      key: 'staff_coverage_pct',
      label: t('comparison.columns.coverage'),
      numeric: true,
      render: (r) => value(r.staff_coverage_pct, (n) => formatPercent(n, lang)),
    },
    {
      key: 'phone_minutes_per_shift',
      label: t('comparison.columns.phone'),
      numeric: true,
      render: (r) =>
        value(r.phone_minutes_per_shift, (n) => `${formatNumber(n, lang, { maximumFractionDigits: 1 })} ${t('common.minutesShort')}`),
    },
    { key: 'open_alerts', label: t('comparison.columns.openAlerts'), numeric: true, render: (r) => formatNumber(r.open_alerts, lang) },
    {
      key: 'alert_precision',
      label: t('comparison.columns.precision'),
      numeric: true,
      render: (r) => value(r.alert_precision, (n) => formatRatio(n, lang)),
    },
  ];

  const ariaSort = (key: ComparisonSortKey) => (sort.key === key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none');

  const handleSort = (column: Column) => {
    const next = nextSort(sort, column.key);
    onSortChange(next);
    setAnnouncement(
      t('comparison.sortedBy', {
        column: column.label,
        direction: next.dir === 'asc' ? t('comparison.ascending') : t('comparison.descending'),
      }),
    );
  };

  const outlierLabel = (flag: OutlierFlag) => (flag === 'high' ? t('comparison.outlier.high') : t('comparison.outlier.low'));

  return (
    <>
      <div className="table-wrap">
        <table className="table table--compact comparison-table">
          <caption className="sr-only">{t('comparison.table.caption')}</caption>
          <thead>
            <tr>
              {columns.map((col) => (
                <th key={col.key} scope="col" className={col.numeric ? 'num' : undefined} aria-sort={ariaSort(col.key)}>
                  <button type="button" className="th-sort" onClick={() => handleSort(col)}>
                    <span>{col.label}</span>
                    <Icon name={sort.key === col.key ? (sort.dir === 'asc' ? 'arrowUp' : 'arrowDown') : 'sort'} size={12} />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const flags = outliers.get(row.store_id);
              return (
                <tr key={row.store_id}>
                  {columns.map((col) => {
                    if (col.key === 'store_name') {
                      const code = storeCodes?.get(row.store_id);
                      return (
                        <th key={col.key} scope="row">
                          {row.store_name}
                          {code ? <span className="comparison-table__code">{code}</span> : null}
                        </th>
                      );
                    }
                    const flag = isMetric(col.key) ? flags?.[col.key] : undefined;
                    return (
                      <td
                        key={col.key}
                        className={[col.numeric && 'num', flag && 'comparison-outlier'].filter(Boolean).join(' ') || undefined}
                        title={flag ? outlierLabel(flag) : undefined}
                      >
                        {flag ? (
                          <span className="comparison-cell">
                            <Icon name={flag === 'high' ? 'chevronUp' : 'chevronDown'} size={14} className="comparison-outlier__icon" />
                            <span>{col.render(row)}</span>
                            <span className="sr-only">({outlierLabel(flag)})</span>
                          </span>
                        ) : (
                          col.render(row)
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="sr-only" aria-live="polite">
        {announcement}
      </p>
    </>
  );
}

/** Explains the outlier highlight (shown under the table). */
export function ComparisonLegend({ rowCount }: { rowCount: number }) {
  const { t } = useTranslation();
  return (
    <div className="comparison-legend">
      <span className="comparison-legend__item">
        <span className="comparison-legend__swatch">
          <Icon name="chevronUp" size={14} />
        </span>
        {t('comparison.legend.high')}
      </span>
      <span className="comparison-legend__item">
        <span className="comparison-legend__swatch">
          <Icon name="chevronDown" size={14} />
        </span>
        {t('comparison.legend.low')}
      </span>
      <span className="comparison-legend__note">
        {t('comparison.legend.explain')} {rowCount < 3 ? t('comparison.legend.needThree') : null} {t('comparison.legend.change')}
      </span>
    </div>
  );
}
