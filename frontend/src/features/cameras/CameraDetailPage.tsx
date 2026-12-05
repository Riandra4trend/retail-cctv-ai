/**
 * Camera detail (CV-FR-01..05): overview, privacy masks, floor calibration and health tabs
 * (synced to `?tab=`).
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useCamera, useCameras } from '@/api/cameras';
import { useFloors } from '@/api/org';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { DateTime, RelativeTime } from '@/components/DateTime';
import { MediaStage } from '@/components/editor/MediaStage';
import { useCameraImage } from '@/components/editor/useCameraImage';
import { CameraStatusBadge, HealthFlagBadges } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { Card, DescriptionList, PageHeader, Tabs, tabPanelProps } from '@/components/ui/Layout';
import { formatNumber, NOT_SET } from '@/lib/format';
import { CalibrationPanel } from './CalibrationPanel';
import { CameraHealthPanel } from './CameraHealthPanel';
import { aspectOf, floorLabel, formatFps, formatResolution } from './cameraFormat';
import { DeleteCameraDialog } from './DeleteCameraDialog';
import { EditCameraModal } from './EditCameraModal';
import { PrivacyMasksPanel } from './PrivacyMasksPanel';
import './camera-detail.css';

const TABS = ['overview', 'privacy', 'calibration', 'health'] as const;
type TabId = (typeof TABS)[number];

export default function CameraDetailPage() {
  const { t } = useTranslation();
  const { cameraId } = useParams<{ cameraId: string }>();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { can } = useMe();
  const query = useCamera(cameraId);
  const camera = query.data;
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const tabParam = params.get('tab');
  const tab: TabId = TABS.includes(tabParam as TabId) ? (tabParam as TabId) : 'overview';
  const setTab = (id: TabId) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (id === 'overview') next.delete('tab');
        else next.set('tab', id);
        return next;
      },
      { replace: true },
    );

  const crumbs = [{ label: t('nav.cameras'), to: '/cameras' }, { label: camera?.name ?? t('common.loading') }];

  if (query.isLoading) {
    return (
      <>
        <PageHeader title={t('common.loading')} breadcrumbs={crumbs} />
        <Card>
          <SkeletonBlock lines={6} />
        </Card>
      </>
    );
  }
  if (!camera) {
    return (
      <>
        <PageHeader title={t('nav.cameras')} breadcrumbs={[{ label: t('nav.cameras'), to: '/cameras' }]} />
        <Card>
          {query.error && (query.error as { status?: number }).status === 404 ? (
            <EmptyState icon="camera" title={t('cameras.detail.notFoundTitle')} description={t('cameras.detail.notFoundBody')} />
          ) : (
            <ErrorState error={query.error} onRetry={() => void query.refetch()} />
          )}
        </Card>
      </>
    );
  }

  const canManage = can('cameras.manage', camera.store_id);

  return (
    <>
      <PageHeader
        title={camera.name}
        breadcrumbs={crumbs}
        description={<CameraStatusBadge status={camera.status} />}
        actions={
          canManage ? (
            <>
              <Button icon="edit" onClick={() => setEditing(true)}>
                {t('cameras.actions.edit')}
              </Button>
              <Button variant="ghost" icon="trash" onClick={() => setDeleting(true)}>
                {t('cameras.actions.delete')}
              </Button>
            </>
          ) : null
        }
      />
      <div className="stack">
        <Tabs<TabId>
          label={t('cameras.detail.tabs')}
          idPrefix="camera-tab"
          value={tab}
          onChange={setTab}
          tabs={[
            { id: 'overview', label: t('cameras.detail.overview'), icon: 'info' },
            { id: 'privacy', label: t('cameras.detail.privacy'), icon: 'eyeOff' },
            { id: 'calibration', label: t('cameras.detail.calibration'), icon: 'ruler' },
            { id: 'health', label: t('cameras.detail.health'), icon: 'activity' },
          ]}
        />
        <div {...tabPanelProps('camera-tab', tab)}>
          {tab === 'overview' ? <Overview cameraId={camera.id} /> : null}
          {tab === 'privacy' ? <PrivacyMasksPanel key={camera.id} camera={camera} canManage={canManage} /> : null}
          {tab === 'calibration' ? <CalibrationPanel key={camera.id} camera={camera} canManage={canManage} /> : null}
          {tab === 'health' ? <CameraHealthPanel camera={camera} canManage={canManage} /> : null}
        </div>
      </div>
      <EditCameraModal camera={editing ? camera : null} onClose={() => setEditing(false)} />
      <DeleteCameraDialog camera={deleting ? camera : null} onClose={() => setDeleting(false)} onDeleted={() => navigate('/cameras', { replace: true })} />
    </>
  );
}

function Overview({ cameraId }: { cameraId: string }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const camera = useCamera(cameraId).data;
  const floors = useFloors(camera?.store_id);
  const siblings = useCameras(camera?.store_id);
  const image = useCameraImage(cameraId);
  if (!camera) return null;
  const overlapNames = camera.overlaps_with.map((id) => siblings.data?.find((c) => c.id === id)?.name ?? id);
  return (
    <div className="split">
      <Card title={t('cameras.detail.settings')}>
        <DescriptionList
          items={[
            { label: t('common.status'), value: <CameraStatusBadge status={camera.status} /> },
            { label: t('cameras.form.streamUrl'), value: <span className="mono break-all text-sm">{camera.stream_url_masked}</span> },
            { label: t('cameras.form.enabled'), value: camera.enabled ? t('common.yes') : t('common.no') },
            { label: t('cameras.fields.analysisFps'), value: `${formatFps(camera.analysis_fps_actual, lang)} / ${formatFps(camera.analysis_fps, lang)}` },
            { label: t('cameras.fields.inputFps'), value: formatFps(camera.input_fps, lang) },
            { label: t('cameras.fields.resolution'), value: formatResolution(camera.width, camera.height) },
            { label: t('cameras.fields.codec'), value: camera.codec ?? NOT_SET },
            { label: t('cameras.fields.lastFrame'), value: <RelativeTime value={camera.last_frame_at} storeId={camera.store_id} /> },
            { label: t('cameras.form.floor'), value: floorLabel(floors.data, camera.floor_id) ?? t('cameras.form.noFloor') },
            { label: t('cameras.form.ptz'), value: camera.ptz ? t('common.yes') : t('common.no') },
            { label: t('cameras.detail.onvif'), value: camera.onvif_xaddr ? <span className="mono break-all text-sm">{camera.onvif_xaddr}</span> : NOT_SET },
            { label: t('cameras.form.overlaps'), value: overlapNames.length ? overlapNames.join(', ') : t('cameras.form.overlapsNone') },
            { label: t('cameras.health.flags'), value: camera.health_flags.length ? <HealthFlagBadges flags={camera.health_flags} /> : t('cameras.health.noFlags') },
            {
              label: t('cameras.columns.calibrated'),
              value: camera.calibration
                ? t('cameras.detail.calibratedValue', { rmse: formatNumber(camera.calibration.rmse_m, lang, { maximumFractionDigits: 2 }) })
                : t('cameras.calibration.notCalibrated'),
            },
            { label: t('cameras.masks.title'), value: formatNumber(camera.privacy_masks.length, lang) },
            { label: t('cameras.detail.updated'), value: <DateTime value={camera.updated_at} storeId={camera.store_id} /> },
          ]}
        />
      </Card>
      <Card
        title={t('cameras.detail.snapshot')}
        actions={
          <Button size="sm" variant="ghost" icon="refresh" onClick={image.refetch} loading={image.isLoading}>
            {t('cameras.refreshSnapshot')}
          </Button>
        }
      >
        <MediaStage
          src={image.url}
          aspectRatio={aspectOf([image.width, image.height], [camera.width, camera.height])}
          alt={t('cameras.masks.snapshotAlt', { camera: camera.name })}
          loading={image.isLoading}
          error={image.error}
          onRetry={image.refetch}
        />
        <p className="editor-hint">{t('cameras.detail.snapshotHint')}</p>
      </Card>
    </div>
  );
}
