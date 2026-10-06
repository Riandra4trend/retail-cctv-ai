/** Stacked horizontal bars: observed employee time per activity state for each report row. */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Bar, BarChart, BarStack, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { ActivityState, WorkforceRow } from '@/api/types';
import { useLanguage } from '@/app/language';
import { axisProps, ChartSection, ChartTooltip, gridProps, type RechartsTooltipProps } from '@/components/charts';
import { Legend } from '@/components/ui/Layout';
import { formatDuration, formatPercent } from '@/lib/format';
import { useMediaQuery } from '@/lib/hooks';
import { STATE_COLORS } from '@/lib/palette';
import { durationTicks, tooltipDatum } from '../customer/reportUtils';
import { buildStateStack, type StateStackDatum } from './stateStack';

const truncate = (s: string, max: number) => (s.length > max ? `${s.slice(0, Math.max(1, max - 1))}…` : s);

function StackTooltip({ active, payload, states }: RechartsTooltipProps & { states: ActivityState[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  if (!active) return null;
  const d = tooltipDatum<StateStackDatum>(payload);
  if (!d) return null;
  const rows = states
    .filter((s) => (d[s] ?? 0) > 0)
    .map((s) => {
      const v = d[s] ?? 0;
      return {
        label: t(`enums.activityState.${s}`),
        value: `${formatDuration(v, lang)} · ${formatPercent(d.total > 0 ? (v / d.total) * 100 : null, lang)}`,
        color: STATE_COLORS[s],
      };
    });
  return <ChartTooltip title={d.label} rows={[...rows, { label: t('workforce.chart.observed'), value: formatDuration(d.total, lang) }]} />;
}

export function StateStackChart({
  rows,
  labelOf,
  rowHeader,
}: {
  rows: readonly WorkforceRow[];
  labelOf: (row: WorkforceRow) => string;
  /** Header of the label column in the table view (shift / zone / day). */
  rowHeader: string;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const narrow = useMediaQuery('(max-width: 640px)');
  const { states, data } = useMemo(() => buildStateStack(rows, labelOf), [rows, labelOf]);

  const maxTotal = data.reduce((m, d) => Math.max(m, d.total), 0);
  const sumTotal = data.reduce((m, d) => m + d.total, 0);
  const ticks = durationTicks(maxTotal);
  const longest = data.reduce((m, d) => Math.max(m, d.label.length), 0);
  const axisWidth = Math.min(narrow ? 104 : 180, Math.max(56, longest * 7 + 14));
  const maxChars = Math.max(4, Math.floor((axisWidth - 14) / 7));
  const height = Math.max(180, data.length * 40 + 48);

  const legend = <Legend items={states.map((s) => ({ label: t(`enums.activityState.${s}`), color: STATE_COLORS[s] }))} />;

  const chart = (
    <ResponsiveContainer width="100%" height="100%" minWidth={0}>
      <BarChart data={data} layout="vertical" margin={{ top: 4, right: 16, bottom: 4, left: 4 }} barCategoryGap="22%">
        <CartesianGrid {...gridProps} horizontal={false} vertical />
        <XAxis
          type="number"
          {...axisProps}
          domain={[0, ticks[ticks.length - 1] ?? 0]}
          ticks={ticks}
          tickFormatter={(v: number) => formatDuration(v, lang)}
        />
        <YAxis
          type="category"
          dataKey="label"
          {...axisProps}
          width={axisWidth}
          interval={0}
          tickFormatter={(v: string) => truncate(String(v), maxChars)}
        />
        <Tooltip cursor={{ fill: 'var(--surface-3)' }} content={(p) => <StackTooltip active={p.active} payload={p.payload} states={states} />} />
        <BarStack stackId="states" radius={[0, 4, 4, 0]}>
          {states.map((s) => (
            <Bar key={s} dataKey={s} name={t(`enums.activityState.${s}`)} fill={STATE_COLORS[s]} maxBarSize={20} isAnimationActive={false} />
          ))}
        </BarStack>
      </BarChart>
    </ResponsiveContainer>
  );

  const table = (
    <table className="table table--compact">
      <thead>
        <tr>
          <th scope="col">{rowHeader}</th>
          {states.map((s) => (
            <th key={s} scope="col" className="num">
              {t(`enums.activityState.${s}`)}
            </th>
          ))}
          <th scope="col" className="num">
            {t('workforce.chart.observed')}
          </th>
        </tr>
      </thead>
      <tbody>
        {data.map((d) => (
          <tr key={d.key}>
            <th scope="row">{d.label}</th>
            {states.map((s) => (
              <td key={s} className="num">
                {formatDuration(d[s] ?? 0, lang)}
              </td>
            ))}
            <td className="num">{formatDuration(d.total, lang)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );

  return (
    <ChartSection
      summary={t('workforce.chart.summary', { count: data.length, total: formatDuration(sumTotal, lang) })}
      height={height}
      legend={legend}
      chart={chart}
      table={table}
      empty={data.length === 0 || maxTotal <= 0}
      emptyText={t('workforce.chart.empty')}
    />
  );
}
