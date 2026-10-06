/**
 * Daily and weekly narrative summaries written by Gemini from aggregated metrics (CV-FR-95),
 * with a template fallback. Users with `reports.customer` can generate one on demand.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useGenerateSummary, useSummaries } from '@/api/reports';
import type { Summary, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { Button } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { SegmentedControl } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { useToast } from '@/components/ui/Toast';
import { errorMessage, errorTitle } from '@/lib/errors';
import { weekdayName } from '@/lib/format';
import { useLatest } from '@/lib/hooks';
import { SummaryCard } from './summariesCard';
import { SummariesGenerateDialog, type GenerateRequest } from './summariesGenerateDialog';
import { addGenerated, mergeSummaries, type SummaryPeriodFilter } from './summariesUtils';
import './summaries.css';

const LIMIT = 30;

function SummariesView({ storeId, timezone }: { storeId: UUID; timezone: string }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { can, me } = useMe();
  const toast = useToast();
  const settings = me.org.settings;
  const geminiEnabled = settings?.gemini_enabled ?? true;
  const canGenerate = can('reports.customer', storeId);

  const [period, setPeriod] = useState<SummaryPeriodFilter>('all');
  const [generated, setGenerated] = useState<Summary[]>([]);
  const [dialogOpen, setDialogOpen] = useState(false);
  const dialogOpenRef = useLatest(dialogOpen);

  const query = useSummaries({ store_id: storeId, period: period === 'all' ? null : period, limit: LIMIT });
  const generate = useGenerateSummary();

  const list = useMemo(() => mergeSummaries(query.data ?? [], generated, period, storeId), [query.data, generated, period, storeId]);
  const newIds = useMemo(() => new Set(generated.map((s) => s.id)), [generated]);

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
          if (period !== 'all' && period !== summary.period) setPeriod('all');
          setDialogOpen(false);
          toast.success(t('summaries.generate.success'), summary.headline);
        },
        onError: (err) => {
          // The dialog explains the error; if it was closed meanwhile, use a toast.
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

  let content;
  if (query.isLoading) {
    content = (
      <div className="stack">
        {[0, 1].map((i) => (
          <Card key={i}>
            <SkeletonBlock lines={5} />
          </Card>
        ))}
      </div>
    );
  } else if (query.isError && query.data === undefined) {
    content = (
      <Card>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Card>
    );
  } else if (list.length === 0) {
    content = (
      <Card>
        <EmptyState
          icon="summary"
          title={period === 'all' ? t('summaries.empty.title') : t('summaries.empty.filteredTitle')}
          description={canGenerate ? t('summaries.empty.bodyGenerate') : t('summaries.empty.body')}
          action={generateButton}
        />
      </Card>
    );
  } else {
    content = (
      <div className="stack" aria-busy={query.isFetching || undefined}>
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
        {list.map((s) => (
          <SummaryCard key={s.id} summary={s} isNew={newIds.has(s.id)} />
        ))}
        {(query.data?.length ?? 0) >= LIMIT ? <p className="text-xs faint text-center">{t('summaries.limitNote', { count: LIMIT })}</p> : null}
      </div>
    );
  }

  return (
    <div className="stack">
      <PageHeader title={t('nav.summaries')} description={t('summaries.description')} actions={generateButton} />

      <Banner tone="info" icon="shield" title={t('summaries.privacy.title')}>
        {t('summaries.privacy.body')} {geminiEnabled ? null : t('summaries.geminiOff')}
      </Banner>

      <div className="row-between">
        <SegmentedControl<SummaryPeriodFilter>
          label={t('summaries.filter.label')}
          value={period}
          onChange={setPeriod}
          options={[
            { value: 'all', label: t('summaries.filter.all') },
            { value: 'daily', label: t('summaries.period.daily') },
            { value: 'weekly', label: t('summaries.period.weekly') },
          ]}
        />
        {scheduleTime && weeklyDay ? (
          <span className="text-xs muted">{t('summaries.schedule', { time: scheduleTime, day: weeklyDay })}</span>
        ) : null}
      </div>

      {content}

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
  const { storeId, timezone } = useStoreContext();
  if (!storeId) {
    return (
      <div className="stack">
        <PageHeader title={t('nav.summaries')} description={t('summaries.description')} />
        <EmptyState icon="store" title={t('summaries.noStore.title')} description={t('summaries.noStore.body')} />
      </div>
    );
  }
  // Keyed by store so the filter, dialog and "just generated" list reset when the store changes.
  return <SummariesView key={storeId} storeId={storeId} timezone={timezone} />;
}
