/** "Generate now" dialog: period + optional reference date (store-local). */
import { useId, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '@/api/client';
import type { LocalDate } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Field, Input, SegmentedControl } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Modal } from '@/components/ui/Modal';
import { toLocalDate } from '@/lib/time';

export type SummaryPeriod = 'daily' | 'weekly';

export interface GenerateRequest {
  period: SummaryPeriod;
  date?: LocalDate;
}

/** Friendly explanations for the AI-specific failures; anything else shows the API error. */
export function GenerateSummaryError({ error }: { error: unknown }) {
  const { t } = useTranslation();
  if (!error) return null;
  if (isApiError(error) && (error.code === 'llm_unavailable' || error.status === 503)) {
    return (
      <Banner tone="warning" role="alert" title={t('summaries.generate.unavailableTitle')}>
        {t('summaries.generate.unavailableBody')}
      </Banner>
    );
  }
  if (isApiError(error) && error.status === 429) {
    return (
      <Banner tone="warning" role="alert" title={t('summaries.generate.rateLimitedTitle')}>
        {t('summaries.generate.rateLimitedBody')}
      </Banner>
    );
  }
  return <InlineError error={error} />;
}

export interface SummariesGenerateDialogProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (request: GenerateRequest) => void;
  pending: boolean;
  error: unknown;
  /** Store timezone, used for "today". */
  timezone: string;
  geminiEnabled: boolean;
}

export function SummariesGenerateDialog({ open, onClose, onSubmit, pending, error, timezone, geminiEnabled }: SummariesGenerateDialogProps) {
  const { t } = useTranslation();
  const formId = useId();
  const [period, setPeriod] = useState<SummaryPeriod>('daily');
  const [date, setDate] = useState<LocalDate>('');
  const today = toLocalDate(new Date(), timezone);
  const futureDate = date !== '' && date > today;

  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (pending || futureDate) return;
    onSubmit({ period, date: date || undefined });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('summaries.generate.title')}
      description={t('summaries.generate.description')}
      footer={
        <>
          <Button onClick={onClose}>{pending ? t('summaries.generate.closeWhileRunning') : t('common.cancel')}</Button>
          <Button type="submit" form={formId} variant="primary" icon="sparkles" loading={pending} disabled={futureDate}>
            {pending ? t('summaries.generate.running') : t('summaries.generate.submit')}
          </Button>
        </>
      }
    >
      <form id={formId} className="stack" onSubmit={submit} noValidate>
        <div className="field">
          <span className="field__label summaries-period-label" aria-hidden="true">
            {t('summaries.generate.period')}
          </span>
          <SegmentedControl<SummaryPeriod>
            label={t('summaries.generate.period')}
            value={period}
            onChange={setPeriod}
            options={[
              { value: 'daily', label: t('summaries.period.daily') },
              { value: 'weekly', label: t('summaries.period.weekly') },
            ]}
          />
        </div>
        <Field
          label={t('summaries.generate.dateOptional')}
          hint={period === 'weekly' ? t('summaries.generate.dateHintWeekly') : t('summaries.generate.dateHintDaily')}
          error={futureDate ? t('summaries.generate.futureDate') : undefined}
        >
          <Input type="date" value={date} max={today} onChange={(e) => setDate(e.target.value)} />
        </Field>
        {!geminiEnabled ? <Banner tone="info">{t('summaries.geminiOff')}</Banner> : null}
        <p className="text-xs muted row gap-1" style={{ alignItems: 'flex-start' }}>
          <Icon name="shield" size={13} style={{ marginTop: 2, flexShrink: 0 }} />
          <span>{t('summaries.privacy.short')}</span>
        </p>
        <GenerateSummaryError error={error} />
      </form>
    </Modal>
  );
}
