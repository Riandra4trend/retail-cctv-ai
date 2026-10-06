import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useUpdateMe } from '@/api/auth';
import type { Locale } from '@/api/types';
import { useMe } from '@/auth/MeProvider';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { InlineError } from '@/components/ui/Feedback';
import { Field, Input, Select } from '@/components/ui/Form';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';

/** Profile name + profile language (PATCH /me). Mounted fresh each time it opens. */
export function ProfileModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  return open ? <ProfileDialog onClose={onClose} /> : null;
}

function ProfileDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const { me } = useMe();
  const toast = useToast();
  const update = useUpdateMe();
  const [name, setName] = useState(me.user.name);
  const [locale, setLocale] = useState<Locale>(me.user.locale);

  const save = () => {
    update.mutate(
      { name: name.trim(), locale },
      {
        onSuccess: () => {
          toast.success(t('profile.saved'));
          onClose();
        },
      },
    );
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={t('profile.title')}
      description={t('profile.description')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button variant="primary" onClick={save} loading={update.isPending} disabled={!name.trim()}>
            {t('common.saveChanges')}
          </Button>
        </>
      }
    >
      <div className="stack">
        <Field label={t('profile.email')}>
          <Input value={me.user.email} readOnly disabled />
        </Field>
        <Field label={t('profile.name')} required>
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} autoComplete="name" />
        </Field>
        <Field label={t('profile.language')} hint={t('profile.languageHint')}>
          <Select value={locale} onChange={(e) => setLocale(e.target.value as Locale)}>
            <option value="id">{t('shell.languageId')}</option>
            <option value="en">{t('shell.languageEn')}</option>
          </Select>
        </Field>
        <div className="field">
          <span className="field__label">{t('profile.roles')}</span>
          {me.assignments.length === 0 ? (
            <span className="muted text-sm">{t('profile.noRoles')}</span>
          ) : (
            <div className="row-wrap">
              {me.assignments.map((a) => (
                <Badge key={a.id} tone="outline">
                  {t(`enums.role.${a.role}`)} · {a.scope_name}
                </Badge>
              ))}
            </div>
          )}
        </div>
        <InlineError error={update.error} />
      </div>
    </Modal>
  );
}
