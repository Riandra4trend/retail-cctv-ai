/**
 * Zone editor (CV-FR-10..15): pick a camera of the selected store (synced to `?camera=`), draw
 * and edit zones on its masked snapshot, browse version history and reuse zone templates.
 */
import { useCallback, useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router-dom';
import { useCameras } from '@/api/cameras';
import type { Camera } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { buttonClass } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton, SkeletonBlock } from '@/components/ui/Feedback';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ZoneEditor } from './ZoneEditor';
import './zones.css';

const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
const byName = (a: Camera, b: Camera) => collator.compare(a.name, b.name);

export default function ZonesPage() {
  const { t } = useTranslation();
  const { can } = useMe();
  const { storeId, store } = useStoreContext();
  const camerasQuery = useCameras(storeId);
  const [searchParams, setSearchParams] = useSearchParams();
  const paramId = searchParams.get('camera');

  const cameras = useMemo(() => [...(camerasQuery.data ?? [])].sort(byName), [camerasQuery.data]);
  const camera = cameras.find((c) => c.id === paramId) ?? cameras[0] ?? null;

  // Drop a `?camera=` that does not belong to this store (e.g. after switching stores).
  useEffect(() => {
    if (!paramId || !camerasQuery.data || camerasQuery.data.some((c) => c.id === paramId)) return;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('camera');
        return next;
      },
      { replace: true },
    );
  }, [paramId, camerasQuery.data, setSearchParams]);

  const selectCamera = useCallback(
    (id: string) =>
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev);
        next.set('camera', id);
        return next;
      }),
    [setSearchParams],
  );

  const header = <PageHeader title={t('nav.zones')} description={t('zones.description')} />;

  if (!storeId) {
    return (
      <>
        {header}
        <Card>
          <EmptyState icon="store" title={t('zones.noStore.title')} description={t('zones.noStore.body')} />
        </Card>
      </>
    );
  }

  if (camerasQuery.isLoading) {
    return (
      <>
        {header}
        <div className="editor-layout">
          <Card>
            <div className="stack">
              <Skeleton height={36} width="50%" />
              <Skeleton height={320} />
            </div>
          </Card>
          <Card>
            <SkeletonBlock lines={6} />
          </Card>
        </div>
      </>
    );
  }

  if (camerasQuery.isError && !camerasQuery.data) {
    return (
      <>
        {header}
        <Card>
          <ErrorState error={camerasQuery.error} onRetry={() => void camerasQuery.refetch()} />
        </Card>
      </>
    );
  }

  if (!camera) {
    return (
      <>
        {header}
        <Card>
          <EmptyState
            icon="camera"
            title={t('zones.noCameras.title')}
            description={t('zones.noCameras.body')}
            action={
              can('cameras.manage', storeId) ? (
                <Link to="/cameras" className={buttonClass('primary')}>
                  {t('zones.noCameras.action')}
                </Link>
              ) : undefined
            }
          />
        </Card>
      </>
    );
  }

  return (
    <>
      {header}
      <ZoneEditor
        key={camera.id}
        camera={camera}
        cameras={cameras}
        storeId={storeId}
        storeName={store?.name ?? null}
        canManage={can('zones.manage', storeId)}
        onCameraChange={selectCamera}
      />
    </>
  );
}
