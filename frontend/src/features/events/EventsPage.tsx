/**
 * Events & alerts (CV-FR-83/84/97): filterable, shareable (URL) event search with cursor
 * pagination, realtime inserts of matching events and review statistics.
 */
import { useCallback, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router-dom';
import { useEventsInfinite } from '@/api/events';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { LoadMore } from '@/components/misc';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError } from '@/components/ui/Feedback';
import { Card, PageHeader } from '@/components/ui/Layout';
import { useRealtimeStores } from '@/realtime/RealtimeProvider';
import { EventFilterBar } from './EventFilterBar';
import { EventList, EventListSkeleton } from './EventList';
import { EventStatsStrip } from './EventStatsStrip';
import {
  flattenEventPages,
  hasActiveFilters,
  parseEventSearch,
  resolveRange,
  resolveStoreIds,
  toApiFilters,
  toSearchString,
  type EventSearchState,
  type RangeState,
} from './eventFilters';
import { useNewEventHighlights, useRealtimeEventInsert } from './useRealtimeEventInsert';
import './events.css';

const PAGE_SIZE = 50;

export default function EventsPage() {
  const { t } = useTranslation();
  const { storeId, stores, timezone, timezoneOf } = useStoreContext();
  const { can } = useMe();
  const location = useLocation();
  const navigate = useNavigate();

  const search = useMemo(() => parseEventSearch(new URLSearchParams(location.search)), [location.search]);
  const permittedStores = useMemo(() => stores.filter((s) => can('events.view', s.id)), [stores, can]);
  const permittedIds = useMemo(() => permittedStores.map((s) => s.id), [permittedStores]);
  const storeIds = useMemo(() => resolveStoreIds(search.stores, permittedIds, storeId), [search.stores, permittedIds, storeId]);

  // Dates are interpreted in the top-bar store's timezone when it is selected, else the first store's.
  const timeZone = storeId && storeIds.includes(storeId) ? timezone : timezoneOf(storeIds[0] ?? storeId);
  const singleTimeZone = storeIds.every((id) => timezoneOf(id) === timeZone);

  // Keyed by value so unrelated URL changes keep the same range object (DateRangePicker resets on identity).
  const rangeKey = JSON.stringify(search.range);
  const range = useMemo(() => resolveRange(JSON.parse(rangeKey) as RangeState, timeZone), [rangeKey, timeZone]);
  const filters = useMemo(() => toApiFilters(search, storeIds, range), [search, storeIds, range]);
  const active = hasActiveFilters(search);

  const update = useCallback(
    (patch: Partial<EventSearchState>) => navigate({ search: toSearchString({ ...search, ...patch }) }, { replace: true }),
    [navigate, search],
  );
  const clear = useCallback(() => navigate({ search: '' }, { replace: true }), [navigate]);

  const enabled = storeIds.length > 0;
  const list = useEventsInfinite(filters, { limit: PAGE_SIZE, enabled });
  const events = useMemo(() => flattenEventPages(list.data), [list.data]);

  const { highlighted, newCount, add } = useNewEventHighlights();
  useRealtimeStores(storeIds);
  useRealtimeEventInsert(filters, PAGE_SIZE, { enabled, onInsert: (e) => add(e.id) });

  const header = <PageHeader title={t('nav.events')} description={t('events.list.description')} />;

  if (!storeId || permittedStores.length === 0) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('events.list.noStoresTitle')} description={t('events.list.noStoresBody')} />
      </>
    );
  }

  let body;
  if (list.isLoading) {
    body = <EventListSkeleton />;
  } else if (list.isError && !list.data) {
    body = <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  } else if (events.length === 0) {
    body = (
      <EmptyState
        icon="events"
        title={t('events.list.emptyTitle')}
        description={active ? t('events.list.emptyFiltered') : t('events.list.emptyBody')}
        action={
          active ? (
            <Button size="sm" icon="x" onClick={clear}>
              {t('common.clearFilters')}
            </Button>
          ) : undefined
        }
      />
    );
  } else {
    body = (
      <>
        <EventList events={events} showStore={storeIds.length > 1} highlighted={highlighted} linkState={{ eventsSearch: location.search }} />
        {list.isFetchNextPageError ? (
          <div className="events-pad">
            <InlineError error={list.error} />
          </div>
        ) : null}
        <LoadMore hasMore={Boolean(list.hasNextPage)} loading={list.isFetchingNextPage} onLoadMore={() => void list.fetchNextPage()} count={events.length} />
      </>
    );
  }

  return (
    <div className="stack">
      {header}
      <Card>
        <EventFilterBar
          state={search}
          onChange={update}
          onClear={clear}
          stores={permittedStores}
          storeIds={storeIds}
          range={range}
          timeZone={timeZone}
          singleTimeZone={singleTimeZone}
          active={active}
        />
      </Card>
      <EventStatsStrip storeIds={storeIds} range={range} />
      <Card
        title={t('events.list.title')}
        flush
        actions={
          <div className="events-live" aria-live="polite" aria-atomic="true">
            {newCount > 0 ? (
              <Badge tone="info" icon="bell">
                {t('events.list.newEvents', { count: newCount })}
              </Badge>
            ) : null}
          </div>
        }
      >
        {body}
      </Card>
    </div>
  );
}
