/** Compact review statistics for the selected stores and dates (`GET /events/stats`). */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useEventStats } from '@/api/events';
import type { UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { InfoTip } from '@/components/misc';
import { EventStatusBadge } from '@/components/status';
import { ErrorState, Skeleton } from '@/components/ui/Feedback';
import { EVENT_STATUSES } from '@/contracts';
import type { DateRange } from '@/lib/dateRange';
import { formatDuration, formatNumber, formatRatio } from '@/lib/format';

function Stat({ label, value, info }: { label: ReactNode; value: ReactNode; info?: ReactNode }) {
  return (
    <div className="events-stat">
      <dt className="events-stat__label">
        {label}
        {info}
      </dt>
      <dd className="events-stat__value nums">{value}</dd>
    </div>
  );
}

export function EventStatsStrip({ storeIds, range }: { storeIds: UUID[]; range: Pick<DateRange, 'from' | 'to'> }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const stats = useEventStats({ store_ids: storeIds, from: range.from, to: range.to }, { enabled: storeIds.length > 0 });

  if (stats.isLoading) {
    return (
      <div className="events-stats" aria-busy="true">
        <span className="sr-only" role="status">
          {t('common.loading')}
        </span>
        {Array.from({ length: 7 }, (_, i) => (
          <div key={i} className="events-stat">
            <Skeleton width="60%" height={12} />
            <Skeleton width="40%" height={20} style={{ marginTop: 6 }} />
          </div>
        ))}
      </div>
    );
  }
  if (stats.isError && !stats.data) {
    return (
      <div className="card">
        <ErrorState compact error={stats.error} onRetry={() => void stats.refetch()} title={t('events.stats.error')} />
      </div>
    );
  }
  const s = stats.data;
  if (!s) return null;

  return (
    <section aria-label={t('events.stats.title')}>
      <dl className="events-stats">
        <Stat label={t('events.stats.total')} value={formatNumber(s.total, lang)} />
        {EVENT_STATUSES.map((status) => (
          <Stat key={status} label={<EventStatusBadge status={status} size="sm" />} value={formatNumber(s.by_status?.[status] ?? 0, lang)} />
        ))}
        <Stat
          label={t('events.stats.precision')}
          value={formatRatio(s.precision, lang)}
          info={<InfoTip label={t('events.stats.precisionInfo')}>{t('events.stats.precisionHelp')}</InfoTip>}
        />
        <Stat label={t('events.stats.meanAck')} value={formatDuration(s.mean_ack_seconds, lang)} />
      </dl>
      <p className="text-xs muted mt-1">{t('events.stats.scope')}</p>
    </section>
  );
}
