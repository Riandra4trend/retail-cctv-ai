/** Headline KPI tiles of the store dashboard (CV-FR-91). */
import { useTranslation } from 'react-i18next';
import type { StoreDashboard, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useDateFormatter } from '@/components/DateTime';
import { Badge, SeverityBadge } from '@/components/status';
import { KpiCard, Meter } from '@/components/ui/Layout';
import { EMPTY, formatDuration, formatNumber, formatPercent } from '@/lib/format';
import { coverageTone, OPEN_ALERTS_LINK, queueSummary, roleSplit, severityCounts } from './dashboardModel';

export function DashboardKpis({ data, storeId, canViewEvents }: { data: StoreDashboard; storeId: UUID; canViewEvents: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { format } = useDateFormatter(storeId);
  const n = (v: number | null | undefined) => formatNumber(v, lang);

  const occ = data.occupancy;
  const queues = queueSummary(data.queues);
  const severities = severityCounts(data.open_alerts.by_severity);
  const coverage = data.staff_coverage_pct;
  const tone = coverageTone(coverage);
  const split = roleSplit(data.employees_present, data.customers_present);
  const cams = data.cameras;

  return (
    <div className="grid-auto dashboard-kpis">
      <KpiCard
        icon="users"
        label={t('dashboard.kpi.occupancy')}
        value={n(occ.current)}
        unit={t('common.people')}
        meta={
          occ.peak_today_at
            ? t('dashboard.kpi.peakAt', { value: n(occ.peak_today), time: format(occ.peak_today_at, 'time') })
            : t('dashboard.kpi.peak', { value: n(occ.peak_today) })
        }
      >
        {occ.capacity !== null ? (
          <div className="stack-sm">
            <Meter value={occ.pct} label={t('dashboard.kpi.occupancyMeter')} />
            <span className="text-xs muted">
              {t('dashboard.kpi.ofCapacity', { pct: formatPercent(occ.pct, lang), capacity: n(occ.capacity) })}
            </span>
          </div>
        ) : (
          <span className="text-xs muted">{t('dashboard.kpi.noCapacity')}</span>
        )}
      </KpiCard>

      <KpiCard
        icon="door"
        label={t('dashboard.kpi.entries')}
        value={n(data.entries_today)}
        meta={t('dashboard.kpi.exits', { value: n(data.exits_today) })}
      />

      <KpiCard
        icon="queue"
        label={t('dashboard.kpi.queues')}
        value={data.queues.length > 0 ? n(queues.people) : EMPTY}
        unit={data.queues.length > 0 ? t('common.people') : undefined}
        meta={data.queues.length === 0 ? t('dashboard.kpi.noQueues') : undefined}
      >
        {data.queues.length > 0 ? (
          <ul className="dashboard-queues" role="list">
            {data.queues.map((q) => (
              <li key={q.zone_id}>
                <span className="truncate">{q.zone_name}</span>
                <span className="nums dashboard-queues__value">
                  {q.wait_seconds !== null
                    ? t('dashboard.kpi.queueLine', { length: n(q.length), wait: formatDuration(q.wait_seconds, lang) })
                    : t('dashboard.kpi.queueLineNoWait', { length: n(q.length) })}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </KpiCard>

      <KpiCard
        icon="bell"
        label={t('dashboard.kpi.openAlerts')}
        value={n(data.open_alerts.total)}
        to={canViewEvents ? OPEN_ALERTS_LINK : undefined}
        meta={canViewEvents ? t('dashboard.kpi.viewOpenAlerts') : undefined}
      >
        <div className="row-wrap gap-1">
          {severities.map(({ severity, count }) => (
            <span key={severity} className={count === 0 ? 'dashboard-sev dashboard-sev--zero' : 'dashboard-sev'}>
              <SeverityBadge severity={severity} size="sm" />
              <span className="nums strong">{n(count)}</span>
            </span>
          ))}
        </div>
      </KpiCard>

      <KpiCard
        icon="shield"
        label={t('dashboard.kpi.coverage')}
        value={formatPercent(coverage, lang)}
        meta={coverage === null ? t('dashboard.kpi.noShift') : t('dashboard.kpi.coverageHint')}
      >
        {tone ? <Meter value={coverage} label={t('dashboard.kpi.coverage')} tone={tone} /> : null}
      </KpiCard>

      <KpiCard icon="user" label={t('dashboard.kpi.present')} value={n(data.employees_present + data.customers_present)} unit={t('common.people')}>
        <div className="stack-sm">
          <div className="dashboard-split" aria-hidden="true">
            <span className="dashboard-split__employees" style={{ width: `${split.employeePct}%` }} />
            <span className="dashboard-split__customers" style={{ width: `${split.customerPct}%` }} />
          </div>
          <div className="dashboard-split__legend text-xs">
            <span className="legend__item">
              <span className="legend__swatch dashboard-split__employees" aria-hidden="true" />
              {t('enums.personRole.employee')}
              <span className="nums strong">{n(data.employees_present)}</span>
            </span>
            <span className="legend__item">
              <span className="legend__swatch dashboard-split__customers" aria-hidden="true" />
              {t('enums.personRole.customer')}
              <span className="nums strong">{n(data.customers_present)}</span>
            </span>
          </div>
        </div>
      </KpiCard>

      <KpiCard icon="cctv" label={t('dashboard.kpi.cameras')} value={n(cams.online)} unit={t('dashboard.kpi.ofTotal', { total: n(cams.total) })}>
        <div className="row-wrap gap-1">
          <Badge tone="success" icon="checkCircle" size="sm">
            {t('dashboard.kpi.camerasOnline', { value: n(cams.online) })}
          </Badge>
          <Badge tone={cams.degraded > 0 ? 'warning' : 'neutral'} icon="alert" size="sm">
            {t('dashboard.kpi.camerasDegraded', { value: n(cams.degraded) })}
          </Badge>
          <Badge tone={cams.offline > 0 ? 'critical' : 'neutral'} icon="wifiOff" size="sm">
            {t('dashboard.kpi.camerasOffline', { value: n(cams.offline) })}
          </Badge>
        </div>
      </KpiCard>
    </div>
  );
}
