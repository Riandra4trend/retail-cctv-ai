/**
 * Floor calibration (CV-FR-04): numbered point pairs clicked on the camera image and on the
 * floor plan, a live local homography estimate, the server preview (RMSE, per-point errors,
 * warnings) and a projected 1 m floor grid drawn back onto the camera image to check it.
 */
import { useMemo, useReducer, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { resolveMediaUrl } from '@/api/client';
import { useDeleteCalibration, usePreviewCalibration, useSaveCalibration } from '@/api/cameras';
import { useFloors } from '@/api/org';
import type { Calibration, Camera, Floor, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { DateTime } from '@/components/DateTime';
import { MediaStage } from '@/components/editor/MediaStage';
import { useCameraImage } from '@/components/editor/useCameraImage';
import { Badge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, EmptyState, InlineError, SkeletonBlock } from '@/components/ui/Feedback';
import { Field, Select } from '@/components/ui/Form';
import { Card, DescriptionList } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import type { Point } from '@/contracts';
import { formatNumber, NOT_SET } from '@/lib/format';
import { estimateHomography, invertHomography, projectFloorGrid, type Matrix3 } from '@/lib/homography';
import {
  calibrationStep,
  completePairs,
  createPairsState,
  isReadyForPreview,
  MIN_CALIBRATION_PAIRS,
  pairNumber,
  pairsMatchSaved,
  pairsReducer,
  toCalibrationInput,
} from './calibrationPairs';
import { aspectOf } from './cameraFormat';
import { floorStageAspect, gridStepFor, gridTicks, metresToStage, planSizeOf, stageToMetres } from './floorCoords';
import { useUnsavedChangesWarning } from './hooks';
import { PointStage, type StagePoint } from './PointStage';

const ERROR_WARN_M = 1;

export function CalibrationPanel({ camera, canManage }: { camera: Camera; canManage: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const floors = useFloors(camera.store_id);
  const [floorId, setFloorId] = useState<UUID | null>(camera.calibration?.floor_id ?? camera.floor_id ?? null);
  const floor = (floors.data ?? []).find((f) => f.id === floorId) ?? null;

  if (floors.isLoading) {
    return (
      <Card>
        <SkeletonBlock lines={5} />
      </Card>
    );
  }
  if ((floors.data ?? []).length === 0) {
    return (
      <Card>
        <EmptyState icon="layers" title={t('cameras.calibration.noFloorsTitle')} description={t('cameras.calibration.noFloorsBody')} />
      </Card>
    );
  }
  return (
    <div className="stack">
      <Card>
        <div className="row-wrap" style={{ alignItems: 'flex-end' }}>
          <Field label={t('cameras.calibration.floor')} hint={t('cameras.calibration.floorHint')}>
            <Select value={floorId ?? ''} onChange={(e) => setFloorId(e.target.value || null)} disabled={!canManage}>
              <option value="">{t('common.select')}</option>
              {(floors.data ?? []).map((f) => (
                <option key={f.id} value={f.id}>
                  {t('cameras.calibration.floorOption', { name: f.name, width: formatNumber(f.width_m, lang, { maximumFractionDigits: 2 }), height: formatNumber(f.height_m, lang, { maximumFractionDigits: 2 }) })}
                </option>
              ))}
            </Select>
          </Field>
          {camera.calibration ? <CalibrationSummary calibration={camera.calibration} storeId={camera.store_id} /> : <Badge tone="outline">{t('cameras.calibration.notCalibrated')}</Badge>}
        </div>
      </Card>
      {floor ? <CalibrationEditor key={floor.id} camera={camera} floor={floor} canManage={canManage} /> : null}
    </div>
  );
}

function CalibrationSummary({ calibration, storeId }: { calibration: Calibration; storeId: UUID }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  return (
    <span className="text-sm muted">
      {t('cameras.calibration.savedSummary', {
        rmse: formatNumber(calibration.rmse_m, lang, { maximumFractionDigits: 2 }),
        count: calibration.image_points.length,
      })}{' '}
      {calibration.calibrated_at ? (
        <>
          · <DateTime value={calibration.calibrated_at} storeId={storeId} />
          {calibration.calibrated_by ? ` · ${calibration.calibrated_by}` : ''}
        </>
      ) : null}
    </span>
  );
}

function CalibrationEditor({ camera, floor, canManage }: { camera: Camera; floor: Floor; canManage: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const saved = camera.calibration && camera.calibration.floor_id === floor.id ? camera.calibration : null;
  const [state, dispatch] = useReducer(pairsReducer, saved, createPairsState);
  const image = useCameraImage(camera.id);
  const preview = usePreviewCalibration();
  const save = useSaveCalibration();
  const remove = useDeleteCalibration();
  const [previewKey, setPreviewKey] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);

  const plan = planSizeOf(floor);
  const planUrl = floor.plan_url ? resolveMediaUrl(floor.plan_url) : null;
  const complete = completePairs(state);
  const input = toCalibrationInput(state, floor.id);
  const inputKey = input ? JSON.stringify(input) : null;
  const fresh = preview.data && previewKey !== null && previewKey === inputKey ? preview.data : null;
  const dirty = !pairsMatchSaved(state, saved) || (camera.calibration !== null && camera.calibration.floor_id !== floor.id && complete.length > 0);
  useUnsavedChangesWarning(dirty);

  // Homography for the grid: the fresh server preview, else a local estimate (≥ 4 pairs).
  const homography = useMemo<Matrix3 | null>(() => {
    if (fresh) return fresh.homography;
    if (complete.length < MIN_CALIBRATION_PAIRS) return saved && !dirty ? saved.homography : null;
    const est = estimateHomography(
      complete.map((p) => p.image),
      complete.map((p) => p.floor),
    );
    return est.ok ? est.h : null;
  }, [fresh, complete, saved, dirty]);

  const grid = useMemo(() => {
    if (!homography) return [];
    const inv = invertHomography(homography, [floor.width_m / 2, floor.height_m / 2]);
    return inv ? projectFloorGrid(inv, floor.width_m, floor.height_m, { step: 1 }) : [];
  }, [homography, floor.width_m, floor.height_m]);

  const errorFor = (id: number): number | null => {
    if (!fresh) return null;
    const index = complete.findIndex((p) => p.id === id);
    return index >= 0 ? (fresh.point_errors_m[index] ?? null) : null;
  };

  const imagePoints: StagePoint[] = state.pairs
    .filter((p) => p.image)
    .map((p) => ({ id: p.id, number: pairNumber(state, p.id), at: p.image as Point, pending: p.floor === null, warn: (errorFor(p.id) ?? 0) > ERROR_WARN_M }));
  const floorPoints: StagePoint[] = state.pairs
    .filter((p) => p.floor)
    .map((p) => ({ id: p.id, number: pairNumber(state, p.id), at: metresToStage(p.floor as Point, floor, plan), pending: p.image === null, warn: (errorFor(p.id) ?? 0) > ERROR_WARN_M }));

  const step = calibrationStep(state);
  const stepText =
    step.kind === 'start'
      ? t('cameras.calibration.step.start')
      : step.kind === 'needFloor'
        ? t('cameras.calibration.step.needFloor', { number: step.number })
        : step.kind === 'needImage'
          ? t('cameras.calibration.step.needImage', { number: step.number })
          : step.kind === 'needMore'
            ? t('cameras.calibration.step.needMore', { count: step.missing })
            : step.kind === 'full'
              ? t('cameras.calibration.step.full')
              : step.recommended
                ? t('cameras.calibration.step.ready')
                : t('cameras.calibration.step.readyAddFifth');

  const gridStep = gridStepFor(floor.width_m, floor.height_m);
  const runPreview = () => {
    if (!input || !inputKey) return;
    setPreviewKey(inputKey);
    preview.mutate({ id: camera.id, body: input });
  };

  return (
    <div className="stack">
      <Banner tone="info" icon="crosshair" role="status">
        {stepText}
      </Banner>
      <div className="grid-2">
        <Card title={t('cameras.calibration.cameraImage')} subtitle={t('cameras.calibration.cameraImageHint')}>
          <MediaStage
            src={image.url}
            aspectRatio={aspectOf([image.width, image.height], [camera.width, camera.height])}
            alt={t('cameras.calibration.cameraAlt', { camera: camera.name })}
            loading={image.isLoading}
            error={image.error}
            onRetry={image.refetch}
          >
            <PointStage
              points={imagePoints}
              selectedId={state.selectedId}
              onSelect={(id) => dispatch({ type: 'select', id })}
              onSelectNext={(delta) => dispatch({ type: 'selectNext', delta })}
              onAdd={(at) => dispatch({ type: 'addImagePoint', point: at })}
              onMove={(id, at) => dispatch({ type: 'moveImagePoint', id, point: at })}
              onDelete={(id) => dispatch({ type: 'deletePair', id })}
              label={t('cameras.calibration.cameraStageLabel')}
              disabled={!canManage}
              underlay={(size) => (
                <svg width={size.width} height={size.height} className="calibration-grid" aria-hidden="true">
                  {grid.map((line, i) => (
                    <polyline key={i} points={line.map((p) => `${p[0] * size.width},${p[1] * size.height}`).join(' ')} />
                  ))}
                </svg>
              )}
            />
          </MediaStage>
          <p className="editor-hint">{grid.length > 0 ? (fresh ? t('cameras.calibration.gridServer') : t('cameras.calibration.gridLocal')) : t('cameras.calibration.gridNone')}</p>
        </Card>
        <Card title={t('cameras.calibration.floorPlan')} subtitle={t('cameras.calibration.floorPlanHint', { width: formatNumber(floor.width_m, lang, { maximumFractionDigits: 2 }), height: formatNumber(floor.height_m, lang, { maximumFractionDigits: 2 }) })}>
          <MediaStage src={planUrl} aspectRatio={floorStageAspect(floor, plan)} alt={t('cameras.calibration.planAlt', { floor: floor.name })} placeholder={null}>
            <PointStage
              points={floorPoints}
              selectedId={state.selectedId}
              onSelect={(id) => dispatch({ type: 'select', id })}
              onSelectNext={(delta) => dispatch({ type: 'selectNext', delta })}
              onAdd={(at) => dispatch({ type: 'addFloorPoint', point: stageToMetres(at, floor, plan) })}
              onMove={(id, at) => dispatch({ type: 'moveFloorPoint', id, point: stageToMetres(at, floor, plan) })}
              onDelete={(id) => dispatch({ type: 'deletePair', id })}
              label={t('cameras.calibration.floorStageLabel')}
              disabled={!canManage}
              underlay={(size) =>
                planUrl ? null : (
                  <svg width={size.width} height={size.height} className="calibration-floor-grid" aria-hidden="true">
                    {gridTicks(floor.width_m, gridStep).map((x) => {
                      const sx = metresToStage([x, 0], floor, plan)[0] * size.width;
                      return <line key={`x${x}`} x1={sx} y1={0} x2={sx} y2={size.height} />;
                    })}
                    {gridTicks(floor.height_m, gridStep).map((y) => {
                      const sy = metresToStage([0, y], floor, plan)[1] * size.height;
                      return <line key={`y${y}`} x1={0} y1={sy} x2={size.width} y2={sy} />;
                    })}
                  </svg>
                )
              }
            />
          </MediaStage>
          <p className="editor-hint">{planUrl ? t('cameras.calibration.planScale') : t('cameras.calibration.noPlan', { step: formatNumber(gridStep, lang) })}</p>
        </Card>
      </div>

      <div className="split">
        <Card title={t('cameras.calibration.pairs')} subtitle={t('cameras.calibration.pairsHint')} flush>
          {state.pairs.length === 0 ? (
            <p className="muted text-sm" style={{ padding: '4px 20px 16px' }}>
              {t('cameras.calibration.noPairs')}
            </p>
          ) : (
            <div className="table-wrap">
              <table className="table table--compact">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>{t('cameras.calibration.imagePoint')}</th>
                    <th>{t('cameras.calibration.floorX')}</th>
                    <th>{t('cameras.calibration.floorY')}</th>
                    <th className="num">{t('cameras.calibration.error')}</th>
                    {canManage ? <th className="sr-only">{t('common.actions')}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {state.pairs.map((p) => {
                    const n = pairNumber(state, p.id);
                    const err = errorFor(p.id);
                    return (
                      <tr key={p.id} className={p.id === state.selectedId ? 'is-selected' : undefined} onClick={() => dispatch({ type: 'select', id: p.id })}>
                        <td className="strong">{n}</td>
                        <td className="nums text-xs">{p.image ? `${(p.image[0] * 100).toFixed(1)} %, ${(p.image[1] * 100).toFixed(1)} %` : t('cameras.calibration.missing')}</td>
                        {(['x', 'y'] as const).map((axis, k) => (
                          <td key={axis}>
                            {p.floor ? (
                              <input
                                className="input input--sm"
                                type="number"
                                step={0.01}
                                aria-label={t('cameras.calibration.floorCoordLabel', { axis, number: n })}
                                value={Number(p.floor[k].toFixed(3))}
                                disabled={!canManage}
                                onChange={(e) => {
                                  const v = Number(e.target.value);
                                  if (!Number.isFinite(v) || !p.floor) return;
                                  const next: Point = k === 0 ? [v, p.floor[1]] : [p.floor[0], v];
                                  dispatch({ type: 'moveFloorPoint', id: p.id, point: next });
                                }}
                                style={{ width: 92 }}
                              />
                            ) : (
                              <span className="text-xs muted">{t('cameras.calibration.missing')}</span>
                            )}
                          </td>
                        ))}
                        <td className="num">
                          {err === null ? (
                            NOT_SET
                          ) : (
                            <span className={err > ERROR_WARN_M ? 'strong' : undefined} style={{ color: err > ERROR_WARN_M ? 'var(--critical-text)' : undefined }}>
                              {err > ERROR_WARN_M ? <span className="sr-only">{t('cameras.calibration.highError')} </span> : null}
                              {formatNumber(err, lang, { maximumFractionDigits: 2 })} m
                            </span>
                          )}
                        </td>
                        {canManage ? (
                          <td>
                            <IconButton icon="trash" size="sm" label={t('cameras.calibration.deletePair', { number: n })} onClick={() => dispatch({ type: 'deletePair', id: p.id })} />
                          </td>
                        ) : null}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title={t('cameras.calibration.quality')}>
          <div className="stack">
            {fresh ? (
              <>
                <DescriptionList
                  items={[
                    { label: t('cameras.calibration.rmse'), value: `${formatNumber(fresh.rmse_m, lang, { maximumFractionDigits: 3 })} m` },
                    { label: t('cameras.calibration.pairsUsed'), value: formatNumber(complete.length, lang) },
                  ]}
                />
                {fresh.warnings.length > 0 ? (
                  <Banner tone="warning" title={t('cameras.calibration.warnings')}>
                    <ul style={{ margin: 0, paddingLeft: 18 }}>
                      {fresh.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </Banner>
                ) : (
                  <Banner tone="success">{t('cameras.calibration.noWarnings')}</Banner>
                )}
              </>
            ) : preview.data && previewKey !== inputKey ? (
              <Banner tone="neutral">{t('cameras.calibration.previewStale')}</Banner>
            ) : (
              <p className="text-sm muted">{t('cameras.calibration.previewHint')}</p>
            )}
            <InlineError error={preview.error ?? save.error ?? remove.error} />
            {canManage ? (
              <div className="row-wrap">
                <Button icon="eye" onClick={runPreview} disabled={!isReadyForPreview(state)} loading={preview.isPending}>
                  {t('cameras.calibration.preview')}
                </Button>
                <Button
                  variant="primary"
                  icon="save"
                  disabled={!input || !dirty}
                  loading={save.isPending}
                  onClick={() =>
                    input &&
                    save.mutate(
                      { id: camera.id, body: input },
                      { onSuccess: (updated) => toast.success(t('cameras.calibration.saved', { rmse: formatNumber(updated.calibration?.rmse_m ?? 0, lang, { maximumFractionDigits: 2 }) })) },
                    )
                  }
                >
                  {t('cameras.calibration.save')}
                </Button>
                <Button variant="ghost" onClick={() => dispatch({ type: 'load', calibration: saved })} disabled={!dirty}>
                  {t('common.discardChanges')}
                </Button>
                {camera.calibration ? (
                  <Button variant="ghost" icon="trash" onClick={() => setConfirmRemove(true)}>
                    {t('cameras.calibration.remove')}
                  </Button>
                ) : null}
              </div>
            ) : null}
          </div>
        </Card>
      </div>

      <ConfirmDialog
        open={confirmRemove}
        title={t('cameras.calibration.removeTitle')}
        message={t('cameras.calibration.removeBody')}
        confirmLabel={t('cameras.calibration.remove')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          remove.mutate(camera.id, {
            onSuccess: () => {
              setConfirmRemove(false);
              dispatch({ type: 'clear' });
              toast.success(t('cameras.calibration.removed'));
            },
          })
        }
        onCancel={() => setConfirmRemove(false)}
      />
    </div>
  );
}
