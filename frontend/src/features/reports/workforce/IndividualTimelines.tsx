/**
 * Individual activity timelines per anonymous employee track (CV-FR-33). Only available when the
 * organization's HR policy allows individual reports AND the user holds
 * `reports.workforce_individual`; otherwise an explanatory locked state is shown.
 */
import { useMemo, useState, type CSSProperties, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { isApiError } from '@/api/client';
import { useWorkforceTimelines } from '@/api/reports';
import type { ActivityState, Locale, TimelineTrack, UUID } from '@/api/types';
import { useShifts } from '@/api/zones';
import { useLanguage } from '@/app/language';
import { TimezoneNote } from '@/components/misc';
import { Badge } from '@/components/status';
import { buttonClass } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, LockedState, SkeletonBlock } from '@/components/ui/Feedback';
import { Field, Input, Select } from '@/components/ui/Form';
import { Card } from '@/components/ui/Layout';
import { EMPTY, formatDateTime, formatDuration, formatLocalDate } from '@/lib/format';
import { STATE_COLORS } from '@/lib/palette';
import { isLocalDate, toLocalDate } from '@/lib/time';
import { LabeledSegmented } from '../customer/LabeledSegmented';
import {
  dayWindow,
  hourTicks,
  positionSegments,
  statesInTotals,
  trackTotals,
  type DayWindow,
  type PositionedSegment,
  type TrackTotals,
} from './timeline';

type LockReason = 'policy' | 'permission';

export interface IndividualTimelinesProps {
  storeId: UUID;
  timeZone: string;
  /** Organization HR policy `hr_individual_reports`. */
  policyOn: boolean;
  /** `reports.workforce_individual` for this store. */
  permitted: boolean;
  canManageOrg: boolean;
}

export function IndividualTimelines({ storeId, timeZone, policyOn, permitted, canManageOrg }: IndividualTimelinesProps) {
  if (!policyOn) return <TimelinesLocked reason="policy" canManageOrg={canManageOrg} />;
  if (!permitted) return <TimelinesLocked reason="permission" canManageOrg={canManageOrg} />;
  return <TimelinesPanel storeId={storeId} timeZone={timeZone} canManageOrg={canManageOrg} />;
}

function TimelinesLocked({ reason, canManageOrg }: { reason: LockReason; canManageOrg: boolean }) {
  const { t } = useTranslation();
  return (
    <Card>
      <LockedState
        title={reason === 'policy' ? t('workforce.individual.lockedPolicyTitle') : t('workforce.individual.lockedPermissionTitle')}
        description={
          <>
            {reason === 'policy' ? t('workforce.individual.lockedPolicy') : t('workforce.individual.lockedPermission')}{' '}
            {t('workforce.individual.lockedAggregateHint')}
          </>
        }
        action={
          reason === 'policy' && canManageOrg ? (
            <Link to="/admin/organization" className={buttonClass('secondary', 'sm')}>
              {t('workforce.individual.openOrgSettings')}
            </Link>
          ) : undefined
        }
      />
    </Card>
  );
}

interface TrackView {
  track: TimelineTrack;
  segments: PositionedSegment[];
  totals: TrackTotals;
}

type ViewMode = 'timeline' | 'table';

function TimelinesPanel({ storeId, timeZone, canManageOrg }: { storeId: UUID; timeZone: string; canManageOrg: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const [today] = useState(() => toLocalDate(new Date(), timeZone));
  const [date, setDate] = useState(today);
  const [shiftId, setShiftId] = useState('');
  const [view, setView] = useState<ViewMode>('timeline');
  const validDate = isLocalDate(date) ? date : null;

  const shifts = useShifts(storeId);
  const query = useWorkforceTimelines({ store_id: storeId, date: validDate, shift_id: shiftId || null });

  const win = useMemo(() => (validDate ? dayWindow(validDate, timeZone) : null), [validDate, timeZone]);
  const tracks = useMemo<TrackView[]>(() => {
    if (!query.data || !win || query.isPlaceholderData) return [];
    return query.data.tracks.map((track) => {
      const segments = positionSegments(track.segments, win);
      return { track, segments, totals: trackTotals(segments) };
    });
  }, [query.data, query.isPlaceholderData, win]);
  const states = useMemo(() => statesInTotals(tracks.map((r) => r.totals)), [tracks]);

  const err = query.error;
  if (query.isError && isApiError(err) && err.status === 403) {
    return <TimelinesLocked reason={err.code === 'individual_reports_disabled' ? 'policy' : 'permission'} canManageOrg={canManageOrg} />;
  }

  const shiftOptions = (shifts.data ?? []).slice().sort((a, b) => a.start.localeCompare(b.start) || a.name.localeCompare(b.name));
  const loading = Boolean(validDate) && (query.isLoading || query.isPlaceholderData);
  const anyOutside = tracks.some((r) => r.totals.outsideAssigned > 0);

  let body: ReactNode;
  if (!validDate || !win) {
    body = <EmptyState icon="calendar" title={t('workforce.individual.pickDate')} compact />;
  } else if (loading) {
    body = <SkeletonBlock lines={6} height={22} />;
  } else if (query.isError) {
    body = <ErrorState error={err} onRetry={() => void query.refetch()} compact />;
  } else if (tracks.length === 0) {
    body = (
      <EmptyState
        icon="users"
        title={t('workforce.individual.emptyTitle')}
        description={shiftId ? t('workforce.individual.emptyShift') : t('workforce.individual.emptyDay')}
        compact
      />
    );
  } else {
    body = (
      <div className="stack-sm">
        <TimelineLegend states={states} showOutside={anyOutside} />
        {view === 'timeline' ? (
          <TimelineChart rows={tracks} win={win} timeZone={timeZone} lang={lang} />
        ) : (
          <div className="table-wrap">
            <TimelineTable rows={tracks} states={states} timeZone={timeZone} lang={lang} date={validDate} />
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="stack">
      <Banner tone="neutral" icon="shield" title={t('workforce.individual.privacyTitle')}>
        {t('workforce.individual.privacyNote')}
      </Banner>
      <div className="toolbar">
        <Field label={t('workforce.individual.date')}>
          <Input type="date" value={date} max={today} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label={t('workforce.individual.shift')} hint={shifts.isError ? t('workforce.individual.shiftsUnavailable') : undefined}>
          <Select value={shiftId} onChange={(e) => setShiftId(e.target.value)} disabled={shifts.isLoading}>
            <option value="">{t('workforce.individual.allShifts')}</option>
            {shiftOptions.map((s) => (
              <option key={s.id} value={s.id}>
                {`${s.name} (${s.start}–${s.end})`}
              </option>
            ))}
          </Select>
        </Field>
        <LabeledSegmented<ViewMode>
          label={t('workforce.individual.view')}
          value={view}
          onChange={setView}
          options={[
            { value: 'timeline', label: t('workforce.individual.viewTimeline') },
            { value: 'table', label: t('workforce.individual.viewTable') },
          ]}
        />
        <TimezoneNote timeZone={timeZone} />
      </div>
      <Card
        title={t('workforce.individual.title')}
        subtitle={validDate ? formatLocalDate(validDate, lang, 'date-long') : undefined}
        actions={
          !loading && tracks.length > 0 ? (
            <Badge tone="outline" icon="users">
              {t('workforce.individual.trackCount', { count: tracks.length })}
            </Badge>
          ) : undefined
        }
      >
        <div aria-busy={loading || undefined}>{body}</div>
      </Card>
    </div>
  );
}

function TimelineLegend({ states, showOutside }: { states: ActivityState[]; showOutside: boolean }) {
  const { t } = useTranslation();
  return (
    <ul className="legend" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {states.map((s) => (
        <li key={s} className="legend__item">
          <span className="legend__swatch" style={{ background: STATE_COLORS[s] }} aria-hidden="true" />
          {t(`enums.activityState.${s}`)}
        </li>
      ))}
      {showOutside ? (
        <li className="legend__item">
          <span className="legend__swatch workforce-swatch--outside" aria-hidden="true" />
          {t('workforce.individual.outsideAssigned')}
        </li>
      ) : null}
    </ul>
  );
}

const time = (ms: number | string, lang: Locale, timeZone: string) => formatDateTime(ms, lang, timeZone, 'time');

function TimelineChart({ rows, win, timeZone, lang }: { rows: TrackView[]; win: DayWindow; timeZone: string; lang: Locale }) {
  const { t } = useTranslation();
  const ticks = useMemo(() => hourTicks(win, timeZone).filter((tk) => tk.hour % 3 === 0 || tk.hour === 24), [win, timeZone]);
  const hours = Math.max(1, Math.round((win.end - win.start) / 3_600_000));
  const style = { '--workforce-tl-hours': String(hours) } as CSSProperties;

  return (
    <div className="workforce-tl" style={style}>
      <div className="workforce-tl__axis" aria-hidden="true">
        {ticks.map((tk) => (
          <span
            key={tk.ms}
            className={[
              'workforce-tl__tick',
              tk.pct === 0 && 'workforce-tl__tick--first',
              tk.hour === 24 && 'workforce-tl__tick--last',
              tk.hour % 6 !== 0 && tk.hour !== 24 && 'workforce-tl__tick--minor',
            ]
              .filter(Boolean)
              .join(' ')}
            style={{ left: `${tk.pct}%` }}
          >
            {tk.label}
          </span>
        ))}
      </div>
      <ul className="workforce-tl__list">
        {rows.map(({ track, segments, totals }) => {
          const ranked = (Object.entries(totals.byState) as [ActivityState, number][])
            .filter(([, v]) => v > 0)
            .sort((a, b) => b[1] - a[1])
            .map(([s, v]) => `${t(`enums.activityState.${s}`)} ${formatDuration(v, lang)}`);
          const zone = track.assigned_zone_name ?? t('workforce.individual.noZone');
          return (
            <li key={track.track_key} className="workforce-tl__row">
              <div className="workforce-tl__meta">
                <strong>{track.track_key}</strong>
                <span className="truncate" title={zone}>
                  {zone}
                </span>
                <span className="nums">
                  {time(track.first_seen, lang, timeZone)}–{time(track.last_seen, lang, timeZone)} · {formatDuration(totals.observed, lang)}
                </span>
                {ranked.length > 0 ? <span className="truncate">{ranked.slice(0, 2).join(' · ')}</span> : null}
                {totals.outsideAssigned > 0 ? (
                  <span>{t('workforce.individual.outsideTotal', { duration: formatDuration(totals.outsideAssigned, lang) })}</span>
                ) : null}
              </div>
              <div
                className="workforce-tl__bar"
                role="img"
                aria-label={t('workforce.individual.barSummary', {
                  track: track.track_key,
                  zone,
                  observed: formatDuration(totals.observed, lang),
                  outside: formatDuration(totals.outsideAssigned, lang),
                  states: ranked.join(', ') || EMPTY,
                })}
              >
                {segments.map((s) => {
                  const title = [
                    t(`enums.activityState.${s.state}`),
                    `${time(s.start, lang, timeZone)}–${time(s.end, lang, timeZone)} (${formatDuration((s.end - s.start) / 1000, lang)})`,
                    s.outside ? t('workforce.individual.outsideAssigned') : null,
                  ]
                    .filter(Boolean)
                    .join(' · ');
                  return (
                    <span
                      key={s.id}
                      className={s.outside ? 'workforce-tl__seg workforce-tl__seg--outside' : 'workforce-tl__seg'}
                      style={{ left: `${s.leftPct}%`, width: `${s.widthPct}%`, backgroundColor: STATE_COLORS[s.state] }}
                      title={title}
                    />
                  );
                })}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function TimelineTable({
  rows,
  states,
  timeZone,
  lang,
  date,
}: {
  rows: TrackView[];
  states: ActivityState[];
  timeZone: string;
  lang: Locale;
  date: string;
}) {
  const { t } = useTranslation();
  return (
    <table className="table table--compact">
      <caption className="sr-only">{t('workforce.individual.tableCaption', { date: formatLocalDate(date, lang, 'date-long') })}</caption>
      <thead>
        <tr>
          <th scope="col">{t('workforce.individual.track')}</th>
          <th scope="col">{t('workforce.individual.assignedZone')}</th>
          <th scope="col">{t('workforce.individual.firstSeen')}</th>
          <th scope="col">{t('workforce.individual.lastSeen')}</th>
          <th scope="col" className="num">
            {t('workforce.individual.observed')}
          </th>
          <th scope="col" className="num">
            {t('workforce.individual.outsideAssigned')}
          </th>
          {states.map((s) => (
            <th key={s} scope="col" className="num">
              {t(`enums.activityState.${s}`)}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(({ track, totals }) => (
          <tr key={track.track_key}>
            <th scope="row">{track.track_key}</th>
            <td>{track.assigned_zone_name ?? t('workforce.individual.noZone')}</td>
            <td className="nums">{time(track.first_seen, lang, timeZone)}</td>
            <td className="nums">{time(track.last_seen, lang, timeZone)}</td>
            <td className="num">{formatDuration(totals.observed, lang)}</td>
            <td className="num">{formatDuration(totals.outsideAssigned, lang)}</td>
            {states.map((s) => (
              <td key={s} className="num">
                {formatDuration(totals.byState[s] ?? 0, lang)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
