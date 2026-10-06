/** Entries by store as horizontal bars, with a table view (CV-FR-94). */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { ComparisonRow } from '@/api/types';
import { useLanguage } from '@/app/language';
import { axisProps, ChartSection, ChartTooltip, gridProps, horizontalBarProps, type RechartsTooltipProps } from '@/components/charts';
import { formatCompact, formatNumber, formatSignedPercent } from '@/lib/format';
import { useMediaQuery } from '@/lib/hooks';
import { CHART } from '@/lib/palette';

interface Datum {
  id: string;
  name: string;
  entries: number;
  change: number | null;
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, Math.max(1, max - 1))}…` : text;
}

function EntriesTooltip({ active, payload }: RechartsTooltipProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const datum = active ? (payload?.[0]?.payload as Datum | undefined) : undefined;
  if (!datum) return null;
  return (
    <ChartTooltip
      title={datum.name}
      rows={[
        { label: t('comparison.columns.entries'), value: formatNumber(datum.entries, lang), color: CHART.primary },
        { label: t('comparison.columns.change'), value: formatSignedPercent(datum.change, lang) },
      ]}
    />
  );
}

export function ComparisonEntriesChart({ rows }: { rows: readonly ComparisonRow[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const narrow = useMediaQuery('(max-width: 640px)');

  const data = useMemo<Datum[]>(
    () =>
      [...rows]
        .sort((a, b) => b.entries - a.entries || a.rank - b.rank)
        .map((r) => ({ id: r.store_id, name: r.store_name, entries: r.entries, change: r.entries_change_pct })),
    [rows],
  );

  const maxChars = narrow ? 14 : 26;
  const longest = data.reduce((m, d) => Math.max(m, Math.min(d.name.length, maxChars)), 0);
  const yAxisWidth = Math.min(narrow ? 112 : 200, Math.max(64, longest * 7 + 16));
  const height = Math.max(150, data.length * 30 + 44);
  const top = data[0];
  const summary = top
    ? t('comparison.chart.summary', { count: data.length, store: top.name, entries: formatNumber(top.entries, lang) })
    : t('comparison.chart.title');

  return (
    <ChartSection
      summary={summary}
      height={height}
      empty={data.length === 0}
      emptyText={t('comparison.empty.title')}
      chart={
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} layout="vertical" margin={{ top: 4, right: 16, bottom: 4, left: 4 }}>
            <CartesianGrid {...gridProps} horizontal={false} vertical />
            <XAxis type="number" {...axisProps} allowDecimals={false} tickFormatter={(v: number) => formatCompact(v, lang)} />
            <YAxis
              type="category"
              dataKey="name"
              {...axisProps}
              width={yAxisWidth}
              interval={0}
              tickFormatter={(v: string) => truncate(String(v), maxChars)}
            />
            <Tooltip cursor={{ fill: 'var(--surface-3)' }} content={(p) => <EntriesTooltip active={p.active} payload={p.payload} />} />
            <Bar dataKey="entries" name={t('comparison.columns.entries')} fill={CHART.primary} {...horizontalBarProps} />
          </BarChart>
        </ResponsiveContainer>
      }
      table={
        <table className="table table--compact">
          <caption className="sr-only">{summary}</caption>
          <thead>
            <tr>
              <th scope="col">{t('comparison.columns.store')}</th>
              <th scope="col" className="num">
                {t('comparison.columns.entries')}
              </th>
              <th scope="col" className="num">
                {t('comparison.columns.change')}
              </th>
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.id}>
                <td>{d.name}</td>
                <td className="num">{formatNumber(d.entries, lang)}</td>
                <td className="num">{formatSignedPercent(d.change, lang)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      }
    />
  );
}
