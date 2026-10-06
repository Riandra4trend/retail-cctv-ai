/**
 * Pilot KPIs vs the PRD goals: alert precision ≥ 85 %, p95 alert latency ≤ 10 s, daily entry
 * count within ±5 % of manual counts (with the manual-count entry form) and queue wait −15 %.
 */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useKpis, useManualCounts, useUpsertManualCount } from '@/api/analytics';
import type { PilotKpis } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateRangePicker } from '@/components/DateRangePicker';
import { TimezoneNote } from '@/components/misc';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError, SkeletonBlock, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { useToast } from '@/components/ui/Toast';
import { EMPTY, formatLatency, formatLocalDate, formatNumber, formatRatio, formatSignedPercent } from '@/lib/format';
import { toLocalDate } from '@/lib/time';
import { useReportRange } from './customer/reportUtils';
import { evaluateKpis, goalTally, KPI_GOALS, KPI_KEYS, reviewRate, type GoalStatus, type KpiKey } from './kpisGoals';

const STATUS_BADGE: Record<GoalStatus, { tone: 'success' | 'critical' | 'neutral'; icon: string }> = {
  met: { tone: 'success', icon: 'checkCircle' },
  not_met: { tone: 'critical', icon: 'xCircle' },
  no_data: { tone: 'neutral', icon: 'minus' },
};

export default function PilotKpisPage() {
  const { t } = useTranslation();
  const { storeId, timezone } = useStoreContext();
  const { can } = useMe();
  const [range, setRange] = useReportRange(timezone, 'last_30d');
  const kpis = useKpis({ store_id: storeId, from: range.from, to: range.to });

  const header = (
    <PageHeader
      title={t('nav.kpis')}
      description={t('kpis.description')}
      actions={<TimezoneNote timeZone={timezone} />}
    />
  );
  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('kpis.noStore')} />
      </>
    );
  }

  return (
    <>
      {header}
      <div className="stack">
        <div className="toolbar">
          <DateRangePicker value={range} onChange={setRange} timeZone={timezone} />
        </div>
        {kpis.isLoading ? (
          <div className="grid-4">
            {KPI_KEYS.map((k) => (
              <div key={k} className="card" style={{ padding: 20 }}>
                <SkeletonBlock lines={3} />
              </div>
            ))}
          </div>
        ) : !kpis.data ? (
          <Card>
            <ErrorState error={kpis.error} onRetry={() => void kpis.refetch()} />
          </Card>
        ) : (
          <KpiCards kpis={kpis.data} />
        )}
        {can('reports.customer', storeId) || can('events.manage', storeId) ? <ManualCounts storeId={storeId} canEdit={can('events.manage', storeId)} timezone={timezone} /> : null}
      </div>
    </>
  );
}

function KpiCards({ kpis }: { kpis: PilotKpis }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const statuses = evaluateKpis(kpis);
  const tally = goalTally(statuses);
  const value = (key: KpiKey): string => {
    switch (key) {
      case 'alert_precision':
        return formatRatio(kpis.alert_precision, lang, 1);
      case 'alert_latency_p95_ms':
        return formatLatency(kpis.alert_latency_p95_ms, lang);
      case 'entry_count_error_pct':
        return formatSignedPercent(kpis.entry_count_error_pct, lang, 1);
      default:
        return formatSignedPercent(kpis.queue_wait_change_pct, lang, 1);
    }
  };
  const goal = (key: KpiKey): string => {
    switch (key) {
      case 'alert_precision':
        return t('kpis.goals.alert_precision', { value: formatRatio(KPI_GOALS.alert_precision, lang) });
      case 'alert_latency_p95_ms':
        return t('kpis.goals.alert_latency_p95_ms', { value: formatLatency(KPI_GOALS.alert_latency_p95_ms, lang) });
      case 'entry_count_error_pct':
        return t('kpis.goals.entry_count_error_pct', { value: formatNumber(KPI_GOALS.entry_count_error_pct, lang) });
      default:
        return t('kpis.goals.queue_wait_change_pct', { value: formatNumber(Math.abs(KPI_GOALS.queue_wait_change_pct), lang) });
    }
  };
  const review = reviewRate(kpis.events_total, kpis.events_reviewed);
  return (
    <div className="stack">
      <p className="text-sm" aria-live="polite">
        <strong>{t('kpis.tally', { met: tally.met, withData: tally.withData, total: tally.total })}</strong>
      </p>
      <div className="grid-4">
        {KPI_KEYS.map((key) => {
          const status = statuses[key];
          const badge = STATUS_BADGE[status];
          return (
            <section key={key} className="card" aria-labelledby={`kpi-${key}`}>
              <div className="kpi">
                <div className="kpi__label" id={`kpi-${key}`}>
                  {t(`kpis.names.${key}`)}
                </div>
                <div className="kpi__value">{value(key)}</div>
                <div className="row-wrap">
                  <Badge tone={badge.tone} icon={badge.icon}>
                    {t(`kpis.status.${status}`)}
                  </Badge>
                  <span className="text-xs muted">{goal(key)}</span>
                </div>
                <p className="kpi__meta">{t(`kpis.explain.${key}`)}</p>
              </div>
            </section>
          );
        })}
      </div>
      <Card>
        <div className="row-wrap text-sm">
          <span>{t('kpis.events', { total: formatNumber(kpis.events_total, lang), reviewed: formatNumber(kpis.events_reviewed, lang) })}</span>
          <span className="muted">{review === null ? EMPTY : t('kpis.reviewRate', { rate: formatRatio(review, lang) })}</span>
        </div>
      </Card>
    </div>
  );
}

function ManualCounts({ storeId, canEdit, timezone }: { storeId: string; canEdit: boolean; timezone: string }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const counts = useManualCounts(storeId);
  const upsert = useUpsertManualCount();
  const today = toLocalDate(new Date(), timezone);
  const [date, setDate] = useState(today);
  const [entries, setEntries] = useState('');
  const [note, setNote] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const entriesValue = Number(entries);
  const entriesInvalid = entries.trim() === '' || !Number.isInteger(entriesValue) || entriesValue < 0;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (entriesInvalid || !date || date > today) return;
    upsert.mutate(
      { storeId, body: { date, entries: entriesValue, note: note.trim() || undefined } },
      {
        onSuccess: (saved) => {
          toast.success(t('kpis.manual.saved', { date: formatLocalDate(saved.date, lang) }));
          setEntries('');
          setNote('');
          setSubmitted(false);
        },
      },
    );
  };

  const rows = [...(counts.data ?? [])].sort((a, b) => b.date.localeCompare(a.date));

  return (
    <div className="split">
      <Card title={t('kpis.manual.title')} subtitle={t('kpis.manual.subtitle')} flush>
        {counts.isLoading ? (
          <SkeletonTable rows={4} columns={4} />
        ) : counts.isError && !counts.data ? (
          <ErrorState error={counts.error} onRetry={() => void counts.refetch()} compact />
        ) : rows.length === 0 ? (
          <EmptyState compact icon="calendar" title={t('kpis.manual.empty')} />
        ) : (
          <div className="table-wrap">
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>{t('common.date')}</th>
                  <th className="num">{t('kpis.manual.manual')}</th>
                  <th className="num">{t('kpis.manual.automatic')}</th>
                  <th className="num">{t('kpis.manual.error')}</th>
                  <th>{t('kpis.manual.note')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const off = r.error_pct !== null && Math.abs(r.error_pct) > KPI_GOALS.entry_count_error_pct;
                  return (
                    <tr key={r.id} className={off ? 'is-highlight' : undefined}>
                      <td className="nowrap">{formatLocalDate(r.date, lang)}</td>
                      <td className="num">{formatNumber(r.entries, lang)}</td>
                      <td className="num">{formatNumber(r.auto_entries, lang)}</td>
                      <td className="num">
                        {formatSignedPercent(r.error_pct, lang, 1)}
                        {off ? (
                          <Badge tone="critical" size="sm" icon="alert" className="ml-auto">
                            {t('kpis.manual.outside')}
                          </Badge>
                        ) : null}
                      </td>
                      <td className="text-sm">{r.note ?? ''}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {canEdit ? (
        <Card title={t('kpis.manual.formTitle')}>
          <form className="stack" onSubmit={submit} noValidate>
            <Field label={t('common.date')} required error={submitted && (!date || date > today) ? t('kpis.manual.dateInvalid') : undefined}>
              <Input type="date" value={date} max={today} onChange={(e) => setDate(e.target.value)} />
            </Field>
            <Field label={t('kpis.manual.entriesLabel')} hint={t('kpis.manual.entriesHint')} required error={submitted && entriesInvalid ? t('kpis.manual.entriesInvalid') : undefined}>
              <Input type="number" inputMode="numeric" min={0} value={entries} onChange={(e) => setEntries(e.target.value)} />
            </Field>
            <Field label={t('kpis.manual.note')}>
              <Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder={t('kpis.manual.notePlaceholder')} />
            </Field>
            <InlineError error={upsert.error} />
            <Button type="submit" variant="primary" icon="save" loading={upsert.isPending}>
              {t('kpis.manual.save')}
            </Button>
          </form>
        </Card>
      ) : null}
    </div>
  );
}
