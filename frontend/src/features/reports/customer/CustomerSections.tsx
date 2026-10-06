/** Customer report sections: traffic by hour, dwell, peak days, occupancy, queues and tables. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useOccupancy, usePeakDays, useQueues, useTables } from '@/api/analytics';
import type { Bucket, CustomerReport, DwellZone } from '@/api/types';
import { useLanguage } from '@/app/language';
import { axisProps, barProps, ChartSection, ChartTooltip, gridProps, horizontalBarProps, type RechartsTooltipProps } from '@/components/charts';
import { useDateFormatter } from '@/components/DateTime';
import { EmptyState, ErrorState, Skeleton, SkeletonTable } from '@/components/ui/Feedback';
import { Card, Legend } from '@/components/ui/Layout';
import { EMPTY, formatDuration, formatHour, formatLocalDate, formatNumber, formatPercent, weekdayName } from '@/lib/format';
import { CHART, heatColor, SERIES } from '@/lib/palette';
import { LabeledSegmented } from './LabeledSegmented';
import { durationTicks, timeTickStyle, tooltipDatum } from './reportUtils';
import { chronologicalDays, foldQueueSeries, peakHourGrid, seriesMax, topDays, weekdaySeries, type QueueMetric, type QueueRow } from './series';

interface RangeProps {
  storeId: string;
  from: string;
  to: string;
  bucket: Bucket;
}

// ------------------------------------------------------------------ traffic by hour
export function TrafficByHour({ report }: { report: CustomerReport }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const data = useMemo(() => [...report.traffic_by_hour].sort((a, b) => a.hour - b.hour).map((h) => ({ ...h, label: formatHour(h.hour) })), [report.traffic_by_hour]);
  const peak = data.reduce<(typeof data)[number] | null>((best, d) => (!best || d.avg_entries > best.avg_entries ? d : best), null);
  const summary = peak ? t('customer.hourly.summary', { hour: peak.label, avg: formatNumber(peak.avg_entries, lang, { maximumFractionDigits: 1 }) }) : t('customer.hourly.title');
  return (
    <Card title={t('customer.hourly.title')} subtitle={summary}>
      <ChartSection
        summary={summary}
        empty={data.every((d) => d.total_entries === 0)}
        emptyText={t('customer.empty')}
        chart={
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid {...gridProps} />
              <XAxis dataKey="label" {...axisProps} interval="preserveStartEnd" minTickGap={10} />
              <YAxis {...axisProps} width={44} />
              <Tooltip
                cursor={{ fill: 'var(--surface-3)' }}
                content={(p: RechartsTooltipProps) => {
                  const d = tooltipDatum<(typeof data)[number]>(p.payload);
                  return d && p.active ? (
                    <ChartTooltip
                      title={d.label}
                      rows={[
                        { label: t('customer.hourly.avg'), value: formatNumber(d.avg_entries, lang, { maximumFractionDigits: 1 }), color: CHART.primary },
                        { label: t('customer.hourly.total'), value: formatNumber(d.total_entries, lang) },
                      ]}
                    />
                  ) : null;
                }}
              />
              <Bar dataKey="avg_entries" name={t('customer.hourly.avg')} fill={CHART.primary} {...barProps} />
            </BarChart>
          </ResponsiveContainer>
        }
        table={
          <table className="table table--compact">
            <thead>
              <tr>
                <th>{t('customer.hourly.hour')}</th>
                <th className="num">{t('customer.hourly.avg')}</th>
                <th className="num">{t('customer.hourly.total')}</th>
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.hour}>
                  <td>{d.label}</td>
                  <td className="num">{formatNumber(d.avg_entries, lang, { maximumFractionDigits: 1 })}</td>
                  <td className="num">{formatNumber(d.total_entries, lang)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        }
      />
    </Card>
  );
}

// ------------------------------------------------------------------ dwell
export function DwellChart({ dwell }: { dwell: DwellZone[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const data = useMemo(() => [...dwell].filter((z) => z.median_seconds !== null || z.p90_seconds !== null).sort((a, b) => (b.median_seconds ?? 0) - (a.median_seconds ?? 0)), [dwell]);
  const maxSeconds = data.reduce((m, z) => Math.max(m, z.p90_seconds ?? 0, z.median_seconds ?? 0), 0);
  const ticks = durationTicks(maxSeconds);
  const summary = data[0] ? t('customer.dwell.summary', { zone: data[0].zone_name, median: formatDuration(data[0].median_seconds, lang) }) : t('customer.dwell.title');
  return (
    <Card title={t('customer.dwell.title')} subtitle={summary}>
      <ChartSection
        summary={summary}
        height={Math.max(180, data.length * 42 + 40)}
        empty={data.length === 0}
        emptyText={t('customer.empty')}
        legend={
          <Legend
            items={[
              { label: t('customer.dwell.median'), color: SERIES[0] },
              { label: t('customer.dwell.p90'), color: SERIES[1] },
            ]}
          />
        }
        chart={
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 16, bottom: 4, left: 4 }} barGap={2}>
              <CartesianGrid {...gridProps} horizontal={false} vertical />
              <XAxis type="number" {...axisProps} ticks={ticks} domain={[0, ticks[ticks.length - 1] ?? 'auto']} tickFormatter={(v: number) => formatDuration(v, lang)} />
              <YAxis type="category" dataKey="zone_name" {...axisProps} width={120} interval={0} />
              <Tooltip
                cursor={{ fill: 'var(--surface-3)' }}
                content={(p: RechartsTooltipProps) => {
                  const d = tooltipDatum<DwellZone>(p.payload);
                  return d && p.active ? (
                    <ChartTooltip
                      title={d.zone_name}
                      rows={[
                        { label: t('customer.dwell.median'), value: formatDuration(d.median_seconds, lang), color: SERIES[0] },
                        { label: t('customer.dwell.p90'), value: formatDuration(d.p90_seconds, lang), color: SERIES[1] },
                        { label: t('customer.dwell.visits'), value: formatNumber(d.visits, lang) },
                      ]}
                    />
                  ) : null;
                }}
              />
              <Bar dataKey="median_seconds" name={t('customer.dwell.median')} fill={SERIES[0]} {...horizontalBarProps} />
              <Bar dataKey="p90_seconds" name={t('customer.dwell.p90')} fill={SERIES[1]} {...horizontalBarProps} />
            </BarChart>
          </ResponsiveContainer>
        }
        table={
          <table className="table table--compact">
            <thead>
              <tr>
                <th>{t('common.zone')}</th>
                <th className="num">{t('customer.dwell.visits')}</th>
                <th className="num">{t('customer.dwell.median')}</th>
                <th className="num">{t('customer.dwell.p90')}</th>
                <th className="num">{t('customer.dwell.avg')}</th>
              </tr>
            </thead>
            <tbody>
              {data.map((z) => (
                <tr key={z.zone_id}>
                  <td>
                    {z.zone_name} <span className="text-xs muted">· {t(`enums.zoneType.${z.zone_type}`)}</span>
                  </td>
                  <td className="num">{formatNumber(z.visits, lang)}</td>
                  <td className="num">{formatDuration(z.median_seconds, lang)}</td>
                  <td className="num">{formatDuration(z.p90_seconds, lang)}</td>
                  <td className="num">{formatDuration(z.avg_seconds, lang)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        }
      />
    </Card>
  );
}

// ------------------------------------------------------------------ peak days
export function PeakDays({ report, storeId, from, to }: { report: CustomerReport } & Omit<RangeProps, 'bucket'>) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const peak = usePeakDays({ store_id: storeId, from, to });
  const days = useMemo(() => chronologicalDays(report.peak_days).map((d) => ({ ...d, label: formatLocalDate(d.date, lang, 'month-day') })), [report.peak_days, lang]);
  const top = topDays(report.peak_days, 3);
  const summary = top.length ? t('customer.peak.summary', { days: top.map((d) => formatLocalDate(d.date, lang, 'month-day')).join(', ') }) : t('customer.peak.title');
  const weekdays = peak.data ? weekdaySeries(peak.data.weekday_avg).map((w) => ({ ...w, label: weekdayName(w.weekday, lang, 'short') })) : [];
  const grid = peak.data ? peakHourGrid(peak.data.peak_hours) : null;

  return (
    <Card title={t('customer.peak.title')} subtitle={summary}>
      <div className="stack">
        <ChartSection
          summary={summary}
          height={220}
          empty={days.length === 0}
          emptyText={t('customer.empty')}
          chart={
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={days} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="label" {...axisProps} interval="preserveStartEnd" minTickGap={12} />
                <YAxis {...axisProps} width={44} allowDecimals={false} />
                <Tooltip
                  cursor={{ fill: 'var(--surface-3)' }}
                  content={(p: RechartsTooltipProps) => {
                    const d = tooltipDatum<(typeof days)[number]>(p.payload);
                    return d && p.active ? <ChartTooltip title={formatLocalDate(d.date, lang, 'date-long')} rows={[{ label: t('customer.entries'), value: formatNumber(d.entries, lang), color: CHART.primary }]} /> : null;
                  }}
                />
                <Bar dataKey="entries" name={t('customer.entries')} fill={CHART.primary} {...barProps} />
              </BarChart>
            </ResponsiveContainer>
          }
          table={
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>{t('common.date')}</th>
                  <th className="num">{t('customer.entries')}</th>
                </tr>
              </thead>
              <tbody>
                {days.map((d) => (
                  <tr key={d.date}>
                    <td>{formatLocalDate(d.date, lang, 'date-long')}</td>
                    <td className="num">{formatNumber(d.entries, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          }
        />
        {peak.isLoading ? (
          <Skeleton height={160} />
        ) : peak.isError && !peak.data ? (
          <ErrorState error={peak.error} onRetry={() => void peak.refetch()} compact />
        ) : grid ? (
          <div className="grid-2">
            <div>
              <h3 className="section-title">{t('customer.peak.weekdays')}</h3>
              <div className="table-wrap">
                <table className="table table--compact">
                  <tbody>
                    {weekdays.map((w) => (
                      <tr key={w.weekday}>
                        <th scope="row" style={{ position: 'static' }}>
                          {w.label}
                        </th>
                        <td className="num">{w.avg === null ? EMPTY : formatNumber(w.avg, lang, { maximumFractionDigits: 1 })}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <h3 className="section-title">{t('customer.peak.hours')}</h3>
              <div className="table-wrap">
                <table className="peak-grid" aria-label={t('customer.peak.hoursLabel')}>
                  <thead>
                    <tr>
                      <th />
                      {Array.from({ length: 24 }, (_, h) => (
                        <th key={h} scope="col">
                          {h % 3 === 0 ? String(h).padStart(2, '0') : <span className="sr-only">{formatHour(h)}</span>}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {grid.cells.map((row, d) => (
                      <tr key={d}>
                        <th scope="row">{weekdayName(d, lang, 'short')}</th>
                        {row.map((v, h) => {
                          const [r, g, b, a] = heatColor(grid.max > 0 ? v / grid.max : 0);
                          return (
                            <td key={h} title={`${weekdayName(d, lang, 'long')} ${formatHour(h)}: ${formatNumber(v, lang, { maximumFractionDigits: 1 })}`} style={{ background: `rgba(${r}, ${g}, ${b}, ${a})` }}>
                              <span className="sr-only">{formatNumber(v, lang, { maximumFractionDigits: 1 })}</span>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs muted mt-1">{t('customer.peak.hoursHint')}</p>
            </div>
          </div>
        ) : null}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ occupancy
export function OccupancyChart({ storeId, from, to, bucket }: RangeProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { format } = useDateFormatter(storeId);
  const q = useOccupancy({ store_id: storeId, from, to, bucket });
  const style = timeTickStyle(bucket, { from, to });
  const data = useMemo(() => (q.data?.points ?? []).map((p) => ({ ...p, label: format(p.ts, style) })), [q.data, format, style]);
  const capacity = q.data?.capacity ?? null;
  const summary = q.data?.peak ? t('customer.occupancy.summary', { value: formatNumber(q.data.peak.value, lang), time: format(q.data.peak.ts, 'datetime') }) : t('customer.occupancy.title');
  return (
    <Card title={t('customer.occupancy.title')} subtitle={summary}>
      {q.isLoading ? (
        <Skeleton height={240} />
      ) : !q.data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} compact />
      ) : (
        <ChartSection
          summary={summary}
          empty={data.length === 0}
          emptyText={t('customer.empty')}
          legend={
            <Legend
              items={[
                { label: t('customer.occupancy.avg'), color: SERIES[0] },
                { label: t('customer.occupancy.max'), color: SERIES[1] },
              ]}
            />
          }
          chart={
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: -12 }}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="label" {...axisProps} interval="preserveStartEnd" minTickGap={24} />
                <YAxis {...axisProps} width={44} allowDecimals={false} />
                <Tooltip
                  content={(p: RechartsTooltipProps) => {
                    const d = tooltipDatum<(typeof data)[number]>(p.payload);
                    return d && p.active ? (
                      <ChartTooltip
                        title={format(d.ts, 'datetime')}
                        rows={[
                          { label: t('customer.occupancy.avg'), value: formatNumber(d.avg, lang, { maximumFractionDigits: 1 }), color: SERIES[0] },
                          { label: t('customer.occupancy.max'), value: formatNumber(d.max, lang), color: SERIES[1] },
                        ]}
                      />
                    ) : null;
                  }}
                />
                {capacity ? <ReferenceLine y={capacity} stroke="var(--critical)" strokeDasharray="4 4" label={{ value: t('customer.occupancy.capacity', { value: capacity }), fill: 'var(--chart-text)', fontSize: 11, position: 'insideTopRight' }} /> : null}
                <Line type="monotone" dataKey="avg" name={t('customer.occupancy.avg')} stroke={SERIES[0]} strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="max" name={t('customer.occupancy.max')} stroke={SERIES[1]} strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          }
          table={
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>{t('common.time')}</th>
                  <th className="num">{t('customer.occupancy.avg')}</th>
                  <th className="num">{t('customer.occupancy.max')}</th>
                </tr>
              </thead>
              <tbody>
                {data.map((d) => (
                  <tr key={d.ts}>
                    <td>{format(d.ts, 'datetime')}</td>
                    <td className="num">{formatNumber(d.avg, lang, { maximumFractionDigits: 1 })}</td>
                    <td className="num">{formatNumber(d.max, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          }
        />
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ queues
export function QueueChart({ storeId, from, to, bucket }: RangeProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { format } = useDateFormatter(storeId);
  const q = useQueues({ store_id: storeId, from, to, bucket });
  const [metric, setMetric] = useState<QueueMetric>('wait');
  const style = timeTickStyle(bucket, { from, to });
  const { series, rows } = useMemo(
    () => foldQueueSeries(q.data?.zones ?? [], metric, (count) => t('customer.queues.other', { count })),
    [q.data, metric, t],
  );
  const keys = series.map((s) => s.key);
  const max = seriesMax(rows, keys);
  const ticks = metric === 'wait' ? durationTicks(max) : undefined;
  const fmt = (v: number | null | undefined) => (metric === 'wait' ? formatDuration(v ?? null, lang) : formatNumber(v ?? null, lang, { maximumFractionDigits: 1 }));
  const labelled = rows.map((r: QueueRow) => ({ ...r, label: format(r.ts, style) }));
  const summary = t('customer.queues.summary', { count: series.length });
  return (
    <Card
      title={t('customer.queues.title')}
      subtitle={summary}
      actions={
        <LabeledSegmented<QueueMetric>
          label={t('customer.queues.metric')}
          value={metric}
          onChange={setMetric}
          options={[
            { value: 'wait', label: t('customer.queues.wait') },
            { value: 'length', label: t('customer.queues.length') },
          ]}
        />
      }
    >
      {q.isLoading ? (
        <Skeleton height={240} />
      ) : !q.data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} compact />
      ) : series.length === 0 ? (
        <EmptyState compact icon="queue" title={t('customer.queues.empty')} />
      ) : (
        <ChartSection
          summary={summary}
          legend={<Legend items={series.map((s) => ({ label: s.name, color: s.color }))} />}
          chart={
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={labelled} margin={{ top: 8, right: 12, bottom: 0, left: -4 }}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="label" {...axisProps} interval="preserveStartEnd" minTickGap={24} />
                <YAxis {...axisProps} width={56} ticks={ticks} tickFormatter={(v: number) => fmt(v)} />
                <Tooltip
                  content={(p: RechartsTooltipProps) => {
                    const d = tooltipDatum<QueueRow & { label: string }>(p.payload);
                    return d && p.active ? (
                      <ChartTooltip title={format(d.ts, 'datetime')} rows={series.map((s) => ({ label: s.name, value: fmt(d[s.key] ?? null), color: s.color }))} />
                    ) : null;
                  }}
                />
                {series.map((s) => (
                  <Line key={s.key} type="monotone" dataKey={s.key} name={s.name} stroke={s.color} strokeWidth={2} dot={false} connectNulls />
                ))}
              </LineChart>
            </ResponsiveContainer>
          }
          table={
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>{t('common.time')}</th>
                  {series.map((s) => (
                    <th key={s.key} className="num">
                      {s.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.ts}>
                    <td>{format(r.ts, 'datetime')}</td>
                    {series.map((s) => (
                      <td key={s.key} className="num">
                        {fmt(r[s.key] ?? null)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          }
        />
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ tables
export function TablesTurnover({ storeId, from, to }: Omit<RangeProps, 'bucket'>) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const q = useTables({ store_id: storeId, from, to });
  const tables = [...(q.data?.tables ?? [])].sort((a, b) => a.zone_name.localeCompare(b.zone_name, undefined, { numeric: true }));
  return (
    <Card title={t('customer.tables.title')} subtitle={t('customer.tables.subtitle')} flush>
      {q.isLoading ? (
        <SkeletonTable rows={4} columns={5} />
      ) : !q.data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} compact />
      ) : tables.length === 0 ? (
        <EmptyState compact icon="customer" title={t('customer.tables.empty')} />
      ) : (
        <div className="table-wrap">
          <table className="table table--compact">
            <thead>
              <tr>
                <th>{t('customer.tables.table')}</th>
                <th className="num">{t('customer.tables.sessions')}</th>
                <th className="num">{t('customer.tables.avgSession')}</th>
                <th className="num">{t('customer.tables.occupancy')}</th>
                <th className="num">{t('customer.tables.turnover')}</th>
              </tr>
            </thead>
            <tbody>
              {tables.map((row) => (
                <tr key={row.zone_id}>
                  <td>{row.zone_name}</td>
                  <td className="num">{formatNumber(row.sessions, lang)}</td>
                  <td className="num">{formatDuration(row.avg_session_seconds, lang)}</td>
                  <td className="num">{formatPercent(row.occupancy_pct, lang)}</td>
                  <td className="num">{formatNumber(row.turnover_per_day, lang, { maximumFractionDigits: 1 })}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
