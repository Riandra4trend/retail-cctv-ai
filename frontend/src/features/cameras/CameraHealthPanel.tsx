/** Camera health (CV-FR-05): status, flags and image metrics, plus "reset reference" after a move. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useResetCameraReference } from '@/api/cameras';
import { useHealthCameras } from '@/api/admin';
import type { Camera } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { RelativeTime } from '@/components/DateTime';
import { CameraStatusBadge, HealthFlagBadges } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, SkeletonBlock } from '@/components/ui/Feedback';
import { Card, DescriptionList } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { EMPTY, formatNumber, formatRatio } from '@/lib/format';
import { formatFps, formatResolution } from './cameraFormat';

export function CameraHealthPanel({ camera, canManage }: { camera: Camera; canManage: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const { can } = useMe();
  const canViewHealth = can('health.view', camera.store_id);
  const health = useHealthCameras([camera.store_id], { enabled: canViewHealth });
  const reset = useResetCameraReference();
  const [confirm, setConfirm] = useState(false);
  const row = health.data?.find((r) => r.camera_id === camera.id) ?? null;
  const moved = camera.health_flags.includes('moved') || row?.flags.includes('moved');

  const num = (v: number | null | undefined, digits = 1) => (v === null || v === undefined ? EMPTY : formatNumber(v, lang, { maximumFractionDigits: digits }));

  return (
    <div className="grid-2">
      <Card title={t('cameras.health.status')}>
        <DescriptionList
          items={[
            { label: t('common.status'), value: <CameraStatusBadge status={row?.status ?? camera.status} /> },
            { label: t('cameras.health.flags'), value: (row?.flags ?? camera.health_flags).length ? <HealthFlagBadges flags={row?.flags ?? camera.health_flags} /> : t('cameras.health.noFlags') },
            { label: t('cameras.fields.inputFps'), value: formatFps(row?.input_fps ?? camera.input_fps, lang) },
            { label: t('cameras.fields.analysisFps'), value: `${formatFps(row?.analysis_fps ?? camera.analysis_fps_actual, lang)} / ${formatFps(camera.analysis_fps, lang)}` },
            { label: t('cameras.fields.resolution'), value: formatResolution(row?.width ?? camera.width, row?.height ?? camera.height) },
            { label: t('cameras.fields.lastFrame'), value: <RelativeTime value={row?.last_frame_at ?? camera.last_frame_at} storeId={camera.store_id} /> },
          ]}
        />
      </Card>
      <Card title={t('cameras.health.metrics')} subtitle={t('cameras.health.metricsHint')}>
        {!canViewHealth ? (
          <p className="text-sm muted">{t('cameras.health.noPermission')}</p>
        ) : health.isLoading ? (
          <SkeletonBlock lines={4} />
        ) : !row ? (
          <p className="text-sm muted">{health.isError ? t('cameras.health.loadFailed') : t('cameras.health.noData')}</p>
        ) : (
          <DescriptionList
            items={[
              { label: t('cameras.health.brightness'), value: `${num(row.brightness, 0)} / 255` },
              { label: t('cameras.health.sharpness'), value: num(row.sharpness, 0) },
              { label: t('cameras.health.drift'), value: row.drift_score === null ? EMPTY : formatRatio(row.drift_score, lang) },
              { label: t('cameras.health.reconnects'), value: num(row.reconnects, 0) },
              { label: t('cameras.health.error'), value: row.error ?? t('cameras.health.noError'), hidden: !row.error },
            ]}
          />
        )}
      </Card>
      <Card title={t('cameras.health.reference')} className="span-2">
        <div className="stack">
          {moved ? (
            <Banner tone="warning" icon="move" title={t('cameras.health.movedTitle')}>
              {t('cameras.health.movedBody')}
            </Banner>
          ) : null}
          <p className="text-sm muted">{t('cameras.health.referenceHint')}</p>
          {canManage ? (
            <div>
              <Button icon="refresh" onClick={() => setConfirm(true)} loading={reset.isPending}>
                {t('cameras.health.resetReference')}
              </Button>
            </div>
          ) : null}
        </div>
      </Card>
      <ConfirmDialog
        open={confirm}
        variant="primary"
        title={t('cameras.health.resetTitle')}
        message={t('cameras.health.resetBody')}
        confirmLabel={t('cameras.health.resetReference')}
        loading={reset.isPending}
        error={reset.error}
        onConfirm={() =>
          reset.mutate(camera.id, {
            onSuccess: (res) => {
              setConfirm(false);
              if (res.ok) toast.success(t('cameras.health.resetDone'));
              else toast.warning(t('cameras.health.resetNotApplied'));
            },
          })
        }
        onCancel={() => setConfirm(false)}
      />
    </div>
  );
}
