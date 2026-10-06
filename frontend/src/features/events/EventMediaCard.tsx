/**
 * Event snapshot and clip replay (CV-FR-83/97). Signed URLs are only requested when the media is
 * `ready` and the user holds `clips.view`; every request is audit-logged by the server.
 */
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError, resolveMediaUrl } from '@/api/client';
import { useEventMedia } from '@/api/events';
import type { Event, MediaKind } from '@/api/types';
import { useMe } from '@/auth/MeProvider';
import { AuditNotice } from '@/components/misc';
import { MediaStatusBadge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { ErrorState, LockedState, Skeleton } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';

/** Poll interval while a `ready` media URL still answers 404 (not stored yet). */
const NOT_READY_POLL_MS = 10_000;

const isNotFound = (error: unknown) => isApiError(error) && error.status === 404;

function MediaState({ icon, title, body, busy, action }: { icon: string; title: ReactNode; body?: ReactNode; busy?: boolean; action?: ReactNode }) {
  return (
    <div className="events-frame__state" role={busy ? 'status' : undefined}>
      {busy ? <span className="spinner" aria-hidden="true" /> : <Icon name={icon} size={22} />}
      <span className="strong">{title}</span>
      {body ? <span className="text-xs">{body}</span> : null}
      {action}
    </div>
  );
}

/** Signed URL for one media kind, polling while the server says "not ready" (404). */
function useMediaUrl(event: Event, kind: MediaKind) {
  const status = kind === 'clip' ? event.clip_status : event.snapshot_status;
  const ready = status === 'ready';
  const [notReady, setNotReady] = useState(false);
  const query = useEventMedia(event.id, kind, { enabled: ready, refetchInterval: notReady ? NOT_READY_POLL_MS : false });
  const nowNotReady = ready && isNotFound(query.error);
  if (nowNotReady !== notReady) setNotReady(nowNotReady);
  return { status, ready, query, notReady: nowNotReady, url: query.data ? resolveMediaUrl(query.data.url) : null };
}

function MediaPanel({ kind, event, children }: { kind: MediaKind; event: Event; children: ReactNode }) {
  const { t } = useTranslation();
  const status = kind === 'clip' ? event.clip_status : event.snapshot_status;
  return (
    <figure className="events-media-panel">
      <figcaption className="events-media-panel__head">
        <span className="strong">{kind === 'clip' ? t('events.media.clip') : t('events.media.snapshot')}</span>
        <MediaStatusBadge status={status} size="sm" />
      </figcaption>
      {children}
    </figure>
  );
}

function SnapshotView({ event }: { event: Event }) {
  const { t } = useTranslation();
  const { status, query, notReady, url } = useMediaUrl(event, 'snapshot');
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  let content: ReactNode;
  if (status === 'pending' || notReady) {
    content = <MediaState icon="clock" busy title={t('events.media.processing')} body={t('events.media.processingBody')} />;
  } else if (status === 'failed') {
    content = <MediaState icon="alertCircle" title={t('events.media.snapshotFailed')} />;
  } else if (status === 'none') {
    content = <MediaState icon="image" title={t('events.media.noSnapshot')} />;
  } else if (query.isLoading) {
    content = <Skeleton height="100%" radius={0} />;
  } else if (query.isError && !query.data) {
    content = <ErrorState compact error={query.error} onRetry={() => void query.refetch()} />;
  } else if (url && failedUrl === url) {
    content = (
      <MediaState
        icon="alertCircle"
        title={t('events.media.loadFailed')}
        action={
          <Button
            size="sm"
            icon="refresh"
            onClick={() => {
              setFailedUrl(null);
              void query.refetch();
            }}
          >
            {t('common.retry')}
          </Button>
        }
      />
    );
  } else if (url) {
    return (
      <div className="events-frame events-frame--media">
        <img src={url} alt={t('events.media.snapshotAlt', { title: event.title })} onError={() => setFailedUrl(url)} />
      </div>
    );
  }
  return (
    <div className="events-frame">
      <div className="events-frame__content">{content}</div>
    </div>
  );
}

function ClipView({ event }: { event: Event }) {
  const { t } = useTranslation();
  const { status, query, notReady, url } = useMediaUrl(event, 'clip');
  // Same cache entry as the snapshot view: used as the poster frame, no extra request.
  const poster = useEventMedia(event.id, 'snapshot', { enabled: event.snapshot_status === 'ready' });
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  let content: ReactNode;
  if (status === 'pending' || notReady) {
    content = <MediaState icon="clock" busy title={t('events.media.processing')} body={t('events.media.processingBody')} />;
  } else if (status === 'failed') {
    content = <MediaState icon="alertCircle" title={t('events.media.clipFailed')} />;
  } else if (status === 'none') {
    content = <MediaState icon="film" title={t('events.media.noClip')} />;
  } else if (query.isLoading) {
    content = <Skeleton height="100%" radius={0} />;
  } else if (query.isError && !query.data) {
    content = <ErrorState compact error={query.error} onRetry={() => void query.refetch()} />;
  } else if (url && failedUrl === url) {
    content = (
      <MediaState
        icon="alertCircle"
        title={t('events.media.playFailed')}
        action={
          <Button
            size="sm"
            icon="refresh"
            onClick={() => {
              setFailedUrl(null);
              void query.refetch();
            }}
          >
            {t('common.retry')}
          </Button>
        }
      />
    );
  } else if (url) {
    return (
      <div className="events-frame events-frame--media">
        <video
          controls
          preload="metadata"
          playsInline
          src={url}
          poster={poster.data ? resolveMediaUrl(poster.data.url) : undefined}
          aria-label={t('events.media.clipLabel', { title: event.title })}
          onError={() => setFailedUrl(url)}
        >
          {t('events.media.videoUnsupported')}
        </video>
      </div>
    );
  }
  return (
    <div className="events-frame">
      <div className="events-frame__content">{content}</div>
    </div>
  );
}

export function EventMediaCard({ event }: { event: Event }) {
  const { t } = useTranslation();
  const { can } = useMe();

  if (!can('clips.view', event.store_id)) {
    return (
      <Card title={t('events.media.title')}>
        <LockedState title={t('events.media.lockedTitle')} description={t('events.media.lockedBody')} />
      </Card>
    );
  }

  return (
    <Card title={t('events.media.title')}>
      <div className="events-media-grid">
        <MediaPanel kind="snapshot" event={event}>
          <SnapshotView event={event} />
        </MediaPanel>
        <MediaPanel kind="clip" event={event}>
          <ClipView event={event} />
        </MediaPanel>
      </div>
      <div className="mt-3">
        <AuditNotice>{t('events.media.audited')}</AuditNotice>
      </div>
    </Card>
  );
}
