/**
 * Zone editor for one camera: snapshot stage with the shape editor, zone list, property panel,
 * version history and templates. State lives in `editorReducer` (drafts per zone); saves are
 * optimistic through `useZoneMutations`.
 */
import { useCallback, useEffect, useMemo, useReducer, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useZones } from '@/api/zones';
import type { Camera, UUID, ZoneType } from '@/api/types';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { SegmentedControl, Select } from '@/components/ui/Form';
import { Card } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { Icon } from '@/components/ui/Icon';
import { MediaStage } from '@/components/editor/MediaStage';
import { ShapeEditor, type EditorMode, type EditorShape } from '@/components/editor/ShapeEditor';
import { useCameraImage } from '@/components/editor/useCameraImage';
import { buildZoneItems, editorReducer, initialEditorState, resolveSelection, type ZoneItem } from './editorState';
import { useZoneMutations } from './useZoneMutations';
import { buildZoneCreate, hasIssues, zoneKind } from './zoneDraft';
import { ZoneProperties } from './ZoneProperties';
import { ZoneTemplates } from './ZoneTemplates';
import { ZoneVersions } from './ZoneVersions';

export interface ZoneEditorProps {
  camera: Camera;
  cameras: Camera[];
  storeId: UUID;
  storeName: string | null;
  canManage: boolean;
  onCameraChange: (cameraId: UUID) => void;
}

export function ZoneEditor({ camera, cameras, storeId, storeName, canManage, onCameraChange }: ZoneEditorProps) {
  const { t } = useTranslation();
  const [state, dispatch] = useReducer(editorReducer, initialEditorState);
  const zonesQuery = useZones({ camera_id: camera.id });
  const image = useCameraImage(camera.id);
  const { create, update, remove } = useZoneMutations({ cameraId: camera.id, storeId, dispatch });
  const [pendingCamera, setPendingCamera] = useState<UUID | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<ZoneItem | null>(null);

  const items = useMemo(() => buildZoneItems(zonesQuery.data, state), [zonesQuery.data, state]);
  const selected = resolveSelection(items, state);
  const dirtyCount = items.filter((i) => i.dirty && !i.pending).length;

  // Warn before leaving the page with unsaved zone edits.
  useEffect(() => {
    if (dirtyCount === 0) return undefined;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirtyCount]);

  const autoName = useCallback(
    (type: ZoneType) => `${t(`enums.zoneType.${type}`)} ${items.filter((i) => i.draft.type === type).length + 1}`,
    [items, t],
  );

  const shapes = useMemo<EditorShape[]>(() => {
    const list: EditorShape[] = items.map((item) => ({
      id: item.id,
      kind: zoneKind(item.draft.type),
      points: item.draft.points,
      color: item.draft.color,
      label: item.draft.name || t('zones.unnamed'),
      sublabel: item.dirty ? `${t(`enums.zoneType.${item.draft.type}`)} · ${t('zones.list.unsaved')}` : t(`enums.zoneType.${item.draft.type}`),
      inSide: item.draft.inSide,
      locked: !canManage || item.pending !== null,
      invalid: Boolean(item.issues.geometry),
    }));
    if (state.preview) {
      const zone = items.find((i) => i.id === state.preview?.zoneId);
      list.unshift({
        id: '__preview__',
        kind: zone ? zoneKind(zone.draft.type) : 'polygon',
        points: state.preview.points,
        color: '#64748b',
        label: t('zones.versions.previewLabel', { version: state.preview.version }),
        dashed: true,
        locked: true,
        inSide: zone?.draft.inSide,
      });
    }
    return list;
  }, [items, state.preview, canManage, t]);

  const onShapeChange = useCallback(
    (id: string, points: [number, number][]) => {
      const item = items.find((i) => i.id === id);
      if (item) dispatch({ type: 'edit', id, base: item.draft, patch: { points } });
    },
    [items],
  );

  const save = (item: ZoneItem) => {
    if (hasIssues(item.issues) || item.pending) return;
    if (item.isNew || !item.zone) {
      dispatch({ type: 'saveRequested', id: item.id, kind: 'create' });
      create.mutate({ id: item.id, body: buildZoneCreate(item.draft, camera.id) });
    } else if (item.diff?.changed) {
      dispatch({ type: 'saveRequested', id: item.id, kind: 'update' });
      update.mutate({ id: item.zone.id, body: item.diff.body, createsVersion: item.diff.createsVersion });
    }
  };

  const requestDelete = (item: ZoneItem) => {
    if (item.isNew || !item.zone) dispatch({ type: 'discard', id: item.id });
    else setConfirmDelete(item);
  };

  const changeCamera = (id: UUID) => {
    if (id === camera.id) return;
    if (dirtyCount > 0) setPendingCamera(id);
    else onCameraChange(id);
  };

  const aspect =
    image.width > 0 && image.height > 0
      ? image.width / image.height
      : camera.width && camera.height
        ? camera.width / camera.height
        : 16 / 9;

  const helpKey = state.mode === 'draw-polygon' ? 'editor.help.drawPolygon' : state.mode === 'draw-line' ? 'editor.help.drawLine' : 'editor.help.select';

  return (
    <div className="editor-layout">
      <Card>
        <div className="editor-toolbar">
          <div className="field" style={{ minWidth: 200 }}>
            <label className="field__label" htmlFor="zones-camera">
              {t('zones.camera')}
            </label>
            <Select id="zones-camera" value={camera.id} onChange={(e) => changeCamera(e.target.value)}>
              {cameras.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>
          {canManage ? (
            <SegmentedControl<EditorMode>
              label={t('zones.tools')}
              value={state.mode}
              onChange={(mode) => dispatch({ type: 'mode', mode })}
              options={[
                { value: 'select', label: t('editor.tools.select'), icon: <Icon name="pointer" size={15} /> },
                { value: 'draw-polygon', label: t('editor.tools.polygon'), icon: <Icon name="polygon" size={15} /> },
                { value: 'draw-line', label: t('editor.tools.line'), icon: <Icon name="line" size={15} /> },
              ]}
            />
          ) : (
            <Badge tone="outline" icon="lock">
              {t('zones.readOnly')}
            </Badge>
          )}
          <div className="grow" />
          <Button size="sm" variant="ghost" icon="refresh" onClick={image.refetch} loading={image.isLoading}>
            {t('zones.refreshSnapshot')}
          </Button>
          {dirtyCount > 0 ? (
            <Button size="sm" variant="ghost" icon="undo" onClick={() => dispatch({ type: 'discardAll' })}>
              {t('zones.discardAll', { count: dirtyCount })}
            </Button>
          ) : null}
        </div>
        <MediaStage
          src={image.url}
          aspectRatio={aspect}
          alt={t('zones.snapshotAlt', { camera: camera.name })}
          loading={image.isLoading}
          placeholder={
            <span className="stack-sm" style={{ alignItems: 'center' }}>
              <Icon name="image" size={22} />
              <span className="text-sm">{t('editor.noSnapshot')}</span>
              <Button size="sm" icon="refresh" onClick={image.refetch}>
                {t('common.retry')}
              </Button>
            </span>
          }
        >
          <ShapeEditor
            shapes={shapes}
            selectedId={selected?.id ?? null}
            onSelect={(id) => dispatch({ type: 'select', id: id === '__preview__' ? null : id })}
            onChange={onShapeChange}
            mode={state.mode}
            onModeChange={(mode) => dispatch({ type: 'mode', mode })}
            onCreate={(kind, points) => dispatch({ type: 'drawn', kind, points, name: autoName(kind === 'line' ? 'entrance_line' : 'work') })}
            label={t('zones.editorLabel', { camera: camera.name })}
            disabled={!canManage}
          />
        </MediaStage>
        {image.error && !image.url ? <p className="editor-hint">{t('zones.snapshotUnavailable')}</p> : null}
        <p className="editor-hint">
          {t(helpKey)} {t('editor.help.keyboard')}
        </p>
      </Card>

      <div className="stack">
        <Card title={t('zones.list.title')} subtitle={storeName ?? undefined} flush>
          {zonesQuery.isLoading ? (
            <div style={{ padding: 16 }}>
              <SkeletonBlock lines={4} />
            </div>
          ) : zonesQuery.isError && !zonesQuery.data ? (
            <ErrorState error={zonesQuery.error} onRetry={() => void zonesQuery.refetch()} compact />
          ) : items.length === 0 ? (
            <p className="muted text-sm" style={{ padding: '4px 20px 16px' }}>
              {canManage ? t('zones.list.emptyManage') : t('zones.list.empty')}
            </p>
          ) : (
            <ul className="list zones-list">
              {items.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className={['zones-list__item', item.id === selected?.id && 'is-selected'].filter(Boolean).join(' ')}
                    aria-pressed={item.id === selected?.id}
                    onClick={() => dispatch({ type: 'select', id: item.id })}
                  >
                    <span className="zones-list__swatch" style={{ background: item.draft.color }} aria-hidden="true" />
                    <span className="grow" style={{ minWidth: 0 }}>
                      <span className="truncate strong" style={{ display: 'block' }}>
                        {item.draft.name || t('zones.unnamed')}
                      </span>
                      <span className="text-xs muted">
                        {t(`enums.zoneType.${item.draft.type}`)}
                        {item.zone ? ` · ${t('zones.list.version', { version: item.zone.version })}` : ''}
                      </span>
                    </span>
                    {item.pending ? (
                      <span className="spinner" aria-label={t('common.saving')} />
                    ) : item.isNew ? (
                      <Badge tone="info" size="sm">
                        {t('common.new')}
                      </Badge>
                    ) : item.dirty ? (
                      <Badge tone="warning" size="sm" icon="edit">
                        {t('zones.list.unsaved')}
                      </Badge>
                    ) : null}
                    {hasIssues(item.issues) ? <Icon name="alertCircle" size={15} label={t('zones.list.hasIssues')} /> : null}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {selected ? (
          <ZoneProperties
            key={selected.id}
            item={selected}
            storeId={storeId}
            canManage={canManage}
            error={state.errors[selected.id] ?? state.errors[state.selectedId ?? '']}
            autoName={autoName}
            onEdit={(patch) => dispatch({ type: 'edit', id: selected.id, base: selected.draft, patch })}
            onSave={() => save(selected)}
            onDiscard={() => dispatch({ type: 'discard', id: selected.id })}
            onDelete={() => requestDelete(selected)}
            justDrawn={state.justDrawn === state.selectedId}
          />
        ) : canManage ? (
          <Card>
            <p className="muted text-sm">{t('zones.selectHint')}</p>
          </Card>
        ) : null}

        {selected?.zone ? (
          <ZoneVersions
            zoneId={selected.zone.id}
            currentVersion={selected.zone.version}
            storeId={storeId}
            preview={state.preview}
            onPreview={(preview) => dispatch({ type: 'preview', preview })}
          />
        ) : null}

        {canManage ? (
          <ZoneTemplates camera={camera} zoneCount={items.filter((i) => i.zone).length} onReplaced={() => dispatch({ type: 'dropSavedDrafts' })} />
        ) : null}
      </div>

      <ConfirmDialog
        open={pendingCamera !== null}
        title={t('zones.switchCamera.title')}
        message={t('zones.switchCamera.body', { count: dirtyCount })}
        confirmLabel={t('common.discardChanges')}
        onConfirm={() => {
          const target = pendingCamera;
          setPendingCamera(null);
          if (target) onCameraChange(target);
        }}
        onCancel={() => setPendingCamera(null)}
      />
      <ConfirmDialog
        open={confirmDelete !== null}
        title={t('zones.delete.title', { name: confirmDelete?.draft.name ?? '' })}
        message={t('zones.delete.body')}
        confirmLabel={t('common.delete')}
        onConfirm={() => {
          const item = confirmDelete;
          setConfirmDelete(null);
          if (item?.zone) remove.mutate({ id: item.zone.id, name: item.zone.name });
        }}
        onCancel={() => setConfirmDelete(null)}
      />
    </div>
  );
}

