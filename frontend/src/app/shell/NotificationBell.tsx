/** Bell with unread count, dropdown list, mark read / read all, realtime toasts. */
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useMarkAllNotificationsRead, useMarkNotificationRead, useNotifications, useUnreadCount } from '@/api/notifications';
import type { Notification } from '@/api/types';
import { RelativeTime } from '@/components/DateTime';
import { SeverityBadge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { SkeletonBlock } from '@/components/ui/Feedback';
import { Popover } from '@/components/ui/Popover';
import { useToast } from '@/components/ui/Toast';
import { useRealtimeNotifications } from '@/realtime/RealtimeProvider';

const URGENT = new Set(['critical', 'high']);

export function NotificationBell() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const toast = useToast();
  const unread = useUnreadCount();
  const count = unread.data?.count ?? 0;
  const markRead = useMarkNotificationRead();
  const markAll = useMarkAllNotificationsRead();

  useRealtimeNotifications((n) => {
    if (!URGENT.has(n.severity)) return;
    toast.show({
      tone: 'warning',
      title: n.title,
      body: n.body,
      action: n.event_id ? { label: t('common.view'), onClick: () => navigate(`/events/${n.event_id}`) } : undefined,
    });
  });

  const open = (n: Notification, close: () => void) => {
    if (!n.read_at) markRead.mutate(n.id);
    close();
    if (n.event_id) navigate(`/events/${n.event_id}`);
  };

  return (
    <Popover
      label={t('notifications.title')}
      width={380}
      trigger={({ triggerProps }) => (
        <IconButton
          icon="bell"
          label={count > 0 ? t('notifications.open', { count }) : t('notifications.title')}
          {...triggerProps}
          badge={
            count > 0 ? (
              <span
                className="badge badge--solid-critical badge--sm"
                style={{ position: 'absolute', top: 2, right: 0, minWidth: 18, justifyContent: 'center' }}
                aria-hidden="true"
              >
                {count > 99 ? '99+' : count}
              </span>
            ) : undefined
          }
        />
      )}
    >
      {(close) => <NotificationList onOpen={(n) => open(n, close)} onMarkAll={() => markAll.mutate()} hasUnread={count > 0} />}
    </Popover>
  );
}

function NotificationList({ onOpen, onMarkAll, hasUnread }: { onOpen: (n: Notification) => void; onMarkAll: () => void; hasUnread: boolean }) {
  const { t } = useTranslation();
  const query = useNotifications(false);
  const markRead = useMarkNotificationRead();
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="stack-sm" style={{ maxHeight: 'min(70vh, 520px)', display: 'flex' }}>
      <div className="row-between" style={{ padding: '6px 8px 2px' }}>
        <strong>{t('notifications.title')}</strong>
        <Button variant="link" size="sm" onClick={onMarkAll} disabled={!hasUnread}>
          {t('notifications.markAllRead')}
        </Button>
      </div>
      <div style={{ overflowY: 'auto', minHeight: 0 }}>
        {query.isLoading ? (
          <div style={{ padding: 8 }}>
            <SkeletonBlock lines={4} />
          </div>
        ) : query.isError ? (
          <div className="muted text-sm" style={{ padding: 12 }}>
            {t('notifications.loadError')}{' '}
            <Button variant="link" size="sm" onClick={() => void query.refetch()}>
              {t('common.retry')}
            </Button>
          </div>
        ) : items.length === 0 ? (
          <div className="muted text-sm" style={{ padding: 16, textAlign: 'center' }}>
            {t('notifications.empty')}
          </div>
        ) : (
          <ul className="list">
            {items.map((n) => (
              <li key={n.id} className="list__item" style={{ padding: '8px', alignItems: 'flex-start', background: n.read_at ? undefined : 'var(--accent-soft)', borderRadius: 6 }}>
                <button type="button" className="menu__item" style={{ alignItems: 'flex-start', padding: 0, background: 'none' }} onClick={() => onOpen(n)}>
                  <span className="stack-sm grow" style={{ gap: 2, minWidth: 0 }}>
                    <span className="row gap-1" style={{ flexWrap: 'wrap' }}>
                      {!n.read_at ? <span className="sr-only">{t('notifications.unread')}</span> : null}
                      <SeverityBadge severity={n.severity} size="sm" />
                      <span className="strong text-sm">{n.title}</span>
                    </span>
                    {n.body ? <span className="text-xs muted" style={{ whiteSpace: 'normal' }}>{n.body}</span> : null}
                    <span className="text-xs faint">
                      <RelativeTime value={n.created_at} storeId={n.store_id} />
                    </span>
                  </span>
                </button>
                {!n.read_at ? <IconButton icon="check" size="sm" label={t('notifications.markRead')} onClick={() => markRead.mutate(n.id)} /> : null}
              </li>
            ))}
          </ul>
        )}
        {query.hasNextPage ? (
          <div className="load-more" style={{ padding: 8 }}>
            <Button size="sm" onClick={() => void query.fetchNextPage()} loading={query.isFetchingNextPage}>
              {t('common.loadMore')}
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
