/** Filter bar for the event list; every value lives in the URL (see `eventFilters.ts`). */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useCameras } from '@/api/cameras';
import { useRuleCatalog } from '@/api/rules';
import type { StoreSummary, UUID } from '@/api/types';
import { useZones } from '@/api/zones';
import { useLanguage } from '@/app/language';
import { DateRangePicker } from '@/components/DateRangePicker';
import { MultiSelect, type MultiSelectOption } from '@/components/MultiSelect';
import { TimezoneNote } from '@/components/misc';
import { Button } from '@/components/ui/Button';
import { Field, SearchInput, Select } from '@/components/ui/Form';
import { EVENT_STATUSES, SEVERITIES, type EventStatus, type Severity } from '@/contracts';
import type { DateRange } from '@/lib/dateRange';
import { useDebouncedValue, useLatest } from '@/lib/hooks';
import { metricLabel } from '@/lib/ruleBuilder';
import { ALL_STORES, rangeStateFromPicker, type EventSearchState } from './eventFilters';
import { humanizeKey } from './eventFormat';

const SEARCH_DEBOUNCE_MS = 300;

export interface EventFilterBarProps {
  state: EventSearchState;
  onChange: (patch: Partial<EventSearchState>) => void;
  onClear: () => void;
  /** Stores the user may view events for. */
  stores: StoreSummary[];
  /** Resolved store selection. */
  storeIds: UUID[];
  range: DateRange;
  timeZone: string;
  /** All selected stores share `timeZone`. */
  singleTimeZone: boolean;
  active: boolean;
}

export function EventFilterBar({ state, onChange, onClear, stores, storeIds, range, timeZone, singleTimeZone, active }: EventFilterBarProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const onChangeRef = useLatest(onChange);
  const singleStoreId = storeIds.length === 1 ? storeIds[0]! : null;

  const catalog = useRuleCatalog();
  const cameras = useCameras(singleStoreId);
  const zones = useZones({ store_id: singleStoreId ?? undefined }, { enabled: singleStoreId !== null });

  // ----------------------------------------------------------------- debounced text search
  const [qInput, setQInput] = useState(state.q);
  const debouncedQ = useDebouncedValue(qInput, SEARCH_DEBOUNCE_MS);
  const lastPushedQ = useRef(state.q);
  useEffect(() => {
    const next = debouncedQ.trim();
    if (next === lastPushedQ.current) return;
    lastPushedQ.current = next;
    onChangeRef.current({ q: next });
  }, [debouncedQ, onChangeRef]);
  useEffect(() => {
    // The URL changed from outside (clear, back/forward, shared link).
    if (state.q === lastPushedQ.current) return;
    lastPushedQ.current = state.q;
    setQInput(state.q);
  }, [state.q]);

  const clear = () => {
    lastPushedQ.current = '';
    setQInput('');
    onClear();
  };

  // ------------------------------------------------------------------------------ options
  const storeOptions = useMemo<MultiSelectOption[]>(
    () => stores.map((s) => ({ value: s.id, label: s.name, searchText: `${s.name} ${s.code}`, hint: s.code })),
    [stores],
  );
  const typeOptions = useMemo<MultiSelectOption[]>(() => {
    const options: { value: string; label: string }[] = (catalog.data?.metrics ?? []).map((m) => ({ value: m.key, label: metricLabel(m, lang) }));
    for (const type of state.types) {
      if (!options.some((o) => o.value === type)) options.push({ value: type, label: humanizeKey(type) });
    }
    return options.sort((a, b) => a.label.localeCompare(b.label, lang));
  }, [catalog.data, state.types, lang]);
  const severityOptions = useMemo<MultiSelectOption<Severity>[]>(
    () => SEVERITIES.map((s) => ({ value: s, label: t(`enums.severity.${s}`) })),
    [t],
  );
  const statusOptions = useMemo<MultiSelectOption<EventStatus>[]>(
    () => EVENT_STATUSES.map((s) => ({ value: s, label: t(`enums.eventStatus.${s}`) })),
    [t],
  );

  const cameraList = useMemo(() => [...(cameras.data ?? [])].sort((a, b) => a.name.localeCompare(b.name, lang)), [cameras.data, lang]);
  const zoneList = useMemo(() => [...(zones.data ?? [])].sort((a, b) => a.name.localeCompare(b.name, lang)), [zones.data, lang]);
  const visibleZones = state.cameraId ? zoneList.filter((z) => z.camera_id === state.cameraId) : zoneList;
  const cameraMissing = Boolean(state.cameraId) && cameras.isSuccess && !cameraList.some((c) => c.id === state.cameraId);
  const zoneMissing = Boolean(state.zoneId) && zones.isSuccess && !visibleZones.some((z) => z.id === state.zoneId);

  const storeValue = state.stores === ALL_STORES ? [] : storeIds;
  // Phones: search stays visible, the other filters fold behind a toggle.
  const [showMore, setShowMore] = useState(false);
  // The store choice follows the store selector, so it is not counted as a folded filter.
  const activeCount = [state.types.length > 0, state.severities.length > 0, state.statuses.length > 0, state.cameraId, state.zoneId].filter(Boolean).length;

  return (
    <div className="stack-sm">
      <div className={['toolbar events-filters', showMore && 'is-expanded'].filter(Boolean).join(' ')}>
        <Button className="events-filters__toggle show-sm" icon="filter" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)}>
          {activeCount > 0 ? t('events.filters.toggleCount', { count: activeCount }) : t('events.filters.toggle')}
        </Button>
        <div className="events-filters__more">
          {stores.length > 1 ? (
            <MultiSelect
              label={t('common.stores')}
              options={storeOptions}
              value={storeValue}
              placeholder={t('events.filters.allStores')}
              onChange={(ids) => onChange({ stores: ids.length > 0 ? ids : ALL_STORES, cameraId: null, zoneId: null })}
            />
          ) : null}
          <MultiSelect
            label={t('common.type')}
            options={typeOptions}
            value={state.types}
            placeholder={t('events.filters.allTypes')}
            onChange={(types) => onChange({ types })}
          />
          <MultiSelect
            label={t('events.filters.severity')}
            options={severityOptions}
            value={state.severities}
            placeholder={t('events.filters.allSeverities')}
            onChange={(severities) => onChange({ severities })}
            width={220}
          />
          <MultiSelect
            label={t('common.status')}
            options={statusOptions}
            value={state.statuses}
            placeholder={t('events.filters.allStatuses')}
            onChange={(statuses) => onChange({ statuses })}
            width={220}
          />
          {singleStoreId ? (
            <>
              <Field label={t('common.camera')} hint={cameras.isError ? t('events.filters.optionsError') : undefined}>
                <Select
                  value={state.cameraId ?? ''}
                  onChange={(e) => {
                    const cameraId = e.target.value || null;
                    const zone = zoneList.find((z) => z.id === state.zoneId);
                    const keepZone = Boolean(zone) && (cameraId === null || zone?.camera_id === cameraId);
                    onChange({ cameraId, zoneId: keepZone ? state.zoneId : null });
                  }}
                >
                  <option value="">{t('events.filters.allCameras')}</option>
                  {cameraList.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                  {cameraMissing && state.cameraId ? <option value={state.cameraId}>{t('events.filters.unknownCamera')}</option> : null}
                </Select>
              </Field>
              <Field label={t('common.zone')} hint={zones.isError ? t('events.filters.optionsError') : undefined}>
                <Select value={state.zoneId ?? ''} onChange={(e) => onChange({ zoneId: e.target.value || null })}>
                  <option value="">{t('events.filters.allZones')}</option>
                  {visibleZones.map((z) => (
                    <option key={z.id} value={z.id}>
                      {z.name}
                    </option>
                  ))}
                  {zoneMissing && state.zoneId ? <option value={state.zoneId}>{t('events.filters.unknownZone')}</option> : null}
                </Select>
              </Field>
            </>
          ) : null}
          <DateRangePicker value={range} timeZone={timeZone} onChange={(r) => onChange({ range: rangeStateFromPicker(r, timeZone) })} />
        </div>
        <div className="field events-filters__search">
          <span className="field__label" aria-hidden="true">
            {t('common.search')}
          </span>
          <SearchInput label={t('events.filters.search')} value={qInput} maxLength={200} onChange={(e) => setQInput(e.target.value)} />
        </div>
        <Button variant="ghost" icon="x" onClick={clear} disabled={!active}>
          {t('common.clearFilters')}
        </Button>
      </div>
      {singleTimeZone ? (
        <TimezoneNote timeZone={timeZone} />
      ) : (
        <span className="text-xs muted">{t('events.filters.storeTimezones')}</span>
      )}
    </div>
  );
}
