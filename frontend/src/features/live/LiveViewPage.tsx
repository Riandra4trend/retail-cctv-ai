/**
 * Live view (CV-FR-90): 1 / 2×2 / 3×3 camera grid (each tile its own `/live/{camera_id}`
 * WebSocket), focus view, overlay toggles, pagination. Sockets pause while the tab is hidden.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useCameras } from '@/api/cameras';
import { useStoreContext } from '@/app/StoreProvider';
import { AuditNotice } from '@/components/misc';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { SegmentedControl } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { usePageVisible, usePersistentState } from '@/lib/hooks';
import { STORAGE_KEYS } from '@/lib/storage';
import { LiveTile } from './LiveTile';
import {
  clampPage,
  DEFAULT_LAYOUT,
  DEFAULT_OVERLAYS,
  FOCUS_PROFILE,
  pageAfterLayoutChange,
  pageCount,
  pageItems,
  parseLayout,
  parseOverlays,
  sortCameras,
  STREAM_PROFILES,
  tilesFor,
  type LiveLayout,
  type OverlayToggles,
} from './liveStream';
import './live.css';

export default function LiveViewPage() {
  const { t } = useTranslation();
  const { storeId } = useStoreContext();
  const camerasQuery = useCameras(storeId);
  const visible = usePageVisible();
  const [storedLayout, setStoredLayout] = usePersistentState<string>(STORAGE_KEYS.liveLayout, DEFAULT_LAYOUT);
  const [storedOverlays, setStoredOverlays] = usePersistentState<OverlayToggles>(STORAGE_KEYS.liveOverlays, DEFAULT_OVERLAYS);
  const layout = parseLayout(storedLayout);
  const overlays = parseOverlays(storedOverlays);
  const [page, setPage] = useState(0);
  const [focusId, setFocusId] = useState<string | null>(null);

  const cameras = useMemo(() => sortCameras(camerasQuery.data ?? []), [camerasQuery.data]);
  const perPage = tilesFor(layout);
  const pages = pageCount(cameras.length, perPage);
  const current = clampPage(page, cameras.length, perPage);
  const focused = focusId ? (cameras.find((c) => c.id === focusId) ?? null) : null;
  const shown = focused ? [focused] : pageItems(cameras, current, perPage);

  const changeLayout = (next: LiveLayout) => {
    setPage((p) => pageAfterLayoutChange(p, perPage, tilesFor(next)));
    setStoredLayout(next);
    setFocusId(null);
  };
  const toggle = (key: keyof OverlayToggles) => setStoredOverlays({ ...overlays, [key]: !overlays[key] });

  const header = (
    <PageHeader
      title={t('nav.live')}
      description={t('live.description')}
      actions={<AuditNotice>{t('live.audited')}</AuditNotice>}
    />
  );

  if (!storeId) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('live.noStore')} />
      </>
    );
  }

  if (camerasQuery.isLoading) {
    return (
      <>
        {header}
        <div className="live-grid live-grid--4">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} height={220} />
          ))}
        </div>
      </>
    );
  }

  if (!camerasQuery.data) {
    return (
      <>
        {header}
        <Card>
          <ErrorState error={camerasQuery.error} onRetry={() => void camerasQuery.refetch()} />
        </Card>
      </>
    );
  }

  if (cameras.length === 0) {
    return (
      <>
        {header}
        <Card>
          <EmptyState icon="camera" title={t('live.noCameras.title')} description={t('live.noCameras.body')} />
        </Card>
      </>
    );
  }

  const profile = focused ? FOCUS_PROFILE : STREAM_PROFILES[layout];
  const gridClass = focused ? 'live-grid--1' : `live-grid--${layout}`;

  return (
    <>
      {header}
      <div className="editor-toolbar live-toolbar">
        {focused ? (
          <Button icon="chevronLeft" onClick={() => setFocusId(null)}>
            {t('live.backToGrid')}
          </Button>
        ) : (
          <SegmentedControl<LiveLayout>
            label={t('live.layout')}
            value={layout}
            onChange={changeLayout}
            options={[
              { value: '1', label: t('live.layouts.one'), icon: <Icon name="grid1" size={15} /> },
              { value: '4', label: t('live.layouts.four'), icon: <Icon name="grid4" size={15} /> },
              { value: '9', label: t('live.layouts.nine'), icon: <Icon name="grid9" size={15} /> },
            ]}
          />
        )}
        <div className="row-wrap" role="group" aria-label={t('live.overlays')}>
          {(['zones', 'boxes', 'labels'] as const).map((key) => (
            <button key={key} type="button" className="chip" aria-pressed={overlays[key]} onClick={() => toggle(key)}>
              <Icon name={overlays[key] ? 'eye' : 'eyeOff'} size={14} />
              {t(`live.overlay.${key}`)}
            </button>
          ))}
        </div>
        <div className="grow" />
        {!focused && pages > 1 ? (
          <nav className="row" aria-label={t('live.pagination')}>
            <Button size="sm" icon="chevronLeft" disabled={current === 0} onClick={() => setPage(current - 1)}>
              {t('common.previous')}
            </Button>
            <span className="text-sm muted nums">{t('live.page', { page: current + 1, pages })}</span>
            <Button size="sm" iconRight="chevronRight" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>
              {t('common.next')}
            </Button>
          </nav>
        ) : null}
      </div>
      {!visible ? (
        <p className="text-xs muted mb-2" role="status">
          {t('live.pausedHidden')}
        </p>
      ) : null}
      <div className={`live-grid ${gridClass}`}>
        {shown.map((camera) => (
          <LiveTile
            key={camera.id}
            camera={camera}
            profile={profile}
            toggles={overlays}
            paused={!visible}
            focused={focused?.id === camera.id}
            onFocus={setFocusId}
          />
        ))}
      </div>
      <p className="editor-hint">{t('live.privacy')}</p>
    </>
  );
}
