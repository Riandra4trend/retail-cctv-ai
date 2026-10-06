/** Zone templates (CV-FR-15): save this camera's zones, apply a template (replace or append). */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useApplyZoneTemplate, useCreateZoneTemplate, useDeleteZoneTemplate, useZoneTemplates } from '@/api/zones';
import type { Camera } from '@/api/types';
import { Button } from '@/components/ui/Button';
import { ErrorState, InlineError, SkeletonBlock } from '@/components/ui/Feedback';
import { Field, Input, SegmentedControl, Select } from '@/components/ui/Form';
import { Card } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { errorMessage } from '@/lib/errors';

export function ZoneTemplates({ camera, zoneCount, onReplaced }: { camera: Camera; zoneCount: number; onReplaced: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const templates = useZoneTemplates();
  const createTemplate = useCreateZoneTemplate();
  const applyTemplate = useApplyZoneTemplate();
  const deleteTemplate = useDeleteZoneTemplate();
  const [name, setName] = useState('');
  const [templateId, setTemplateId] = useState('');
  const [mode, setMode] = useState<'append' | 'replace'>('append');
  const [confirm, setConfirm] = useState<'apply' | 'delete' | null>(null);

  const list = templates.data ?? [];
  const chosen = list.find((tpl) => tpl.id === templateId) ?? null;

  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    createTemplate.mutate(
      { name: name.trim(), camera_id: camera.id },
      {
        onSuccess: (tpl) => {
          toast.success(t('zones.templates.saved', { name: tpl.name, count: tpl.zones.length }));
          setName('');
        },
      },
    );
  };

  const apply = () => {
    if (!chosen) return;
    const replace = mode === 'replace';
    applyTemplate.mutate(
      { id: chosen.id, cameraId: camera.id, replace },
      {
        onSuccess: (zones) => {
          if (replace) onReplaced();
          toast.success(t('zones.templates.applied', { name: chosen.name, count: zones.length }));
        },
        onError: (error) => toast.error(t('zones.templates.applyFailed'), errorMessage(error, t)),
      },
    );
  };

  return (
    <Card title={t('zones.templates.title')} subtitle={t('zones.templates.subtitle')}>
      <div className="stack">
        <form className="stack-sm" onSubmit={save}>
          <Field label={t('zones.templates.nameLabel')} hint={t('zones.templates.saveHint', { count: zoneCount })}>
            <Input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder={t('zones.templates.namePlaceholder')} />
          </Field>
          <InlineError error={createTemplate.error} />
          <Button type="submit" icon="save" loading={createTemplate.isPending} disabled={!name.trim() || zoneCount === 0}>
            {t('zones.templates.save')}
          </Button>
        </form>
        <hr style={{ margin: 0 }} />
        {templates.isLoading ? (
          <SkeletonBlock lines={2} />
        ) : templates.isError && !templates.data ? (
          <ErrorState error={templates.error} onRetry={() => void templates.refetch()} compact />
        ) : list.length === 0 ? (
          <p className="muted text-sm">{t('zones.templates.empty')}</p>
        ) : (
          <div className="stack-sm">
            <Field label={t('zones.templates.pick')}>
              <Select value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                <option value="">{t('common.select')}</option>
                {list.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    {t('zones.templates.option', { name: tpl.name, count: tpl.zones.length })}
                  </option>
                ))}
              </Select>
            </Field>
            <SegmentedControl
              label={t('zones.templates.applyMode')}
              value={mode}
              onChange={setMode}
              options={[
                { value: 'append', label: t('zones.templates.append') },
                { value: 'replace', label: t('zones.templates.replace') },
              ]}
            />
            <div className="row-wrap">
              <Button
                variant="primary"
                icon="layers"
                disabled={!chosen}
                loading={applyTemplate.isPending}
                onClick={() => (mode === 'replace' ? setConfirm('apply') : apply())}
              >
                {t('zones.templates.apply')}
              </Button>
              <Button variant="ghost" icon="trash" disabled={!chosen} loading={deleteTemplate.isPending} onClick={() => setConfirm('delete')}>
                {t('zones.templates.delete')}
              </Button>
            </div>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={confirm === 'apply'}
        title={t('zones.templates.replaceTitle')}
        message={t('zones.templates.replaceBody', { camera: camera.name, name: chosen?.name ?? '' })}
        confirmLabel={t('zones.templates.replace')}
        onConfirm={() => {
          setConfirm(null);
          apply();
        }}
        onCancel={() => setConfirm(null)}
      />
      <ConfirmDialog
        open={confirm === 'delete'}
        title={t('zones.templates.deleteTitle', { name: chosen?.name ?? '' })}
        message={t('zones.templates.deleteBody')}
        confirmLabel={t('common.delete')}
        error={deleteTemplate.error}
        loading={deleteTemplate.isPending}
        onConfirm={() =>
          chosen &&
          deleteTemplate.mutate(chosen.id, {
            onSuccess: () => {
              setConfirm(null);
              setTemplateId('');
            },
          })
        }
        onCancel={() => setConfirm(null)}
      />
    </Card>
  );
}
