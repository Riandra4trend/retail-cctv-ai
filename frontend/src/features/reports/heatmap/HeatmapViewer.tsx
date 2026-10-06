/**
 * Movement heatmap (CV-FR-60): person-seconds per grid cell drawn on the floor plan, or — for
 * uncalibrated cameras — in image space over the camera snapshot.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useHeatmap } from '@/api/analytics';
import { useCameras } from '@/api/cameras';
import { resolveMediaUrl } from '@/api/client';
import { useFloors } from '@/api/org';
import type { HeatmapRole } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { MediaStage } from '@/components/editor/MediaStage';
import { useCameraImage } from '@/components/editor/useCameraImage';
import { Banner, EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Field, Select } from '@/components/ui/Form';
import { Card } from '@/components/ui/Layout';
import { formatDuration, formatNumber } from '@/lib/format';
import { useElementSize } from '@/lib/hooks';
import { LabeledSegmented } from '../customer/LabeledSegmented';
import { activeCellCount, buildHeatPixels, cellCenter, effectiveMax, gridPlacement, heatGradientCss, hottestCells, type HeatGeometry } from './grid';

type Mode = 'floor' | 'image';

export function HeatmapViewer({ storeId, from, to, floors: reportFloors }: { storeId: string; from: string; to: string; floors: { floor_id: string; name: string }[] }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { can } = useMe();
  const floors = useFloors(storeId);
  const cameras = useCameras(storeId);
  const [mode, setMode] = useState<Mode>(reportFloors.length > 0 ? 'floor' : 'image');
  const [floorId, setFloorId] = useState<string>(reportFloors[0]?.floor_id ?? '');
  const [cameraId, setCameraId] = useState<string>('');
  const [role, setRole] = useState<HeatmapRole>('customer');
  const [opacity, setOpacity] = useState(0.75);

  const uncalibrated = (cameras.data ?? []).filter((c) => !c.calibration);
  const cameraChoices = uncalibrated.length > 0 ? uncalibrated : (cameras.data ?? []);
  const activeCamera = cameraChoices.find((c) => c.id === cameraId) ?? cameraChoices[0] ?? null;
  const target = mode === 'floor' ? { floor_id: floorId || undefined } : { camera_id: activeCamera?.id };
  const heat = useHeatmap({ ...target, from, to, role }, { enabled: Boolean(target.floor_id || target.camera_id) });
  const canSnapshot = can('live.view', storeId);
  const image = useCameraImage(mode === 'image' ? activeCamera?.id : null, { enabled: mode === 'image' && canSnapshot });

  const floor = (floors.data ?? []).find((f) => f.id === floorId) ?? null;
  const data = heat.data;
  const geo: HeatGeometry | null = data
    ? {
        space: data.space,
        gridW: data.grid_w,
        gridH: data.grid_h,
        cellSize: data.cell_size,
        widthM: data.width_m ?? floor?.width_m ?? null,
        heightM: data.height_m ?? floor?.height_m ?? null,
      }
    : null;
  const planUrl = data?.plan_url ? resolveMediaUrl(data.plan_url) : floor?.plan_url ? resolveMediaUrl(floor.plan_url) : null;
  const background = mode === 'floor' ? planUrl : image.url;
  const aspect =
    mode === 'floor'
      ? (geo?.widthM && geo.heightM ? geo.widthM / geo.heightM : floor ? floor.width_m / floor.height_m : 16 / 9)
      : image.width && image.height
        ? image.width / image.height
        : activeCamera?.width && activeCamera.height
          ? activeCamera.width / activeCamera.height
          : 16 / 9;

  const hottest = data ? hottestCells(data.cells, 5) : [];
  const max = data ? effectiveMax(data.cells, data.max_value) : 0;

  return (
    <Card title={t('heatmap.title')} subtitle={t('heatmap.subtitle')}>
      <div className="stack">
        <div className="toolbar">
          <LabeledSegmented<Mode>
            label={t('heatmap.space')}
            value={mode}
            onChange={setMode}
            options={[
              { value: 'floor', label: t('heatmap.floorMode'), disabled: reportFloors.length === 0 },
              { value: 'image', label: t('heatmap.imageMode') },
            ]}
          />
          {mode === 'floor' ? (
            <Field label={t('common.floor')}>
              <Select value={floorId} onChange={(e) => setFloorId(e.target.value)}>
                {reportFloors.map((f) => (
                  <option key={f.floor_id} value={f.floor_id}>
                    {f.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : (
            <Field label={t('common.camera')} hint={uncalibrated.length > 0 ? t('heatmap.uncalibratedHint') : undefined}>
              <Select value={activeCamera?.id ?? ''} onChange={(e) => setCameraId(e.target.value)}>
                {cameraChoices.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          <LabeledSegmented<HeatmapRole>
            label={t('heatmap.role')}
            value={role}
            onChange={setRole}
            options={[
              { value: 'customer', label: t('enums.personRole.customer') },
              { value: 'employee', label: t('enums.personRole.employee') },
              { value: 'all', label: t('common.all') },
            ]}
          />
          <div className="field">
            <label className="field__label" htmlFor="heat-opacity">
              {t('heatmap.opacity')}
            </label>
            <input id="heat-opacity" type="range" min={0.2} max={1} step={0.05} value={opacity} onChange={(e) => setOpacity(Number(e.target.value))} />
          </div>
        </div>

        {mode === 'floor' && reportFloors.length === 0 ? (
          <EmptyState compact icon="layers" title={t('heatmap.noFloors')} />
        ) : mode === 'image' && cameraChoices.length === 0 ? (
          <EmptyState compact icon="camera" title={t('heatmap.noCameras')} />
        ) : heat.isLoading ? (
          <Skeleton height={320} />
        ) : !data || !geo ? (
          <ErrorState error={heat.error} onRetry={() => void heat.refetch()} compact />
        ) : (
          <>
            {mode === 'image' && !canSnapshot ? <Banner tone="neutral">{t('heatmap.noSnapshotPermission')}</Banner> : null}
            <div className="heatmap-layout">
              <MediaStage src={background} aspectRatio={aspect} alt={mode === 'floor' ? t('heatmap.planAlt') : t('heatmap.snapshotAlt')} placeholder={null}>
                <HeatCanvas geo={geo} cells={data.cells} maxValue={data.max_value} opacity={opacity} label={t('heatmap.canvasLabel', { total: formatDuration(data.total_person_seconds, lang) })} />
              </MediaStage>
              <div className="stack-sm">
                <div className="heatmap-legend" aria-hidden="true">
                  <span className="heatmap-legend__bar" style={{ background: heatGradientCss() }} />
                  <span className="row-between text-xs muted">
                    <span>0</span>
                    <span>{formatDuration(max, lang)}</span>
                  </span>
                </div>
                <p className="text-xs muted">{t('heatmap.legend')}</p>
                <p className="text-sm">
                  {t('heatmap.totals', {
                    total: formatDuration(data.total_person_seconds, lang),
                    cells: formatNumber(activeCellCount(data.cells), lang),
                  })}
                </p>
                {hottest.length > 0 ? (
                  <div>
                    <div className="field__label">{t('heatmap.hottest')}</div>
                    <ol className="text-sm" style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                      {hottest.map((c) => {
                        const p = cellCenter(geo, c.ix, c.iy);
                        return (
                          <li key={`${c.ix}-${c.iy}`}>
                            {p.unit === 'm'
                              ? t('heatmap.cellMetres', { x: formatNumber(p.x, lang, { maximumFractionDigits: 1 }), y: formatNumber(p.y, lang, { maximumFractionDigits: 1 }) })
                              : t('heatmap.cellPercent', { x: formatNumber(p.x, lang), y: formatNumber(p.y, lang) })}{' '}
                            · {formatDuration(c.value, lang)}
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                ) : (
                  <p className="text-sm muted">{t('heatmap.empty')}</p>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

function HeatCanvas({ geo, cells, maxValue, opacity, label }: { geo: HeatGeometry; cells: HeatmapCells; maxValue: number; opacity: number; label: string }) {
  const [boxRef, size] = useElementSize<HTMLDivElement>();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const source = useMemo(() => {
    if (typeof document === 'undefined' || geo.gridW <= 0 || geo.gridH <= 0) return null;
    const off = document.createElement('canvas');
    off.width = geo.gridW;
    off.height = geo.gridH;
    const ctx = off.getContext('2d');
    if (!ctx) return null;
    const pixels = buildHeatPixels(geo.gridW, geo.gridH, cells, maxValue);
    const imageData = ctx.createImageData(geo.gridW, geo.gridH);
    imageData.data.set(pixels);
    ctx.putImageData(imageData, 0, 0);
    return off;
  }, [geo.gridW, geo.gridH, cells, maxValue]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || size.width === 0 || size.height === 0) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(size.width * dpr);
    canvas.height = Math.round(size.height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!source) return;
    const rect = gridPlacement(geo, canvas.width, canvas.height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(source, rect.x, rect.y, rect.width, rect.height);
  }, [source, size.width, size.height, geo]);

  return (
    <div ref={boxRef} className="heatmap-canvas" role="img" aria-label={label} style={{ opacity }}>
      <canvas ref={canvasRef} />
    </div>
  );
}

type HeatmapCells = Parameters<typeof buildHeatPixels>[2];
