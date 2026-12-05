/**
 * Store dashboard (CV-FR-91). Live values arrive through `/ws` dashboard messages (written into
 * the `qk.dashboard(storeId)` cache by the realtime provider); polling is the fallback (15 s
 * while the socket is down, a slow safety refetch while it is up).
 */
import { useQueryClient } from '@tanstack/react-query';
import { useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useEventsInfinite } from '@/api/events';
import { useStoreDashboard } from '@/api/notifications';
import { qk } from '@/api/queryKeys';
import type { DashboardZone } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { axisProps, barProps, ChartSection, ChartTooltip, gridProps, type RechartsTooltipProps } from '@/components/charts';
import { DateTime, RelativeTime } from '@/components/DateTime';
import { TimezoneNote } from '@/components/misc';
import { EventStatusBadge, SeverityBadge } from '@/components/status';
import { buttonClass } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, SkeletonBlock, SkeletonTable } from '@/components/ui/Feedback';
import { Card, Legend, Meter, PageHeader } from '@/components/ui/Layout';
import { formatNumber, formatPercent, formatRelativeTime, NOT_SET } from '@/lib/format';
import { useNow } from '@/lib/hooks';
import { SERIES } from '@/lib/palette';
import { useRealtime, useRealtimeEvents } from '@/realtime/RealtimeProvider';
import { DashboardKpis } from './DashboardKpis';
import { CRITICAL_STALE_AFTER_MS, dashboardRefetchInterval, dataAgeMs, occupancyZones, STALE_AFTER_MS, trafficRows, trafficTotals, type TrafficRow } from './dashboardModel';
import { useThrottledValue } from './useThrottledValue';

const ENTRIES_COLOR = SERIES[0];
const EXITS_COLOR = SERIES[1];

export default function DashboardPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { can } = useMe();
  const { storeId, store, timezone } = useStoreContext();
  const { status } = useRealtime();
  const now = useNow(15_000);
  const query = useStoreDashboard(storeId, { refetchInterval: dashboardRefetchInterval(status) });
  const data = query.data;
  const canViewEvents = can('events.view', storeId);

  const liveSummary = data
    ? t('dashboard.liveSummary', {
        occupancy: formatNumber(data.occupancy.current, lang),
        entries: formatNumber(data.entries_today, lang),
        alerts: formatNumber(data.open_alerts.total, lang),
      })
    : '';
  const announced = useThrottledValue(liveSummary, 30_000);

  const header = (
    <PageHeader
      title={t('nav.dashboard')}
      eyebrow={store?.name}
      description={data ? t('common.asOf', { time: formatRelativeTime(data.as_of, lang, now) }) : t('dashboard.description')}
      actions={<TimezoneNote timeZone={timezone} />}
    />
  );

  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('dashboard.noStore')} />
      </>
    );
  }

  if (query.isLoading) {
    return (
      <>
        {header}
        <div className="grid-4">
          {Array.from({ length: 8 }, (_, i) => (
            <div key={i} className="card" style={{ padding: 20 }}>
              <SkeletonBlock lines={2} height={18} />
            </div>
          ))}
        </div>
      </>
    );
  }

  if (!data) {
    return (
      <>
        {header}
        <Card>
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        </Card>
      </>
    );
  }

  const age = dataAgeMs(data.as_of, now);

  return (
    <>
      {header}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {announced}
      </div>
      <div className="stack">
        {!data.edge_online ? (
          <Banner tone="critical" icon="wifiOff" title={t('dashboard.edgeOffline.title')} role="alert">
            {t('dashboard.edgeOffline.body', { time: formatRelativeTime(data.as_of, lang, now) })}
          </Banner>
        ) : age > STALE_AFTER_MS ? (
          <Banner tone={age > CRITICAL_STALE_AFTER_MS ? 'critical' : 'warning'} icon="clock" role="status">
            {t('dashboard.stale', { time: formatRelativeTime(data.as_of, lang, now) })}
          </Banner>
        ) : null}
        {query.isError ? (
          <Banner tone="warning" role="status">
            {t('dashboard.refreshFailed')}
          </Banner>
        ) : null}

        <DashboardKpis data={data} storeId={storeId} canViewEvents={canViewEvents} />

        <div className="grid-2 grid-2--wide">
          <ZonesCard zones={data.zones} />
          <TrafficCard rows={trafficRows(data.traffic_last_hours, lang, timezone)} />
        </div>

        {canViewEvents ? <LatestEvents storeId={storeId} /> : null}
      </div>
    </>
  );
}

function ZonesCard({ zones }: { zones: DashboardZone[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const rows = occupancyZones(zones);
  return (
    <Card title={t('dashboard.zones.title')} subtitle={t('dashboard.zones.subtitle')} flush>
      {rows.length === 0 ? (
        <EmptyState compact icon="zones" title={t('dashboard.zones.empty')} />
      ) : (
        <div className="table-wrap">
          <table className="table table--compact">
            <thead>
              <tr>
                <th>{t('common.zone')}</th>
                <th className="num">{t('dashboard.zones.occupancy')}</th>
                <th className="num">{t('dashboard.zones.employees')}</th>
                <th className="num">{t('dashboard.zones.customers')}</th>
                <th>{t('dashboard.zones.capacity')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((z) => (
                <tr key={z.zone_id}>
                  <td>
                    <div className="strong">{z.zone_name}</div>
                    <div className="text-xs muted">{t(`enums.zoneType.${z.type}`)}</div>
                  </td>
                  <td className="num">{formatNumber(z.occupancy, lang)}</td>
                  <td className="num">{formatNumber(z.employees, lang)}</td>
                  <td className="num">{formatNumber(z.customers, lang)}</td>
                  <td style={{ minWidth: 120 }}>
                    {z.pct === null ? (
                      <span className="faint">{NOT_SET}</span>
                    ) : (
                      <div className="stack-sm" style={{ gap: 4 }}>
                        <span className="text-xs nums">
                          {formatPercent(z.pct, lang)} · {formatNumber(z.capacity, lang)}
                        </span>
                        <Meter value={z.pct} label={t('dashboard.zones.capacityMeter', { zone: z.zone_name })} />
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function TrafficTooltip({ active, payload }: RechartsTooltipProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const row = active ? (payload?.[0]?.payload as TrafficRow | undefined) : undefined;
  if (!row) return null;
  return (
    <ChartTooltip
      title={row.label}
      rows={[
        { label: t('dashboard.traffic.entries'), value: formatNumber(row.entries, lang), color: ENTRIES_COLOR },
        { label: t('dashboard.traffic.exits'), value: formatNumber(row.exits, lang), color: EXITS_COLOR },
      ]}
    />
  );
}

function TrafficCard({ rows }: { rows: TrafficRow[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const totals = trafficTotals(rows);
  const summary = t('dashboard.traffic.summary', { entries: formatNumber(totals.entries, lang), exits: formatNumber(totals.exits, lang) });
  return (
    <Card title={t('dashboard.traffic.title')} subtitle={summary}>
      <ChartSection
        summary={summary}
        height={240}
        empty={rows.length === 0}
        emptyText={t('dashboard.traffic.empty')}
        legend={
          <Legend
            items={[
              { label: t('dashboard.traffic.entries'), color: ENTRIES_COLOR },
              { label: t('dashboard.traffic.exits'), color: EXITS_COLOR },
            ]}
          />
        }
        chart={
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: -12 }} barGap={2}>
              <CartesianGrid {...gridProps} />
              <XAxis dataKey="label" {...axisProps} interval="preserveStartEnd" minTickGap={12} />
              <YAxis {...axisProps} allowDecimals={false} width={44} />
              <Tooltip cursor={{ fill: 'var(--surface-3)' }} content={(p) => <TrafficTooltip active={p.active} payload={p.payload} />} />
              <Bar dataKey="entries" name={t('dashboard.traffic.entries')} fill={ENTRIES_COLOR} {...barProps} />
              <Bar dataKey="exits" name={t('dashboard.traffic.exits')} fill={EXITS_COLOR} {...barProps} />
            </BarChart>
          </ResponsiveContainer>
        }
        table={
          <table className="table table--compact">
            <caption className="sr-only">{summary}</caption>
            <thead>
              <tr>
                <th>{t('common.time')}</th>
                <th className="num">{t('dashboard.traffic.entries')}</th>
                <th className="num">{t('dashboard.traffic.exits')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.ts}>
                  <td>{r.label}</td>
                  <td className="num">{formatNumber(r.entries, lang)}</td>
                  <td className="num">{formatNumber(r.exits, lang)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        }
      />
    </Card>
  );
}

function LatestEvents({ storeId }: { storeId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const filters = useMemo(() => ({ store_ids: [storeId] }), [storeId]);
  const list = useEventsInfinite(filters, { limit: 8 });
  const lastRefresh = useRef(0);
  const events = list.data?.pages[0]?.items ?? [];

  // New events of this store: refresh the short list (at most every 5 s); updates of listed
  // events are merged into the cache by the realtime provider.
  useRealtimeEvents((event) => {
    if (event.store_id !== storeId || events.some((e) => e.id === event.id)) return;
    const nowMs = Date.now();
    if (nowMs - lastRefresh.current < 5_000) return;
    lastRefresh.current = nowMs;
    void qc.invalidateQueries({ queryKey: qk.events.list(filters, 8) });
  });

  return (
    <Card
      title={t('dashboard.events.title')}
      actions={
        <Link to="/events" className={buttonClass('ghost', 'sm')}>
          {t('dashboard.events.viewAll')}
        </Link>
      }
      flush
    >
      {list.isLoading ? (
        <SkeletonTable rows={4} columns={3} />
      ) : list.isError && !list.data ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} compact />
      ) : events.length === 0 ? (
        <EmptyState compact icon="checkCircle" title={t('dashboard.events.empty')} />
      ) : (
        <ul className="list" aria-live="polite">
          {events.map((e) => (
            <li key={e.id}>
              <Link to={`/events/${e.id}`} className="list__item list__item--link">
                <SeverityBadge severity={e.severity} size="sm" />
                <span className="grow" style={{ minWidth: 0 }}>
                  <span className="truncate strong" style={{ display: 'block' }}>
                    {e.title}
                  </span>
                  <span className="text-xs muted truncate" style={{ display: 'block' }}>
                    {[e.zone_name, e.camera_name].filter(Boolean).join(' · ') || e.store_name} · <DateTime value={e.triggered_at} storeId={e.store_id} format="time" />
                  </span>
                </span>
                <EventStatusBadge status={e.status} size="sm" />
                <span className="text-xs faint hide-sm nowrap">
                  <RelativeTime value={e.triggered_at} storeId={e.store_id} />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
