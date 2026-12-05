/**
 * Daily and weekly narrative summaries written by Gemini from aggregated metrics (CV-FR-95),
 * with a template fallback. Users with `reports.customer` can generate one on demand.
 *
 * Layout: a list of summaries next to the selected one on wide screens; on narrow screens the
 * list collapses into a previous / pick / next navigator above the summary.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useGenerateSummary, useSummaries } from '@/api/reports';
import type { Summary, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { SegmentedControl, Select } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { useToast } from '@/components/ui/Toast';
import { errorMessage, errorTitle } from '@/lib/errors';
import { formatNumber, weekdayName } from '@/lib/format';
import { useLatest } from '@/lib/hooks';
import { SummaryCard, TrendChip } from './summariesCard';
import { SummariesGenerateDialog, type GenerateRequest } from './summariesGenerateDialog';
import { addGenerated, formatPeriodShort, mergeSummaries, summaryKpis, type SummaryPeriodFilter } from './summariesUtils';
import './summaries.css';

const LIMIT = 30;

function SummaryListItem({ summary, selected, isNew, showPeriod, onSelect }: { summary: Summary; selected: boolean; isNew: boolean; showPeriod: boolean; onSelect: () => void }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const kpis = summaryKpis(summary.metrics);
  return (
    <button type="button" className={['summaries-list__item', selected && 'is-selected'].filter(Boolean).join(' ')} aria-current={selected || undefined} onClick={onSelect}>
      <span className="summaries-list__date">
        {formatPeriodShort(summary, lang)}
        {isNew ? <span className="summaries-list__new">{t('summaries.justGenerated')}</span> : null}
      </span>
      <span className="summaries-list__meta">
        {showPeriod ? <span>{summary.period === 'weekly' ? t('summaries.period.weekly') : t('summaries.period.daily')} ·</span> : null}
        {kpis.entries !== null ? <span>{t('summaries.kpi.visitors', { count: kpis.entries, value: formatNumber(kpis.entries, lang) })}</span> : null}
        <TrendChip changePct={kpis.entriesChangePct} lang={lang} />
      </span>
    </button>
  );
}

/** Narrow screens: older / pick / newer. The list is newest first. */
function SummaryNavigator({ list, index, onSelect, showPeriod }: { list: Summary[]; index: number; onSelect: (id: UUID) => void; showPeriod: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const older = list[index + 1];
  const newer = list[index - 1];
  return (
    <div className="summaries-nav">
      <IconButton icon="chevronLeft" label={t('summaries.nav.older')} variant="secondary" disabled={!older} onClick={() => older && onSelect(older.id)} />
      <Select aria-label={t('summaries.nav.pick')} value={list[index]?.id} onChange={(e) => onSelect(e.target.value)}>
        {list.map((s) => (
          <option key={s.id} value={s.id}>
            {showPeriod ? `${s.period === 'weekly' ? t('summaries.period.weekly') : t('summaries.period.daily')} · ` : ''}
            {formatPeriodShort(s, lang)}
          </option>
        ))}
      </Select>
      <IconButton icon="chevronRight" label={t('summaries.nav.newer')} variant="secondary" disabled={!newer} onClick={() => newer && onSelect(newer.id)} />
    </div>
  );
}

function SummariesView({ storeId, timezone, storeName }: { storeId: UUID; timezone: string; storeName: string | null }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { can, me } = useMe();
  const toast = useToast();
  const settings = me.org.settings;
  const geminiEnabled = settings?.gemini_enabled ?? true;
  const canGenerate = can('reports.customer', storeId);

  const [period, setPeriod] = useState<SummaryPeriodFilter>('weekly');
  const [selectedId, setSelectedId] = useState<UUID | null>(null);
  const [generated, setGenerated] = useState<Summary[]>([]);
  const [dialogOpen, setDialogOpen] = useState(false);
  const dialogOpenRef = useLatest(dialogOpen);

  const query = useSummaries({ store_id: storeId, period: period === 'all' ? null : period, limit: LIMIT });
  const generate = useGenerateSummary();

  const list = useMemo(() => mergeSummaries(query.data ?? [], generated, period, storeId), [query.data, generated, period, storeId]);
  const newIds = useMemo(() => new Set(generated.map((s) => s.id)), [generated]);
  const index = Math.max(0, selectedId ? list.findIndex((s) => s.id === selectedId) : 0);
  const selected = list[index];

  const changePeriod = (next: SummaryPeriodFilter) => {
    setPeriod(next);
    setSelectedId(null);
  };

  const openDialog = () => {
    if (!generate.isPending) generate.reset();
    setDialogOpen(true);
  };

  const submit = (request: GenerateRequest) => {
    generate.mutate(
      { store_id: storeId, period: request.period, date: request.date, locale: lang },
      {
        onSuccess: (summary) => {
          setGenerated((prev) => addGenerated(prev, summary));
          if (period !== 'all' && period !== summary.period) setPeriod(summary.period);
          setSelectedId(summary.id);
          setDialogOpen(false);
          toast.success(t('summaries.generate.success'), summary.headline);
        },
        onError: (err) => {
          // The dialog explains the error; if it was closed (or never opened), use a toast.
          if (!dialogOpenRef.current) toast.error(errorTitle(err, t), errorMessage(err, t));
        },
      },
    );
  };

  const scheduleTime = settings?.summary_local_time ? settings.summary_local_time.slice(0, 5) : null;
  const weeklyDay = typeof settings?.weekly_summary_day === 'number' ? weekdayName(settings.weekly_summary_day, lang, 'long') : null;

  const generateButton = canGenerate ? (
    <Button variant="primary" icon="sparkles" onClick={openDialog} loading={generate.isPending}>
      {generate.isPending ? t('summaries.generate.running') : t('summaries.generate.button')}
    </Button>
  ) : null;

  const quickGenerate = (p: 'daily' | 'weekly') => submit({ period: p });

  let content;
  if (query.isLoading) {
    content = (
      <div className="summaries-layout">
        <Card className="summaries-list-card">
          <SkeletonBlock lines={6} height={36} />
        </Card>
        <Card>
          <SkeletonBlock lines={8} />
        </Card>
      </div>
    );
  } else if (query.isError && query.data === undefined) {
    content = (
      <Card>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Card>
    );
  } else if (list.length === 0 || !selected) {
    const emptyPeriod = period === 'all' ? 'weekly' : period;
    content = (
      <Card>
        <EmptyState
          icon="summary"
          title={period === 'weekly' ? t('summaries.empty.weeklyTitle') : period === 'daily' ? t('summaries.empty.dailyTitle') : t('summaries.empty.title')}
          description={canGenerate ? (period === 'weekly' ? t('summaries.empty.weeklyBody') : t('summaries.empty.bodyGenerate')) : t('summaries.empty.body')}
          action={
            canGenerate ? (
              <div className="row-wrap" style={{ justifyContent: 'center' }}>
                <Button variant="primary" icon="sparkles" loading={generate.isPending} onClick={() => quickGenerate(emptyPeriod)}>
                  {emptyPeriod === 'weekly' ? t('summaries.empty.generateLastWeek') : t('summaries.empty.generateYesterday')}
                </Button>
                {period === 'weekly' ? (
                  <Button variant="ghost" onClick={() => changePeriod('daily')}>
                    {t('summaries.empty.seeDaily')}
                  </Button>
                ) : null}
              </div>
            ) : null
          }
        />
      </Card>
    );
  } else {
    const showPeriod = period === 'all';
    content = (
      <div className="summaries-layout" aria-busy={query.isFetching || undefined}>
        <Card flush className="summaries-list-card" title={t('summaries.list.title', { count: list.length })}>
          <nav className="summaries-list" aria-label={t('summaries.list.label')}>
            {list.map((s) => (
              <SummaryListItem key={s.id} summary={s} selected={s.id === selected.id} isNew={newIds.has(s.id)} showPeriod={showPeriod} onSelect={() => setSelectedId(s.id)} />
            ))}
          </nav>
          {(query.data?.length ?? 0) >= LIMIT ? <p className="text-xs faint summaries-list__note">{t('summaries.limitNote', { count: LIMIT })}</p> : null}
        </Card>
        <div className="stack summaries-main">
          {query.isError ? (
            <Banner
              tone="warning"
              role="alert"
              title={t('summaries.stale')}
              action={
                <Button size="sm" icon="refresh" onClick={() => void query.refetch()}>
                  {t('common.retry')}
                </Button>
              }
            >
              {errorMessage(query.error, t)}
            </Banner>
          ) : null}
          <SummaryNavigator list={list} index={index} onSelect={setSelectedId} showPeriod={showPeriod} />
          <SummaryCard summary={selected} isNew={newIds.has(selected.id)} storeName={storeName} timezone={timezone} />
        </div>
      </div>
    );
  }

  return (
    <div className="stack">
      <PageHeader title={t('nav.summaries')} description={t('summaries.description')} actions={generateButton} />

      <div className="summaries-toolbar">
        <SegmentedControl<SummaryPeriodFilter>
          label={t('summaries.filter.label')}
          value={period}
          onChange={changePeriod}
          options={[
            { value: 'weekly', label: t('summaries.period.weekly') },
            { value: 'daily', label: t('summaries.period.daily') },
            { value: 'all', label: t('summaries.filter.all') },
          ]}
        />
        {scheduleTime && weeklyDay ? (
          <span className="text-xs muted row gap-1">
            <Icon name="clock" size={13} />
            {t('summaries.schedule', { time: scheduleTime, day: weeklyDay })}
          </span>
        ) : null}
      </div>

      {content}

      <p className="summaries-privacy text-xs muted">
        <Icon name="shield" size={13} />
        <span>
          {t('summaries.privacy.body')} {geminiEnabled ? null : t('summaries.geminiOff')}
        </span>
      </p>

      {canGenerate ? (
        <SummariesGenerateDialog
          open={dialogOpen}
          onClose={() => setDialogOpen(false)}
          onSubmit={submit}
          pending={generate.isPending}
          error={generate.error}
          timezone={timezone}
          geminiEnabled={geminiEnabled}
        />
      ) : null}
    </div>
  );
}

export default function SummariesPage() {
  const { t } = useTranslation();
  const { storeId, store, timezone } = useStoreContext();
  if (!storeId) {
    return (
      <div className="stack">
        <PageHeader title={t('nav.summaries')} description={t('summaries.description')} />
        <EmptyState icon="store" title={t('summaries.noStore.title')} description={t('summaries.noStore.body')} />
      </div>
    );
  }
  // Keyed by store so the filter, selection, dialog and "just generated" list reset when the store changes.
  return <SummariesView key={storeId} storeId={storeId} timezone={timezone} storeName={store?.name ?? null} />;
}
