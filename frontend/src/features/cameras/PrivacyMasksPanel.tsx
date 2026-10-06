/** Privacy masks (CV-FR-03): polygons that are never analyzed or stored, drawn on the UNMASKED frame. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { usePutPrivacyMasks } from '@/api/cameras';
import type { Camera } from '@/api/types';
import { MediaStage } from '@/components/editor/MediaStage';
import { ShapeEditor, type EditorMode, type EditorShape } from '@/components/editor/ShapeEditor';
import { useCameraImage } from '@/components/editor/useCameraImage';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { SegmentedControl } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';
import { useToast } from '@/components/ui/Toast';
import { MAX_PRIVACY_MASKS, type Point } from '@/contracts';
import { aspectOf } from './cameraFormat';
import { useUnsavedChangesWarning } from './hooks';
import { canAddMask, draftsToMasks, maskIssues, masksMatchSaved, masksToDrafts, type MaskDraft } from './privacyMasks';

const MASK_COLOR = '#d03b3b';

export function PrivacyMasksPanel({ camera, canManage }: { camera: Camera; canManage: boolean }) {
  const { t } = useTranslation();
  const toast = useToast();
  const image = useCameraImage(camera.id, { masked: false, enabled: canManage });
  const save = usePutPrivacyMasks();
  const [drafts, setDrafts] = useState<MaskDraft[]>(() => masksToDrafts(camera.privacy_masks));
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [mode, setMode] = useState<EditorMode>('select');
  const [nextId, setNextId] = useState(1);

  const issues = useMemo(() => maskIssues(drafts), [drafts]);
  const dirty = !masksMatchSaved(drafts, camera.privacy_masks);
  useUnsavedChangesWarning(dirty);

  const shapes = useMemo<EditorShape[]>(
    () =>
      drafts.map((d, i) => ({
        id: d.id,
        kind: 'polygon',
        points: d.points,
        color: MASK_COLOR,
        label: t('cameras.masks.maskN', { n: i + 1 }),
        invalid: issues.has(d.id),
        locked: !canManage,
      })),
    [drafts, issues, canManage, t],
  );

  const add = (points: Point[]) => {
    if (!canAddMask(drafts.length)) return;
    const id = `new-${nextId}`;
    setNextId((n) => n + 1);
    setDrafts((list) => [...list, { id, points }]);
    setSelectedId(id);
  };

  const remove = (id: string) => {
    setDrafts((list) => list.filter((d) => d.id !== id));
    if (selectedId === id) setSelectedId(null);
  };

  const onSave = () => {
    save.mutate(
      { id: camera.id, masks: draftsToMasks(drafts) },
      {
        onSuccess: (updated) => {
          setDrafts(masksToDrafts(updated.privacy_masks));
          setSelectedId(null);
          toast.success(t('cameras.masks.saved', { count: updated.privacy_masks.length }));
        },
      },
    );
  };

  const firstIssue = issues.size > 0 ? [...issues.values()][0] : null;

  return (
    <div className="editor-layout">
      <Card>
        <div className="stack">
          <Banner tone="warning" icon="shield" title={t('cameras.masks.auditTitle')}>
            {t('cameras.masks.auditBody')}
          </Banner>
          <div className="editor-toolbar" style={{ marginBottom: 0 }}>
            {canManage ? (
              <SegmentedControl<EditorMode>
                label={t('cameras.masks.tools')}
                value={mode}
                onChange={setMode}
                options={[
                  { value: 'select', label: t('editor.tools.select'), icon: <Icon name="pointer" size={15} /> },
                  { value: 'draw-polygon', label: t('cameras.masks.draw'), icon: <Icon name="polygon" size={15} />, disabled: !canAddMask(drafts.length) },
                ]}
              />
            ) : null}
            <div className="grow" />
            <Button size="sm" variant="ghost" icon="refresh" onClick={image.refetch} loading={image.isLoading}>
              {t('cameras.refreshSnapshot')}
            </Button>
          </div>
          <MediaStage
            src={image.url}
            aspectRatio={aspectOf([image.width, image.height], [camera.width, camera.height])}
            alt={t('cameras.masks.snapshotAlt', { camera: camera.name })}
            loading={image.isLoading}
            placeholder={<span className="text-sm">{t('editor.noSnapshot')}</span>}
          >
            <ShapeEditor
              shapes={shapes}
              selectedId={selectedId}
              onSelect={setSelectedId}
              onChange={(id, points) => setDrafts((list) => list.map((d) => (d.id === id ? { ...d, points } : d)))}
              mode={mode}
              onModeChange={setMode}
              onCreate={(_kind, points) => add(points)}
              label={t('cameras.masks.editorLabel', { camera: camera.name })}
              disabled={!canManage}
            />
          </MediaStage>
          <p className="editor-hint">
            {t(mode === 'draw-polygon' ? 'editor.help.drawPolygon' : 'editor.help.select')} {t('editor.help.keyboard')}
          </p>
        </div>
      </Card>
      <Card
        title={t('cameras.masks.title')}
        subtitle={t('cameras.masks.count', { count: drafts.length, max: MAX_PRIVACY_MASKS })}
        footer={
          canManage ? (
            <>
              <Button onClick={() => setDrafts(masksToDrafts(camera.privacy_masks))} disabled={!dirty || save.isPending}>
                {t('common.discardChanges')}
              </Button>
              <Button variant="primary" icon="save" onClick={onSave} loading={save.isPending} disabled={!dirty || issues.size > 0}>
                {t('cameras.masks.save')}
              </Button>
            </>
          ) : undefined
        }
      >
        <div className="stack">
          <p className="text-sm muted">{t('cameras.masks.description')}</p>
          {drafts.length === 0 ? (
            <p className="text-sm muted">{t('cameras.masks.empty')}</p>
          ) : (
            <ul className="list">
              {drafts.map((d, i) => (
                <li key={d.id} className="list__item" style={{ padding: '8px 0', background: d.id === selectedId ? 'var(--accent-soft)' : undefined }}>
                  <button type="button" className="btn btn--link" onClick={() => setSelectedId(d.id)}>
                    {t('cameras.masks.maskN', { n: i + 1 })}
                  </button>
                  <span className="text-xs muted grow">{t('cameras.masks.points', { count: d.points.length })}</span>
                  {issues.has(d.id) ? <Icon name="alertCircle" size={15} label={t(`geometry.${issues.get(d.id)!.code}`)} /> : null}
                  {canManage ? <IconButton icon="trash" size="sm" label={t('cameras.masks.remove', { n: i + 1 })} onClick={() => remove(d.id)} /> : null}
                </li>
              ))}
            </ul>
          )}
          {firstIssue ? (
            <Banner tone="critical" role="alert">
              {t(`geometry.${firstIssue.code}`)}
            </Banner>
          ) : null}
          {!canAddMask(drafts.length) ? <Banner tone="info">{t('cameras.masks.limit', { max: MAX_PRIVACY_MASKS })}</Banner> : null}
          {dirty ? <Banner tone="warning">{t('common.unsavedChanges')}</Banner> : null}
          <InlineError error={save.error} />
        </div>
      </Card>
    </div>
  );
}
