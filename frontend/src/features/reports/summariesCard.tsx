/**
 * One narrative summary: headline numbers, highlights / concerns / recommendations, the daily
 * visitor trend for a week, the metrics behind it and a plain-text copy for sharing.
 */
import { useId, useMemo, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useTraffic } from '@/api/analytics';
import type { Locale, Summary } from '@/api/types';
import { useLanguage } from '@/app/language';
import { axisProps, barProps, ChartSection, ChartTooltip, gridProps, type RechartsTooltipProps } from '@/components/charts';
import { DateTime } from '@/components/DateTime';
import { CopyButton } from '@/components/misc';
import { AiSourceBadge, Badge } from '@/components/status';
import { Skeleton } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';
import { localDatesToRange } from '@/lib/dateRange';
import { EMPTY, formatDuration, formatHour, formatLocalDate, formatNumber, formatPercent, formatSignedPercent, weekdayName } from '@/lib/format';
import { CHART } from '@/lib/palette';
import { toLocalDate, weekdayOfLocalDate } from '@/lib/time';
import { tooltipDatum } from './customer/reportUtils';
import { formatMetrics, formatPeriodRange, stripStorePrefix, summaryKpis, trendTone, type SummaryKpis } from './summariesUtils';

type SectionKind = 'highlights' | 'concerns' | 'recommendations';

const SECTION_ICONS: Record<SectionKind, { title: string; item: string }> = {
  highlights: { title: 'checkCircle', item: 'check' },
  concerns: { title: 'alert', item: 'alert' },
  recommendations: { title: 'target', item: 'arrowRight' },
};

function SummarySection({ kind, items }: { kind: SectionKind; items: readonly string[] }) {
  const { t } = useTranslation();
  const headingId = useId();
  const title =
    kind === 'highlights'
      ? t('summaries.sections.highlights')
      : kind === 'concerns'
        ? t('summaries.sections.concerns')
        : t('summaries.sections.recommendations');
  const icons = SECTION_ICONS[kind];
  return (
    <section className={`summaries-section summaries-section--${kind}`} aria-labelledby={headingId}>
      <h3 id={headingId} className="summaries-section__title">
        <Icon name={icons.title} size={16} />
        {title}
        {items.length > 0 ? <span className="summaries-section__count">{items.length}</span> : null}
      </h3>
      {items.length > 0 ? (
        <ul className="summaries-section__list">
          {items.map((item, i) => (
            <li key={i}>
              <Icon name={icons.item} size={14} />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm faint">{t('summaries.sections.none')}</p>
      )}
    </section>
  );
}

/** "▲ +3,1%" chip; the colour says whether the change is good news. */
export function TrendChip({ changePct, lowerIsBetter = false, lang }: { changePct: number | null; lowerIsBetter?: boolean; lang: Locale }) {
  const tone = trendTone(changePct, lowerIsBetter);
  if (tone === null || changePct === null) return null;
  const icon = tone === 'flat' ? 'minus' : changePct > 0 ? 'arrowUp' : 'arrowDown';
  return (
    <span className={`trend-chip trend-chip--${tone}`}>
      <Icon name={icon} size={12} />
      {formatSignedPercent(changePct, lang)}
    </span>
  );
}

function KpiTile({ icon, label, value, meta }: { icon: string; label: string; value: string; meta?: ReactNode }) {
  return (
    <div className="summary-kpi">
      <div className="summary-kpi__label">
        <Icon name={icon} size={15} />
        <span>{label}</span>
      </div>
      <div className="summary-kpi__value">{value}</div>
      {meta ? <div className="summary-kpi__meta">{meta}</div> : null}
    </div>
  );
}

function SummaryKpis({ kpis, weekly, lang }: { kpis: SummaryKpis; weekly: boolean; lang: Locale }) {
  const { t } = useTranslation();
  const n = (v: number | null) => (v === null ? EMPTY : formatNumber(v, lang));
  const vsLabel = weekly ? t('summaries.kpi.vsPrevWeek') : t('summaries.kpi.vsPrevDay');
  const busiest =
    weekly && kpis.busiestDay
      ? {
          label: t('summaries.kpi.busiestDay'),
          value: weekdayName(weekdayOfLocalDate(kpis.busiestDay), lang, 'long'),
          meta: t('summaries.kpi.visitorsOn', { count: kpis.busiestDayEntries ?? 0, value: n(kpis.busiestDayEntries), date: formatLocalDate(kpis.busiestDay, lang, 'month-day') }),
        }
      : {
          label: t('summaries.kpi.peakHour'),
          value: kpis.peakHour === null ? EMPTY : `${formatHour(kpis.peakHour)}–${formatHour((kpis.peakHour + 1) % 24)}`,
          meta: kpis.peakHourEntries === null ? null : t('summaries.kpi.visitors', { count: kpis.peakHourEntries, value: n(kpis.peakHourEntries) }),
        };
  return (
    <div className="summary-kpis">
      <KpiTile
        icon="door"
        label={t('summaries.kpi.entries')}
        value={n(kpis.entries)}
        meta={
          kpis.entriesChangePct !== null ? (
            <>
              <TrendChip changePct={kpis.entriesChangePct} lang={lang} />
              <span>{vsLabel}</span>
            </>
          ) : null
        }
      />
      <KpiTile icon={weekly ? 'calendar' : 'clock'} label={busiest.label} value={busiest.value} meta={busiest.meta} />
      <KpiTile
        icon="users"
        label={t('summaries.kpi.peakOccupancy')}
        value={n(kpis.occupancyPeak)}
        meta={kpis.occupancyPeakPct !== null ? t('summaries.kpi.ofCapacity', { pct: formatPercent(kpis.occupancyPeakPct, lang) }) : null}
      />
      <KpiTile
        icon="queue"
        label={t('summaries.kpi.queueWait')}
        value={formatDuration(kpis.queueWaitSeconds, lang)}
        meta={
          kpis.queueWaitChangePct !== null ? (
            <>
              <TrendChip changePct={kpis.queueWaitChangePct} lowerIsBetter lang={lang} />
              <span>{vsLabel}</span>
            </>
          ) : null
        }
      />
      <KpiTile
        icon="workforce"
        label={t('summaries.kpi.staffCoverage')}
        value={kpis.staffCoveragePct === null ? EMPTY : formatPercent(kpis.staffCoveragePct, lang, 1)}
        meta={kpis.phoneMinutes !== null ? t('summaries.kpi.phoneMinutes', { value: formatNumber(kpis.phoneMinutes, lang, { maximumFractionDigits: 0 }) }) : null}
      />
      <KpiTile
        icon="events"
        label={t('summaries.kpi.events')}
        value={n(kpis.eventsTotal)}
        meta={kpis.eventsOpen !== null ? t('summaries.kpi.eventsOpen', { count: kpis.eventsOpen, value: n(kpis.eventsOpen) }) : null}
      />
    </div>
  );
}

/** Visitors per day of the summarised week (from the analytics API, store-local days). */
function WeeklyTrafficChart({ summary, timezone, busiestDay }: { summary: Summary; timezone: string; busiestDay: string | null }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const range = useMemo(() => localDatesToRange(summary.period_start, summary.period_end, timezone), [summary.period_start, summary.period_end, timezone]);
  const query = useTraffic({ store_ids: [summary.store_id], from: range.from, to: range.to, bucket: '1d' });
  const data = useMemo(
    () =>
      (query.data?.series[0]?.points ?? []).map((p) => {
        const day = toLocalDate(p.ts, timezone);
        return { day, label: weekdayName(weekdayOfLocalDate(day), lang, 'short'), date: formatLocalDate(day, lang, 'month-day'), entries: p.entries };
      }),
    [query.data, timezone, lang],
  );
  if (query.isLoading) return <Skeleton height={180} />;
  if (query.isError) return null;
  return (
    <section className="summary-chart" aria-label={t('summaries.chart.title')}>
      <ChartSection
        legend={
          <h3 className="summaries-section__title">
            <Icon name="chart" size={16} />
            {t('summaries.chart.title')}
          </h3>
        }
        summary={t('summaries.chart.summary')}
        height={190}
        empty={data.every((d) => !d.entries)}
        chart={
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid {...gridProps} />
              <XAxis dataKey="label" {...axisProps} />
              <YAxis {...axisProps} width={44} />
              <Tooltip
                cursor={{ fill: 'var(--surface-3)' }}
                content={(p: RechartsTooltipProps) => {
                  const d = tooltipDatum<(typeof data)[number]>(p.payload);
                  return d && p.active ? <ChartTooltip title={`${d.label}, ${d.date}`} rows={[{ label: t('summaries.chart.visitors'), value: formatNumber(d.entries, lang), color: CHART.primary }]} /> : null;
                }}
              />
              <Bar dataKey="entries" name={t('summaries.chart.visitors')} {...barProps} fill={CHART.primary} />
            </BarChart>
          </ResponsiveContainer>
        }
        table={
          <table className="table table--compact">
            <thead>
              <tr>
                <th>{t('summaries.chart.day')}</th>
                <th className="num">{t('summaries.chart.visitors')}</th>
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.day} className={d.day === busiestDay ? 'is-selected' : undefined}>
                  <td>
                    {d.label}, {d.date}
                  </td>
                  <td className="num">{formatNumber(d.entries, lang)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        }
      />
    </section>
  );
}

/** Plain text for WhatsApp / e-mail. */
function summaryText(summary: Summary, headline: string, lang: Locale, t: (key: string) => string): string {
  const block = (title: string, items: readonly string[]) => (items.length ? [`${title}:`, ...items.map((i) => `• ${i}`), ''] : []);
  return [
    headline,
    formatPeriodRange(summary, lang),
    '',
    ...block(t('summaries.sections.highlights'), summary.highlights),
    ...block(t('summaries.sections.concerns'), summary.concerns),
    ...block(t('summaries.sections.recommendations'), summary.recommendations),
  ]
    .join('\n')
    .trim();
}

export function SummaryCard({
  summary,
  isNew = false,
  storeName,
  timezone,
}: {
  summary: Summary;
  isNew?: boolean;
  storeName?: string | null;
  timezone?: string;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const weekly = summary.period === 'weekly';
  const metricsJson = formatMetrics(summary.metrics);
  const kpis = useMemo(() => summaryKpis(summary.metrics), [summary.metrics]);
  const headline = stripStorePrefix(summary.headline, storeName);
  const hasKpis = kpis.entries !== null;
  return (
    <Card
      as="article"
      className="summary-detail"
      highlight={isNew}
      title={headline}
      subtitle={
        <span className="summaries-meta">
          <Badge tone="outline" icon={weekly ? 'calendar' : 'clock'} size="sm">
            {weekly ? t('summaries.period.weekly') : t('summaries.period.daily')}
          </Badge>
          <span>{formatPeriodRange(summary, lang)}</span>
          {isNew ? (
            <Badge tone="accent" icon="sparkles" size="sm">
              {t('summaries.justGenerated')}
            </Badge>
          ) : null}
        </span>
      }
      actions={
        <div className="summary-detail__actions">
          <AiSourceBadge source={summary.source} model={summary.model} />
          <CopyButton text={summaryText(summary, headline, lang, t)} label={t('summaries.copy')} />
        </div>
      }
      footer={
        <div className="summaries-footer">
          <span>
            {t('summaries.createdAt')} <DateTime value={summary.created_at} storeId={summary.store_id} />
          </span>
          {summary.locale !== lang ? (
            <span className="row gap-1">
              <Icon name="globe" size={13} />
              {summary.locale === 'en' ? t('summaries.writtenInEnglish') : t('summaries.writtenInIndonesian')}
            </span>
          ) : null}
        </div>
      }
    >
      <div className="stack">
        {hasKpis ? <SummaryKpis kpis={kpis} weekly={weekly} lang={lang} /> : null}
        {weekly && timezone ? <WeeklyTrafficChart summary={summary} timezone={timezone} busiestDay={kpis.busiestDay} /> : null}
        <div className="summaries-sections">
          <SummarySection kind="highlights" items={summary.highlights} />
          <SummarySection kind="concerns" items={summary.concerns} />
          <SummarySection kind="recommendations" items={summary.recommendations} />
        </div>
        {metricsJson ? (
          <details className="summaries-metrics">
            <summary>{t('summaries.metrics.title')}</summary>
            <p className="text-xs muted mb-2">{t('summaries.metrics.hint')}</p>
            <pre className="code-block">{metricsJson}</pre>
          </details>
        ) : null}
      </div>
    </Card>
  );
}
