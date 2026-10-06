/**
 * Event rows: a list of cards whose title link stretches over the whole row, so the row is one
 * keyboard stop and screen readers hear the title as the link name. Collapses to stacked cards
 * on small screens.
 */
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { Event, MediaKind, MediaStatus } from '@/api/types';
import { useLanguage } from '@/app/language';
import { DateTime } from '@/components/DateTime';
import { EventStatusBadge, SeverityBadge } from '@/components/status';
import { Skeleton } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { formatDuration } from '@/lib/format';

export function MediaIndicator({ kind, status }: { kind: MediaKind; status: MediaStatus }) {
  const { t } = useTranslation();
  if (status === 'none') return null;
  const statusLabel = t(`enums.mediaStatus.${status}`);
  const label = kind === 'clip' ? t('events.list.clipStatus', { status: statusLabel }) : t('events.list.snapshotStatus', { status: statusLabel });
  return (
    <span className={`events-media events-media--${status}`} title={label}>
      <Icon name={kind === 'clip' ? 'film' : 'image'} size={15} />
      {status === 'pending' ? <Icon name="clock" size={11} /> : null}
      {status === 'failed' ? <Icon name="x" size={11} /> : null}
      <span className="sr-only">{label}</span>
    </span>
  );
}

function CommentCount({ count }: { count: number }) {
  const { t } = useTranslation();
  if (count <= 0) return null;
  const label = t('events.list.comments', { count });
  return (
    <span className="events-media" title={label}>
      <Icon name="chat" size={15} />
      <span aria-hidden="true" className="nums">
        {count}
      </span>
      <span className="sr-only">{label}</span>
    </span>
  );
}

export interface EventLinkState {
  /** List query string to return to (`?status=new`). */
  eventsSearch: string;
}

export function EventRow({ event, showStore, highlighted, linkState }: { event: Event; showStore: boolean; highlighted: boolean; linkState?: EventLinkState }) {
  const { lang } = useLanguage();
  const where = [showStore ? event.store_name : null, event.camera_name, event.zone_name].filter((v): v is string => Boolean(v));
  return (
    <li className={['events-row', highlighted && 'events-row--new'].filter(Boolean).join(' ')}>
      <div className="events-row__badges">
        <SeverityBadge severity={event.severity} size="sm" />
        <EventStatusBadge status={event.status} size="sm" />
      </div>
      <div className="events-row__main">
        <Link to={`/events/${encodeURIComponent(event.id)}`} state={linkState} className="events-row__link">
          {event.title}
        </Link>
        {where.length > 0 ? <div className="events-row__where text-sm muted">{where.join(' · ')}</div> : null}
      </div>
      <div className="events-row__when text-sm">
        <DateTime value={event.started_at} storeId={event.store_id} />
        {event.duration_seconds !== null ? <span className="muted nums"> · {formatDuration(event.duration_seconds, lang)}</span> : null}
      </div>
      <div className="events-row__extras">
        <MediaIndicator kind="snapshot" status={event.snapshot_status} />
        <MediaIndicator kind="clip" status={event.clip_status} />
        <CommentCount count={event.comment_count} />
      </div>
    </li>
  );
}

export function EventList({
  events,
  showStore,
  highlighted,
  linkState,
}: {
  events: Event[];
  showStore: boolean;
  highlighted: ReadonlySet<string>;
  linkState?: EventLinkState;
}) {
  return (
    <ul className="events-list" role="list">
      {events.map((e) => (
        <EventRow key={e.id} event={e} showStore={showStore} highlighted={highlighted.has(e.id)} linkState={linkState} />
      ))}
    </ul>
  );
}

export function EventListSkeleton({ rows = 6 }: { rows?: number }) {
  const { t } = useTranslation();
  return (
    <div aria-busy="true">
      <span className="sr-only" role="status">
        {t('common.loading')}
      </span>
      <ul className="events-list" role="list" aria-hidden="true">
        {Array.from({ length: rows }, (_, i) => (
          <li key={i} className="events-row">
            <div className="events-row__badges">
              <Skeleton width={64} height={18} radius={9} />
              <Skeleton width={72} height={18} radius={9} />
            </div>
            <div className="events-row__main">
              <Skeleton width="70%" height={14} />
              <Skeleton width="45%" height={12} style={{ marginTop: 6 }} />
            </div>
            <div className="events-row__when">
              <Skeleton width={120} height={12} />
            </div>
            <div className="events-row__extras">
              <Skeleton width={40} height={12} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
