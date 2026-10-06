/**
 * Customer report (CV-FR-93, 60–64, 73): totals, traffic by hour, dwell per zone, peak days,
 * occupancy, queues, table turnover and the movement heatmap. Each section loads and fails on
 * its own so one unavailable endpoint never blanks the page.
 */
import { useTranslation } from 'react-i18next';
import { useCustomerReport } from '@/api/reports';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { DateRangePicker } from '@/components/DateRangePicker';
import { TimezoneNote } from '@/components/misc';
import { Banner, EmptyState, ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { Card, KpiCard, PageHeader } from '@/components/ui/Layout';
import { bucketForRange } from '@/lib/dateRange';
import { formatDuration, formatNumber } from '@/lib/format';
import { DwellChart, OccupancyChart, PeakDays, QueueChart, TablesTurnover, TrafficByHour } from './customer/CustomerSections';
import { useReportRange } from './customer/reportUtils';
import { HeatmapViewer } from './heatmap/HeatmapViewer';
import './customer/customer.css';

export default function CustomerReportPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { storeId, timezone } = useStoreContext();
  const [range, setRange] = useReportRange(timezone, 'last_7d');
  const report = useCustomerReport({ store_id: storeId, from: range.from, to: range.to });
  const bucket = bucketForRange(range);

  const header = <PageHeader title={t('nav.customer')} description={t('customer.description')} actions={<TimezoneNote timeZone={timezone} />} />;
  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('customer.noStore')} />
      </>
    );
  }
  const data = report.data;
  return (
    <>
      {header}
      <div className="stack">
        <div className="toolbar">
          <DateRangePicker value={range} onChange={setRange} timeZone={timezone} />
          {report.isFetching && data ? <span className="text-xs muted">{t('customer.updating')}</span> : null}
        </div>
        {report.isError && data ? <Banner tone="warning">{t('customer.stale')}</Banner> : null}
        {report.isLoading ? (
          <Card>
            <SkeletonBlock lines={6} />
          </Card>
        ) : !data ? (
          <Card>
            <ErrorState error={report.error} onRetry={() => void report.refetch()} />
          </Card>
        ) : (
          <>
            <div className="grid-4">
              <KpiCard icon="door" label={t('customer.totals.entries')} value={formatNumber(data.totals.entries, lang)} meta={t('customer.totals.exits', { value: formatNumber(data.totals.exits, lang) })} />
              <KpiCard icon="calendar" label={t('customer.totals.avgDaily')} value={formatNumber(data.totals.avg_daily_entries, lang, { maximumFractionDigits: 1 })} />
              <KpiCard icon="clock" label={t('customer.totals.medianDwell')} value={formatDuration(data.totals.median_dwell_seconds, lang)} />
              <KpiCard icon="zones" label={t('customer.totals.zones')} value={formatNumber(data.dwell.length, lang)} meta={t('customer.totals.zonesMeta')} />
            </div>
            <div className="grid-2">
              <TrafficByHour report={data} />
              <DwellChart dwell={data.dwell} />
            </div>
            <PeakDays report={data} storeId={storeId} from={range.from} to={range.to} />
          </>
        )}
        <div className="grid-2">
          <OccupancyChart storeId={storeId} from={range.from} to={range.to} bucket={bucket} />
          <QueueChart storeId={storeId} from={range.from} to={range.to} bucket={bucket} />
        </div>
        <TablesTurnover storeId={storeId} from={range.from} to={range.to} />
        <HeatmapViewer key={storeId} storeId={storeId} from={range.from} to={range.to} floors={data?.floors ?? []} />
      </div>
    </>
  );
}
