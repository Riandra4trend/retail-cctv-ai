/**
 * Workforce report (CV-FR-92, CV-FR-33). Aggregate by default (privacy NFR): zone coverage, idle
 * and working share, phone use and time outside the assigned zone per shift / zone / day.
 * Individual timelines are a separate tab, available only when the organization's HR policy and
 * the user's permission allow it.
 */
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkforceReport } from '@/api/reports';
import type { UUID, WorkforceGroupBy, WorkforceRow } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateRangePicker } from '@/components/DateRangePicker';
import { TimezoneNote } from '@/components/misc';
import { Badge } from '@/components/status';
import { Banner, EmptyState, ErrorState, SkeletonBlock, SkeletonTable, Spinner } from '@/components/ui/Feedback';
import { Card, KpiCard, PageHeader, Tabs, tabPanelProps } from '@/components/ui/Layout';
import type { DateRange } from '@/lib/dateRange';
import { formatDuration, formatNumber, formatPercent } from '@/lib/format';
import { LabeledSegmented } from './customer/LabeledSegmented';
import { useReportRange } from './customer/reportUtils';
import { IndividualTimelines } from './workforce/IndividualTimelines';
import { StateStackChart } from './workforce/StateStackChart';
import { workforceRowLabel } from './workforce/stateStack';
import { WorkforceTable } from './workforce/WorkforceTable';
import './workforce/workforce.css';

type TabId = 'aggregate' | 'individual';
const GROUPS: WorkforceGroupBy[] = ['shift', 'zone', 'day'];
const TABS_ID = 'workforce-tabs';

export default function WorkforceReportPage() {
  const { t } = useTranslation();
  const { storeId, store, timezone } = useStoreContext();
  const { me, can } = useMe();
  const [range, setRange] = useReportRange(timezone);
  const [groupBy, setGroupBy] = useState<WorkforceGroupBy>('shift');
  const [tab, setTab] = useState<TabId>('aggregate');

  const policyOn = me.org.settings?.hr_individual_reports === true;
  const permitted = can('reports.workforce_individual', storeId);
  const individualEnabled = policyOn && permitted;

  const header = <PageHeader title={t('nav.workforce')} description={t('workforce.description')} eyebrow={store?.name} />;

  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('workforce.noStore.title')} description={t('workforce.noStore.description')} />
      </>
    );
  }

  return (
    <>
      {header}
      <Tabs<TabId>
        idPrefix={TABS_ID}
        label={t('workforce.tabs.label')}
        value={tab}
        onChange={setTab}
        tabs={[
          { id: 'aggregate', label: t('workforce.tabs.aggregate'), icon: 'chart' },
          { id: 'individual', label: t('workforce.tabs.individual'), icon: individualEnabled ? 'users' : 'lock' },
        ]}
      />
      <div {...tabPanelProps(TABS_ID, tab)} className="mt-4">
        {tab === 'aggregate' ? (
          <AggregatePanel storeId={storeId} timeZone={timezone} range={range} onRangeChange={setRange} groupBy={groupBy} onGroupByChange={setGroupBy} />
        ) : (
          <IndividualTimelines key={storeId} storeId={storeId} timeZone={timezone} policyOn={policyOn} permitted={permitted} canManageOrg={can('org.manage')} />
        )}
      </div>
    </>
  );
}

function AggregatePanel({
  storeId,
  timeZone,
  range,
  onRangeChange,
  groupBy,
  onGroupByChange,
}: {
  storeId: UUID;
  timeZone: string;
  range: DateRange;
  onRangeChange: (range: DateRange) => void;
  groupBy: WorkforceGroupBy;
  onGroupByChange: (groupBy: WorkforceGroupBy) => void;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const query = useWorkforceReport({ store_id: storeId, from: range.from, to: range.to, group_by: groupBy });
  const report = query.data;
  const shownGroup = report?.group_by ?? groupBy;
  const labelOf = useCallback((row: WorkforceRow) => workforceRowLabel(row, shownGroup, lang), [shownGroup, lang]);
  const rowHeader = t(`workforce.groupByOptions.${shownGroup}`);
  const updating = query.isFetching && query.isPlaceholderData;

  const controls = (
    <div className="toolbar">
      <DateRangePicker value={range} onChange={onRangeChange} timeZone={timeZone} />
      <LabeledSegmented<WorkforceGroupBy>
        label={t('workforce.groupByLabel')}
        value={groupBy}
        onChange={onGroupByChange}
        options={GROUPS.map((g) => ({ value: g, label: t(`workforce.groupByOptions.${g}`) }))}
      />
      <TimezoneNote timeZone={timeZone} />
      {updating ? <Spinner label={t('workforce.updating')} /> : null}
    </div>
  );

  if (query.isLoading || (!report && !query.isError)) {
    return (
      <div className="stack">
        {controls}
        <div className="grid-4">
          {[0, 1, 2, 3].map((i) => (
            <KpiCard key={i} label={<span className="skeleton" style={{ width: 80, height: 12 }} aria-hidden="true" />} value="" loading />
          ))}
        </div>
        <Card>
          <SkeletonBlock lines={6} height={18} />
        </Card>
        <Card flush>
          <SkeletonTable rows={4} columns={8} />
        </Card>
      </div>
    );
  }

  if (!report) {
    return (
      <div className="stack">
        {controls}
        <Card>
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        </Card>
      </div>
    );
  }

  const totals = report.totals;
  return (
    <div className="stack" aria-busy={updating || undefined}>
      {controls}

      {query.isError ? (
        <Banner tone="warning" title={t('workforce.staleTitle')} role="alert">
          {t('workforce.staleBody')}
        </Banner>
      ) : null}

      <Banner tone="info" icon="shield" title={t('workforce.notes.title')}>
        {report.notes.length > 0 ? (
          <ul className="workforce-notes">
            {report.notes.map((note, i) => (
              <li key={`${i}-${note}`}>{note}</li>
            ))}
          </ul>
        ) : (
          t('workforce.notes.default')
        )}
      </Banner>

      <div className="grid-4">
        <KpiCard icon="users" label={t('workforce.kpi.coverage')} value={formatPercent(totals.coverage_pct, lang)} meta={t('workforce.kpi.coverageMeta')} />
        <KpiCard icon="checkCircle" label={t('workforce.kpi.working')} value={formatPercent(totals.working_pct, lang, 1)} meta={t('workforce.kpi.shareMeta')} />
        <KpiCard icon="clock" label={t('workforce.kpi.idle')} value={formatPercent(totals.idle_pct, lang, 1)} meta={t('workforce.kpi.shareMeta')} />
        <KpiCard
          icon="phone"
          label={t('workforce.kpi.phone')}
          value={formatNumber(totals.phone_minutes, lang, { maximumFractionDigits: 1 })}
          unit={t('common.minutesShort')}
          meta={t('workforce.kpi.phoneMeta', { minutes: formatNumber(totals.outside_zone_minutes, lang, { maximumFractionDigits: 1 }) })}
        />
      </div>

      <Card
        title={t('workforce.chart.title')}
        subtitle={t('workforce.chart.subtitle', { duration: formatDuration(totals.employee_seconds, lang) })}
        actions={
          report.aggregate_only ? (
            <Badge tone="accent" icon="shield">
              {t('workforce.aggregateOnly')}
            </Badge>
          ) : (
            <Badge tone="warning" icon="alert">
              {t('workforce.notAggregate')}
            </Badge>
          )
        }
      >
        {report.rows.length === 0 ? (
          <EmptyState icon="workforce" title={t('workforce.emptyTitle')} description={t('workforce.emptyBody')} compact />
        ) : (
          <StateStackChart rows={report.rows} labelOf={labelOf} rowHeader={rowHeader} />
        )}
      </Card>

      <Card title={t('workforce.table.title')} subtitle={t('workforce.table.subtitle')} flush>
        {report.rows.length === 0 ? (
          <EmptyState icon="workforce" title={t('workforce.emptyTitle')} compact />
        ) : (
          <WorkforceTable report={report} labelOf={labelOf} rowHeader={rowHeader} />
        )}
      </Card>
    </div>
  );
}
