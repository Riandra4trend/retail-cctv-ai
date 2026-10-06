/** Organization settings (org.manage): name, language, timezone, HR policy, staff roles, Gemini, summaries. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useOrg, useUpdateOrg } from '@/api/org';
import type { Locale, Organization } from '@/api/types';
import { useLanguage } from '@/app/language';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, ErrorState, InlineError, SkeletonBlock } from '@/components/ui/Feedback';
import { Field, Input, Select, Switch } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { weekdayName } from '@/lib/format';
import { RoleChipsEditor } from './components/RoleChipsEditor';
import { TimezoneField } from './components/TimezoneField';
import { buildOrgUpdate, ORG_NAME_MAX, orgToDraft, validateOrgDraft, type OrgDraft } from './utils/orgSettings';
import './admin.css';

export default function OrganizationPage() {
  const { t } = useTranslation();
  const org = useOrg();
  return (
    <>
      <PageHeader title={t('nav.organization')} description={t('admin.org.description')} />
      {org.isLoading ? (
        <Card>
          <SkeletonBlock lines={8} />
        </Card>
      ) : !org.data ? (
        <Card>
          <ErrorState error={org.error} onRetry={() => void org.refetch()} />
        </Card>
      ) : (
        <OrgForm key={JSON.stringify(org.data)} org={org.data} />
      )}
    </>
  );
}

function OrgForm({ org }: { org: Organization }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const update = useUpdateOrg();
  const [draft, setDraft] = useState<OrgDraft>(() => orgToDraft(org));
  const [confirmHr, setConfirmHr] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const issues = validateOrgDraft(draft);
  const body = buildOrgUpdate(org, draft);
  const set = <K extends keyof OrgDraft>(key: K, value: OrgDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const show = <K extends keyof typeof issues>(key: K) => (submitted && issues[key] ? t(`admin.org.issues.${key}.${String(issues[key])}`, { max: ORG_NAME_MAX }) : undefined);

  const save = () => {
    setSubmitted(true);
    if (Object.keys(issues).length > 0 || !body) return;
    update.mutate(body, { onSuccess: () => toast.success(t('admin.org.saved')) });
  };

  return (
    <div className="stack">
      <Card title={t('admin.org.general')}>
        <div className="form-grid">
          <Field label={t('common.name')} required error={show('name')}>
            <Input value={draft.name} maxLength={ORG_NAME_MAX} onChange={(e) => set('name', e.target.value)} />
          </Field>
          <Field label={t('admin.org.defaultLocale')} hint={t('admin.org.defaultLocaleHint')}>
            <Select value={draft.default_locale} onChange={(e) => set('default_locale', e.target.value as Locale)}>
              <option value="id">{t('shell.languageId')}</option>
              <option value="en">{t('shell.languageEn')}</option>
            </Select>
          </Field>
          <TimezoneField label={t('admin.org.timezone')} value={draft.default_timezone} onChange={(tz) => set('default_timezone', tz)} hint={t('admin.org.timezoneHint')} error={show('default_timezone')} required />
        </div>
      </Card>

      <Card title={t('admin.org.hrTitle')}>
        <div className="stack">
          <Switch
            label={t('admin.org.hrToggle')}
            checked={draft.hr_individual_reports}
            onChange={(v) => (v ? setConfirmHr(true) : set('hr_individual_reports', false))}
          />
          <Banner tone={draft.hr_individual_reports ? 'warning' : 'info'} icon="shield" title={draft.hr_individual_reports ? t('admin.org.hrOnTitle') : t('admin.org.hrOffTitle')}>
            {draft.hr_individual_reports ? t('admin.org.hrOnBody') : t('admin.org.hrOffBody')}
          </Banner>
        </div>
      </Card>

      <Card title={t('admin.org.rolesTitle')}>
        <RoleChipsEditor label={t('admin.org.staffRoles')} roles={draft.staff_roles} onChange={(roles) => set('staff_roles', roles)} hint={t('admin.org.staffRolesHint')} emptyText={t('admin.org.noRoles')} />
      </Card>

      <Card title={t('admin.org.aiTitle')}>
        <div className="stack">
          <Switch label={t('admin.org.gemini')} checked={draft.gemini_enabled} onChange={(v) => set('gemini_enabled', v)} />
          <div className="row-wrap text-sm">
            <span className="muted">{t('admin.org.geminiTier')}</span>
            <Badge tone="outline">{org.settings.gemini_paid_tier ? t('admin.org.paidTier') : t('admin.org.freeTier')}</Badge>
          </div>
          <Banner tone="info" icon="shield">
            {t('admin.org.geminiPrivacy')}
          </Banner>
          <div className="form-grid">
            <Field label={t('admin.org.summaryTime')} hint={t('admin.org.summaryTimeHint')} error={show('summary_local_time')}>
              <Input type="time" value={draft.summary_local_time} onChange={(e) => set('summary_local_time', e.target.value)} />
            </Field>
            <Field label={t('admin.org.weeklyDay')} hint={t('admin.org.weeklyDayHint')}>
              <Select value={draft.weekly_summary_day} onChange={(e) => set('weekly_summary_day', Number(e.target.value))}>
                {[0, 1, 2, 3, 4, 5, 6].map((d) => (
                  <option key={d} value={d}>
                    {weekdayName(d, lang, 'long')}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </div>
      </Card>

      <div className="admin-savebar">
        <span className={['admin-savebar__status', body && 'admin-savebar__status--dirty'].filter(Boolean).join(' ')}>{body ? t('common.unsavedChanges') : t('admin.common.upToDate')}</span>
        <InlineError error={update.error} />
        <Button onClick={() => setDraft(orgToDraft(org))} disabled={!body || update.isPending}>
          {t('common.reset')}
        </Button>
        <Button variant="primary" icon="save" onClick={save} disabled={!body} loading={update.isPending}>
          {t('common.saveChanges')}
        </Button>
      </div>

      <ConfirmDialog
        open={confirmHr}
        variant="primary"
        title={t('admin.org.hrConfirmTitle')}
        message={t('admin.org.hrConfirmBody')}
        confirmLabel={t('admin.org.hrConfirmButton')}
        onConfirm={() => {
          set('hr_individual_reports', true);
          setConfirmHr(false);
        }}
        onCancel={() => setConfirmHr(false)}
      />
    </div>
  );
}
