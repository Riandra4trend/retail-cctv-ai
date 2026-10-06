/**
 * Event detail (CV-FR-83/84/85/97): metadata, snapshot + clip replay, review workflow, history,
 * comments, alert deliveries, label correction and export. Realtime updates of the event are
 * merged into the detail cache by the realtime provider.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useParams } from 'react-router-dom';
import { isApiError } from '@/api/client';
import { useEvent, useExportEvent } from '@/api/events';
import { useRuleCatalog } from '@/api/rules';
import type { EventDetail } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { EventStatusBadge, SeverityBadge } from '@/components/status';
import { Button, buttonClass } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError, Skeleton, SkeletonBlock } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { useToast } from '@/components/ui/Toast';
import { triggerDownload } from '@/lib/download';
import { errorMessage, errorTitle } from '@/lib/errors';
import { useRealtimeStores } from '@/realtime/RealtimeProvider';
import { EventCommentsCard, EventHistoryCard, LabelCorrectionCard } from './EventActivityCards';
import { AlertDeliveriesCard, EventMetadataCard } from './EventInfoCards';
import { EventMediaCard } from './EventMediaCard';
import { WorkflowActions } from './EventWorkflow';
import { eventTypeLabel } from './eventFormat';
import './events.css';

/** Poll the event while its snapshot or clip is still being processed. */
const MEDIA_POLL_MS = 10_000;

const hasPendingMedia = (e: EventDetail | undefined) => Boolean(e && (e.snapshot_status === 'pending' || e.clip_status === 'pending'));

/** Back link to the list, keeping the filters the user came from (passed as router state). */
function useBackToList(): string {
  const location = useLocation();
  const state: unknown = location.state;
  const search = state && typeof state === 'object' && 'eventsSearch' in state ? (state as { eventsSearch?: unknown }).eventsSearch : null;
  return typeof search === 'string' && search.startsWith('?') ? `/events${search}` : '/events';
}

function DetailSkeleton() {
  return (
    <div className="stack" aria-busy="true">
      <Skeleton width={180} height={14} />
      <Skeleton width="55%" height={28} />
      <div className="split">
        <div className="stack">
          <Card>
            <Skeleton height={220} />
          </Card>
          <Card>
            <SkeletonBlock lines={6} />
          </Card>
        </div>
        <Card>
          <SkeletonBlock lines={5} />
        </Card>
      </div>
    </div>
  );
}

export default function EventDetailPage() {
  const { eventId } = useParams();
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { can } = useMe();
  const toast = useToast();
  const backTo = useBackToList();
  const catalog = useRuleCatalog();
  const exportEvent = useExportEvent();
  const [workflowError, setWorkflowError] = useState<unknown>(null);

  const [pollMs, setPollMs] = useState<number | false>(false);
  const query = useEvent(eventId, { refetchInterval: pollMs });
  const event = query.data;
  const pending = hasPendingMedia(event);
  useEffect(() => setPollMs(pending ? MEDIA_POLL_MS : false), [pending]);

  useRealtimeStores(event ? [event.store_id] : []);

  const backCrumb = { label: t('nav.events'), to: backTo };

  if (query.isLoading) return <DetailSkeleton />;

  if (!event) {
    if (isApiError(query.error) && query.error.status === 404) {
      return (
        <>
          <PageHeader title={t('events.detail.notFoundTitle')} breadcrumbs={[backCrumb]} />
          <EmptyState
            icon="search"
            title={t('events.detail.notFoundTitle')}
            description={t('events.detail.notFoundBody')}
            action={
              <Link to={backTo} className={buttonClass('secondary', 'sm')}>
                <Icon name="chevronLeft" size={15} />
                {t('events.detail.backToList')}
              </Link>
            }
          />
        </>
      );
    }
    return (
      <>
        <PageHeader title={t('nav.events')} breadcrumbs={[backCrumb]} />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    );
  }

  const canManage = can('events.manage', event.store_id);
  const canExport = can('clips.export', event.store_id);
  const showLabel = canManage && Boolean(event.track_id) && Boolean(event.camera_id);

  const onExport = () =>
    exportEvent.mutate(event.id, {
      onSuccess: (signed) => {
        triggerDownload(signed.url, `event-${event.id}.zip`);
        toast.success(t('events.detail.exportReady'));
      },
      onError: (err) => toast.error(errorTitle(err, t), errorMessage(err, t)),
    });

  return (
    <div className="stack">
      <PageHeader
        breadcrumbs={[backCrumb, { label: event.title }]}
        title={event.title}
        description={
          <span className="row-wrap">
            <SeverityBadge severity={event.severity} />
            <EventStatusBadge status={event.status} />
            <span>
              {eventTypeLabel(event.type, catalog.data?.metrics, lang)} · {event.store_name}
            </span>
          </span>
        }
        actions={
          <>
            {canManage ? (
              <WorkflowActions event={event} onConflict={setWorkflowError} onRefetch={() => void query.refetch()} />
            ) : null}
            {canExport ? (
              <Button icon="download" onClick={onExport} loading={exportEvent.isPending}>
                {t('events.detail.export')}
              </Button>
            ) : null}
          </>
        }
      />

      {workflowError ? (
        <div className="stack-sm">
          <InlineError error={workflowError} />
          <p className="text-xs muted">{t('events.workflow.conflictHint')}</p>
        </div>
      ) : null}
      {query.isRefetchError ? <InlineError error={query.error} /> : null}

      <div className="split">
        <div className="stack">
          <EventMediaCard event={event} />
          <EventMetadataCard event={event} />
          <AlertDeliveriesCard event={event} />
        </div>
        <div className="stack">
          {!canManage ? <p className="text-sm muted events-readonly">{t('events.detail.readOnly')}</p> : null}
          {showLabel && event.camera_id && event.track_id ? (
            <LabelCorrectionCard event={event} cameraId={event.camera_id} trackId={event.track_id} />
          ) : null}
          <EventHistoryCard event={event} />
          <EventCommentsCard event={event} />
        </div>
      </div>
    </div>
  );
}
