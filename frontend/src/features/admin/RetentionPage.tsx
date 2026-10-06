/** Retention settings per data type (CV-FR-102); editable with retention.manage, read-only with audit.view. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { usePutRetention, useRetention } from '@/api/admin';
import type { RetentionSettings } from '@/api/types';
import { RETENTION_BOUNDS } from '@/api/types';
import { useLanguage } from '@/app/language';
import { Button } from '@/components/ui/Button';
import { Banner, ErrorState, InlineError, SkeletonBlock } from '@/components/ui/Feedback';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { formatNumber } from '@/lib/format';
import { UnitInputField } from './components/UnitInputField';
import { useOrgPermission } from './components/useOrgPermission';
import { approxDuration, decreasedFields, parseRetentionDraft, PRIVACY_POLICY_DEFAULTS, RETENTION_FIELDS, retentionChanged, retentionIssue, retentionToDraft, type RetentionDraft } from './utils/retention';
import './admin.css';

export default function RetentionPage() {
  const { t } = useTranslation();
  const query = useRetention();
  const canEdit = useOrgPermission()('retention.manage');
  return (
    <>
      <PageHeader title={t('nav.retention')} description={t('admin.retention.description')} />
      {query.isLoading ? (
        <Card>
          <SkeletonBlock lines={6} />
        </Card>
      ) : !query.data ? (
        <Card>
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        </Card>
      ) : (
        <RetentionForm key={JSON.stringify(query.data)} saved={query.data} canEdit={canEdit} />
      )}
    </>
  );
}

function RetentionForm({ saved, canEdit }: { saved: RetentionSettings; canEdit: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const put = usePutRetention();
  const [draft, setDraft] = useState<RetentionDraft>(() => retentionToDraft(saved));
  const [confirm, setConfirm] = useState<RetentionSettings | null>(null);
  const parsed = parseRetentionDraft(draft);
  const dirty = parsed.ok ? retentionChanged(saved, parsed.value) : true;

  const doSave = (value: RetentionSettings) =>
    put.mutate(value, {
      onSuccess: () => {
        setConfirm(null);
        toast.success(t('admin.retention.saved'));
      },
    });

  const save = () => {
    if (!parsed.ok) return;
    if (decreasedFields(saved, parsed.value).length > 0) setConfirm(parsed.value);
    else doSave(parsed.value);
  };

  return (
    <div className="stack">
      {!canEdit ? (
        <Banner tone="neutral" icon="lock">
          {t('admin.retention.readOnly')}
        </Banner>
      ) : null}
      <Card>
        <div className="admin-retention-grid">
          {RETENTION_FIELDS.map((field) => {
            const raw = draft[field];
            const issue = retentionIssue(field, raw);
            const bounds = RETENTION_BOUNDS[field];
            const approx = issue ? null : approxDuration(Number(raw));
            const def = PRIVACY_POLICY_DEFAULTS[field];
            return (
              <UnitInputField
                key={field}
                label={t(`admin.retention.fields.${field}`)}
                unit={t('admin.retention.days')}
                type="number"
                inputMode="numeric"
                min={bounds.min}
                max={bounds.max}
                value={raw}
                disabled={!canEdit}
                onChange={(e) => setDraft((d) => ({ ...d, [field]: e.target.value }))}
                error={issue ? t(`admin.retention.issues.${issue.code}`, { min: issue.min, max: issue.max }) : undefined}
                hint={
                  <>
                    {t(`admin.retention.hints.${field}`)} {t('admin.retention.bounds', { min: formatNumber(bounds.min, lang), max: formatNumber(bounds.max, lang) })}
                    {def !== undefined ? ` ${t('admin.retention.policyDefault', { days: def })}` : ''}
                    {approx ? ` (${t(`admin.retention.approx.${approx.unit}`, { value: formatNumber(approx.value, lang, { maximumFractionDigits: 1 }) })})` : ''}
                  </>
                }
              />
            );
          })}
        </div>
      </Card>
      {canEdit ? (
        <div className="admin-savebar">
          <span className={['admin-savebar__status', dirty && 'admin-savebar__status--dirty'].filter(Boolean).join(' ')}>{dirty ? t('common.unsavedChanges') : t('admin.common.upToDate')}</span>
          <InlineError error={put.error} />
          <Button onClick={() => setDraft(retentionToDraft(saved))} disabled={!dirty || put.isPending}>
            {t('common.reset')}
          </Button>
          <Button variant="primary" icon="save" onClick={save} disabled={!dirty || !parsed.ok} loading={put.isPending}>
            {t('common.saveChanges')}
          </Button>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirm !== null}
        variant="danger"
        title={t('admin.retention.confirmTitle')}
        message={t('admin.retention.confirmBody', {
          fields: confirm ? decreasedFields(saved, confirm).map((f) => t(`admin.retention.fields.${f}`)).join(', ') : '',
        })}
        confirmLabel={t('admin.retention.confirmButton')}
        loading={put.isPending}
        error={put.error}
        onConfirm={() => confirm && doSave(confirm)}
        onCancel={() => setConfirm(null)}
      />
    </div>
  );
}
