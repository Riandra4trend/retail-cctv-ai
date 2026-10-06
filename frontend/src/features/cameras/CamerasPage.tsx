/**
 * Cameras of the selected store (CV-FR-01/02/05): connection status, frame rates, resolution,
 * last frame, health flags, floor and calibration, with add / edit / delete. Status changes
 * arrive through the realtime `camera_status` cache patches.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useCameras } from '@/api/cameras';
import { useFloors } from '@/api/org';
import type { Camera } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { RelativeTime } from '@/components/DateTime';
import { Badge, CameraStatusBadge, HealthFlagBadges } from '@/components/status';
import { Button, buttonClass, IconButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, SkeletonTable } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { EMPTY } from '@/lib/format';
import { AddCameraModal } from './AddCameraModal';
import { floorLabel, formatFps, formatResolution, statusCounts } from './cameraFormat';
import { DeleteCameraDialog } from './DeleteCameraDialog';
import { EditCameraModal } from './EditCameraModal';
import './cameras.css';

export default function CamerasPage() {
  const { t } = useTranslation();
  const { storeId, store } = useStoreContext();
  const { can } = useMe();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Camera | null>(null);
  const [deleting, setDeleting] = useState<Camera | null>(null);

  if (!storeId) {
    return (
      <>
        <PageHeader title={t('cameras.title')} />
        <EmptyState icon="store" title={t('cameras.noStore.title')} description={t('cameras.noStore.body')} />
      </>
    );
  }

  const canManage = can('cameras.manage', storeId);

  return (
    <>
      <PageHeader
        title={t('cameras.title')}
        description={t('cameras.description', { store: store?.name ?? '' })}
        actions={
          canManage ? (
            <Button variant="primary" icon="plus" onClick={() => setAdding(true)}>
              {t('cameras.addCamera')}
            </Button>
          ) : null
        }
      />
      <CameraTable
        storeId={storeId}
        canManage={canManage}
        onAdd={() => setAdding(true)}
        onEdit={setEditing}
        onDelete={setDeleting}
      />
      {canManage ? <AddCameraModal open={adding} storeId={storeId} onClose={() => setAdding(false)} /> : null}
      <EditCameraModal camera={editing} onClose={() => setEditing(null)} />
      <DeleteCameraDialog camera={deleting} onClose={() => setDeleting(null)} />
    </>
  );
}

function CameraTable({
  storeId,
  canManage,
  onAdd,
  onEdit,
  onDelete,
}: {
  storeId: string;
  canManage: boolean;
  onAdd: () => void;
  onEdit: (camera: Camera) => void;
  onDelete: (camera: Camera) => void;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const camerasQ = useCameras(storeId);
  const floorsQ = useFloors(storeId);
  const cameras = camerasQ.data;
  const counts = useMemo(() => statusCounts(cameras ?? []), [cameras]);

  if (camerasQ.isLoading) {
    return (
      <Card flush>
        <SkeletonTable rows={5} columns={6} />
      </Card>
    );
  }
  if (!cameras) {
    return (
      <Card>
        <ErrorState error={camerasQ.error} onRetry={() => void camerasQ.refetch()} />
      </Card>
    );
  }
  if (cameras.length === 0) {
    return (
      <Card>
        <EmptyState
          icon="camera"
          title={t('cameras.empty.title')}
          description={t('cameras.empty.body')}
          action={
            canManage ? (
              <Button variant="primary" icon="plus" onClick={onAdd}>
                {t('cameras.addCamera')}
              </Button>
            ) : null
          }
        />
      </Card>
    );
  }

  return (
    <Card
      flush
      title={t('cameras.listTitle', { count: cameras.length })}
      subtitle={
        <span aria-live="polite" aria-atomic="true">
          {t('cameras.summary', { online: counts.online, degraded: counts.degraded, offline: counts.offline })}
        </span>
      }
    >
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">{t('cameras.columns.name')}</th>
              <th scope="col">{t('cameras.columns.status')}</th>
              <th scope="col">{t('cameras.columns.fps')}</th>
              <th scope="col">{t('cameras.columns.resolution')}</th>
              <th scope="col">{t('cameras.columns.lastFrame')}</th>
              <th scope="col">{t('cameras.columns.health')}</th>
              <th scope="col">{t('cameras.columns.enabled')}</th>
              <th scope="col">{t('cameras.columns.floor')}</th>
              <th scope="col">{t('cameras.columns.calibrated')}</th>
              <th scope="col" className="num">
                <span className="sr-only">{t('cameras.columns.actions')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {cameras.map((c) => {
              const floor = floorLabel(floorsQ.data, c.floor_id);
              return (
                <tr key={c.id}>
                  <td>
                    <div className="cameras-name">
                      <Link to={`/cameras/${c.id}`} className="strong">
                        {c.name}
                      </Link>
                      <span className="cameras-url" title={c.stream_url_masked}>
                        {c.stream_url_masked}
                      </span>
                    </div>
                  </td>
                  <td>
                    <CameraStatusBadge status={c.status} size="sm" />
                  </td>
                  <td className="nowrap">
                    <div className="nums">{t('cameras.fpsInput', { value: formatFps(c.input_fps, lang) })}</div>
                    <div className="cameras-sub nums">
                      {t('cameras.fpsAnalysis', { actual: formatFps(c.analysis_fps_actual, lang), target: formatFps(c.analysis_fps, lang) })}
                    </div>
                  </td>
                  <td className="nowrap">
                    <div className="nums">{formatResolution(c.width, c.height)}</div>
                    <div className="cameras-sub">{c.codec ?? EMPTY}</div>
                  </td>
                  <td className="nowrap">
                    <RelativeTime value={c.last_frame_at} storeId={c.store_id} />
                  </td>
                  <td>
                    {c.health_flags.length > 0 ? (
                      <HealthFlagBadges flags={c.health_flags} />
                    ) : (
                      <span className="text-xs muted">{c.status === 'online' || c.status === 'degraded' ? t('cameras.noIssues') : EMPTY}</span>
                    )}
                  </td>
                  <td>
                    {c.enabled ? (
                      <Badge tone="success" icon="check" size="sm">
                        {t('common.yes')}
                      </Badge>
                    ) : (
                      <Badge icon="minus" size="sm">
                        {t('common.no')}
                      </Badge>
                    )}
                  </td>
                  <td>{floor ?? <span className="muted">{EMPTY}</span>}</td>
                  <td>
                    {c.calibration ? (
                      <Badge tone="success" icon="check" size="sm">
                        {t('common.yes')}
                      </Badge>
                    ) : (
                      <Badge tone="outline" icon="minus" size="sm">
                        {t('common.no')}
                      </Badge>
                    )}
                  </td>
                  <td className="num">
                    <div className="row" style={{ justifyContent: 'flex-end', gap: 2 }}>
                      {canManage ? <IconButton icon="edit" size="sm" label={t('cameras.actions.edit', { name: c.name })} onClick={() => onEdit(c)} /> : null}
                      <Link
                        to={`/cameras/${c.id}`}
                        className={buttonClass('ghost', 'sm', 'btn--icon')}
                        aria-label={t('cameras.actions.open', { name: c.name })}
                        title={t('cameras.actions.open', { name: c.name })}
                      >
                        <Icon name="chevronRight" size={15} />
                      </Link>
                      {canManage ? (
                        <IconButton icon="trash" size="sm" label={t('cameras.actions.delete', { name: c.name })} onClick={() => onDelete(c)} />
                      ) : null}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
