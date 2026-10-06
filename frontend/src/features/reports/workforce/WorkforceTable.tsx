/** Aggregate workforce metrics per row (shift / zone / day) with a totals row. */
import { useTranslation } from 'react-i18next';
import type { WorkforceReport, WorkforceRow } from '@/api/types';
import { useLanguage } from '@/app/language';
import { Meter } from '@/components/ui/Layout';
import { EMPTY, formatDuration, formatNumber, formatPercent } from '@/lib/format';

type Metrics = Omit<WorkforceRow, 'key' | 'label'>;

function CoverageCell({ value, label }: { value: number | null; label: string }) {
  const { lang } = useLanguage();
  if (value === null || !Number.isFinite(value)) return <span className="faint">{EMPTY}</span>;
  return (
    <div className="workforce-meter">
      <Meter value={value} label={label} tone="accent" />
      <span className="workforce-meter__value">{formatPercent(value, lang)}</span>
    </div>
  );
}

function MetricCells({ m, label }: { m: Metrics; label: string }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const minutes = (v: number) => formatNumber(v, lang, { maximumFractionDigits: 1 });
  return (
    <>
      <td>
        <CoverageCell value={m.coverage_pct} label={t('workforce.table.coverageOf', { label })} />
      </td>
      <td className="num">{formatPercent(m.idle_pct, lang, 1)}</td>
      <td className="num">{formatPercent(m.working_pct, lang, 1)}</td>
      <td className="num">{minutes(m.phone_minutes)}</td>
      <td className="num">{minutes(m.outside_zone_minutes)}</td>
      <td className="num">{formatNumber(m.events, lang)}</td>
      <td className="num">{formatDuration(m.employee_seconds, lang)}</td>
    </>
  );
}

export function WorkforceTable({
  report,
  labelOf,
  rowHeader,
}: {
  report: WorkforceReport;
  labelOf: (row: WorkforceRow) => string;
  rowHeader: string;
}) {
  const { t } = useTranslation();
  const totalLabel = t('common.total');
  return (
    <div className="table-wrap">
      <table className="table workforce-table">
        <caption className="sr-only">{t('workforce.table.caption')}</caption>
        <thead>
          <tr>
            <th scope="col">{rowHeader}</th>
            <th scope="col">{t('workforce.table.coverage')}</th>
            <th scope="col" className="num">
              {t('workforce.table.idle')}
            </th>
            <th scope="col" className="num">
              {t('workforce.table.working')}
            </th>
            <th scope="col" className="num">
              {t('workforce.table.phoneMinutes')}
            </th>
            <th scope="col" className="num">
              {t('workforce.table.outsideMinutes')}
            </th>
            <th scope="col" className="num">
              {t('workforce.table.events')}
            </th>
            <th scope="col" className="num">
              {t('workforce.table.observed')}
            </th>
          </tr>
        </thead>
        <tbody>
          {report.rows.map((row) => {
            const label = labelOf(row);
            return (
              <tr key={row.key}>
                <th scope="row">{label}</th>
                <MetricCells m={row} label={label} />
              </tr>
            );
          })}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">{totalLabel}</th>
            <MetricCells m={report.totals} label={totalLabel} />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}
