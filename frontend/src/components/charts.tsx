/**
 * Chart helpers for Recharts: theme-aware axis/grid props, a tooltip renderer, and a section
 * wrapper with a "table view" toggle so no information depends on the chart alone.
 */
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CHART } from '@/lib/palette';
import { Button } from './ui/Button';

/** Spread into <XAxis>/<YAxis>. */
export const axisProps = {
  stroke: CHART.axis,
  tick: { fill: CHART.text, fontSize: 12 },
  tickLine: false,
  axisLine: { stroke: CHART.axis },
} as const;

/** Spread into <CartesianGrid>. */
export const gridProps = {
  stroke: CHART.grid,
  strokeDasharray: undefined,
  vertical: false,
} as const;

/** Bar mark spec: ≤ 24px thick with 4px rounded data end. */
export const barProps = {
  maxBarSize: 24,
  radius: [4, 4, 0, 0] as [number, number, number, number],
} as const;

export const horizontalBarProps = {
  maxBarSize: 20,
  radius: [0, 4, 4, 0] as [number, number, number, number],
} as const;

export interface TooltipRow {
  label: ReactNode;
  value: ReactNode;
  color?: string;
}

/** Tooltip body; use inside `<Tooltip content={(p) => <ChartTooltip ... />} />`. */
export function ChartTooltip({ title, rows }: { title?: ReactNode; rows: TooltipRow[] }) {
  if (rows.length === 0) return null;
  return (
    <div className="chart-tooltip">
      {title ? <div className="chart-tooltip__title">{title}</div> : null}
      {rows.map((r, i) => (
        <div key={i} className="chart-tooltip__row">
          <span>
            {r.color ? <span className="legend__swatch" style={{ background: r.color }} aria-hidden="true" /> : null}
            {r.label}
          </span>
          <span className="chart-tooltip__value">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** Minimal shape of the props Recharts passes to a custom tooltip `content`. */
export interface RechartsTooltipProps {
  active?: boolean;
  label?: string | number;
  payload?: ReadonlyArray<{ name?: string | number; value?: unknown; color?: string; dataKey?: unknown; payload?: unknown }>;
}

export interface ChartSectionProps {
  /** Accessible summary of what the chart shows. */
  summary: string;
  height?: number;
  chart: ReactNode;
  table: ReactNode;
  legend?: ReactNode;
  empty?: boolean;
  emptyText?: ReactNode;
}

/** Chart with legend and a toggle to show the same data as a table. */
export function ChartSection({ summary, height = 260, chart, table, legend, empty, emptyText }: ChartSectionProps) {
  const { t } = useTranslation();
  const [asTable, setAsTable] = useState(false);
  if (empty) {
    return (
      <div className="state state--compact">
        <div className="state__body">{emptyText ?? t('common.noResults')}</div>
      </div>
    );
  }
  return (
    <div className="stack-sm">
      <div className="row-between">
        <div className="grow">{legend}</div>
        <Button variant="ghost" size="sm" icon={asTable ? 'chart' : 'audit'} aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
          {asTable ? t('charts.showChart') : t('charts.showTable')}
        </Button>
      </div>
      {asTable ? (
        <div className="table-wrap chart-table-wrap">{table}</div>
      ) : (
        <figure className="chart-box" style={{ height, margin: 0 }} aria-label={summary} role="img">
          {chart}
        </figure>
      )}
    </div>
  );
}
