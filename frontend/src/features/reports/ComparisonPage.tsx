/**
 * Multi-store comparison and ranking for area managers (CV-FR-94): date range, region and store
 * filters, a sortable table with client-side outlier highlighting, and entries by store.
 */
import { useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useRegions } from '@/api/org';
import { useComparison } from '@/api/reports';
import type { UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateRangePicker } from '@/components/DateRangePicker';
import { TimezoneNote } from '@/components/misc';
import { MultiSelect } from '@/components/MultiSelect';
import { Button } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, SkeletonTable, Spinner } from '@/components/ui/Feedback';
import { Field, Select } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { errorMessage } from '@/lib/errors';
import { localDatesToRange, presetRange, rangeToLocalDates, type DateRange } from '@/lib/dateRange';
import { ComparisonEntriesChart } from './comparisonChart';
import { ComparisonLegend, ComparisonTable } from './comparisonTable';
import { computeComparisonOutliers, countOutliers, sortComparisonRows, type ComparisonSort } from './comparisonUtils';
import './comparison.css';

/** Range state that follows the timezone: presets are recomputed, custom dates keep their days. */
function useRangeInTimezone(initial: 'last_7d' | 'last_30d', timezone: string): [DateRange, (range: DateRange) => void] {
  const [range, setRange] = useState<DateRange>(() => presetRange(initial, timezone));
  const [rangeTz, setRangeTz] = useState(timezone);
  if (rangeTz !== timezone) {
    setRangeTz(timezone);
    if (range.preset === 'custom') {
      const { fromDate, toDate } = rangeToLocalDates(range, rangeTz);
      setRange(localDatesToRange(fromDate, toDate, timezone));
    } else {
      setRange(presetRange(range.preset, timezone));
    }
  }
  return [range, setRange];
}

export default function ComparisonPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { stores, timezone } = useStoreContext();
  const { storesWith } = useMe();
  const regionsQuery = useRegions();

  const [range, setRange] = useRangeInTimezone('last_7d', timezone);
  const [regionId, setRegionId] = useState<UUID | ''>('');
  const [storeIds, setStoreIds] = useState<UUID[]>([]);
  const [sort, setSort] = useState<ComparisonSort>({ key: 'rank', dir: 'asc' });

  const allowedStores = useMemo(() => {
    const allowed = new Set(storesWith('reports.comparison'));
    return stores.filter((s) => allowed.has(s.id));
  }, [stores, storesWith]);

  // Only regions that contain at least one store the user can compare.
  const regionOptions = useMemo(
    () => (regionsQuery.data ?? []).filter((r) => allowedStores.some((s) => s.region_id === r.id)),
    [regionsQuery.data, allowedStores],
  );

  const storeOptions = useMemo(
    () =>
      allowedStores
        .filter((s) => !regionId || s.region_id === regionId)
        .map((s) => ({ value: s.id, label: s.name, searchText: `${s.name} ${s.code}`, hint: s.code })),
    [allowedStores, regionId],
  );

  const storeCodes = useMemo(() => new Map(stores.map((s) => [s.id, s.code])), [stores]);

  const query = useComparison(
    {
      from: range.from,
      to: range.to,
      region_id: regionId || undefined,
      store_ids: storeIds.length > 0 ? storeIds : undefined,
    },
    { enabled: allowedStores.length > 0 },
  );

  const rows = useMemo(() => query.data?.stores ?? [], [query.data]);
  const sortedRows = useMemo(() => sortComparisonRows(rows, sort, lang), [rows, sort, lang]);
  const outliers = useMemo(() => computeComparisonOutliers(rows), [rows]);
  const outlierCount = countOutliers(outliers);

  const changeRegion = (next: UUID | '') => {
    setRegionId(next);
    // Keep only selected stores that belong to the new region.
    if (next) setStoreIds((prev) => prev.filter((id) => allowedStores.find((s) => s.id === id)?.region_id === next));
  };

  const hasFilters = regionId !== '' || storeIds.length > 0;
  const clearFilters = () => {
    setRegionId('');
    setStoreIds([]);
  };

  if (allowedStores.length === 0) {
    return (
      <div className="stack">
        <PageHeader title={t('nav.comparison')} description={t('comparison.description')} />
        <EmptyState icon="store" title={t('comparison.noStores.title')} description={t('comparison.noStores.body')} />
      </div>
    );
  }

  let body: ReactNode;
  if (query.isLoading) {
    body = <SkeletonTable rows={6} columns={8} />;
  } else if (query.isError && query.data === undefined) {
    body = <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  } else if (rows.length === 0) {
    body = (
      <EmptyState
        icon="compare"
        title={t('comparison.empty.title')}
        description={hasFilters ? t('comparison.empty.filtered') : t('comparison.empty.body')}
        action={
          hasFilters ? (
            <Button size="sm" icon="x" onClick={clearFilters}>
              {t('common.clearFilters')}
            </Button>
          ) : undefined
        }
      />
    );
  } else {
    body = (
      <>
        {query.isError ? (
          <div className="comparison-stale">
            <Banner
              tone="warning"
              role="alert"
              title={t('comparison.stale')}
              action={
                <Button size="sm" icon="refresh" onClick={() => void query.refetch()}>
                  {t('common.retry')}
                </Button>
              }
            >
              {errorMessage(query.error, t)}
            </Banner>
          </div>
        ) : null}
        <ComparisonTable rows={sortedRows} outliers={outliers} sort={sort} onSortChange={setSort} storeCodes={storeCodes} />
        <ComparisonLegend rowCount={rows.length} />
      </>
    );
  }

  const subtitle =
    rows.length > 0
      ? `${t('comparison.table.storeCount', { count: rows.length })} · ${t('comparison.table.outlierCount', { count: outlierCount })}`
      : undefined;

  return (
    <div className="stack">
      <PageHeader title={t('nav.comparison')} description={t('comparison.description')} />

      <div className="stack-sm">
        <div className="toolbar">
          <DateRangePicker value={range} onChange={setRange} timeZone={timezone} />
          {regionOptions.length > 0 ? (
            <Field label={t('comparison.filters.region')}>
              <Select value={regionId} onChange={(e) => changeRegion(e.target.value)}>
                <option value="">{t('comparison.filters.allRegions')}</option>
                {regionOptions.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          {allowedStores.length > 1 ? (
            <MultiSelect
              label={t('comparison.filters.stores')}
              options={storeOptions}
              value={storeIds}
              onChange={setStoreIds}
              placeholder={t('comparison.filters.allStores')}
            />
          ) : null}
        </div>
        <TimezoneNote timeZone={timezone} />
      </div>

      <Card
        title={t('comparison.table.title')}
        subtitle={subtitle}
        flush
        actions={query.isFetching && !query.isLoading ? <Spinner label={t('comparison.updating')} /> : null}
      >
        {body}
      </Card>

      {rows.length > 0 ? (
        <Card title={t('comparison.chart.title')} subtitle={t('comparison.chart.subtitle')}>
          <ComparisonEntriesChart rows={rows} />
        </Card>
      ) : null}
    </div>
  );
}
