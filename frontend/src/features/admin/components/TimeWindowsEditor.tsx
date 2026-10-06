/**
 * Opening-hours editor: rows of weekday toggles + start/end times (`TimeWindow`, 0 = Monday).
 * `end < start` crosses midnight and `start == end` covers the whole day; an empty list means
 * the store is always open.
 */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useLanguage } from '@/app/language';
import { ALL_DAYS } from '@/contracts';
import { Button, IconButton } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { weekdayName } from '@/lib/format';
import { MAX_WINDOWS, WEEKDAYS, WEEKEND, newWindowDraft, toggleDay, windowKind, windowsIssues, type WindowDraft } from '../utils/openingHours';

export interface TimeWindowsEditorProps {
  label: string;
  windows: WindowDraft[];
  onChange: (windows: WindowDraft[]) => void;
  hint?: ReactNode;
  emptyText: ReactNode;
  disabled?: boolean;
}

export function TimeWindowsEditor({ label, windows, onChange, hint, emptyText, disabled }: TimeWindowsEditorProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const issues = windowsIssues(windows);

  const update = (key: string, patch: Partial<Omit<WindowDraft, 'key'>>) => onChange(windows.map((w) => (w.key === key ? { ...w, ...patch } : w)));

  return (
    <fieldset className="fieldset">
      <legend>{label}</legend>
      <div className="stack-sm">
        {hint ? <div className="field__hint">{hint}</div> : null}
        {windows.length === 0 ? (
          <p className="text-sm muted row gap-1" style={{ margin: 0 }}>
            <Icon name="clock" size={14} />
            {emptyText}
          </p>
        ) : (
          <ol className="admin-windows__list">
            {windows.map((w, index) => {
              const n = index + 1;
              const rowIssues = issues.rows[index] ?? [];
              const kind = windowKind(w.start, w.end);
              return (
                <li key={w.key} className="admin-window">
                  <div className="row-between">
                    <span className="strong text-sm">{t('admin.common.windowN', { n })}</span>
                    {disabled ? null : (
                      <IconButton
                        icon="trash"
                        size="sm"
                        label={t('admin.common.removeWindow', { n })}
                        onClick={() => onChange(windows.filter((x) => x.key !== w.key))}
                      />
                    )}
                  </div>
                  <div className="stack-sm">
                    <div role="group" aria-label={t('admin.common.windowDays', { n })} className="admin-days">
                      {ALL_DAYS.map((d) => (
                        <button
                          key={d}
                          type="button"
                          className="chip"
                          aria-pressed={w.days.includes(d)}
                          aria-label={weekdayName(d, lang, 'long')}
                          title={weekdayName(d, lang, 'long')}
                          disabled={disabled}
                          onClick={() => update(w.key, { days: toggleDay(w.days, d) })}
                        >
                          {weekdayName(d, lang, 'short')}
                        </button>
                      ))}
                    </div>
                    {disabled ? null : (
                      <div className="row-wrap gap-1">
                        <Button size="sm" variant="link" onClick={() => update(w.key, { days: [...ALL_DAYS] })}>
                          {t('admin.common.everyDay')}
                        </Button>
                        <Button size="sm" variant="link" onClick={() => update(w.key, { days: [...WEEKDAYS] })}>
                          {t('admin.common.weekdays')}
                        </Button>
                        <Button size="sm" variant="link" onClick={() => update(w.key, { days: [...WEEKEND] })}>
                          {t('admin.common.weekend')}
                        </Button>
                      </div>
                    )}
                    {rowIssues.includes('no_days') ? (
                      <div className="field__error" role="alert">
                        <Icon name="alertCircle" size={13} />
                        <span>{t('admin.common.daysRequired')}</span>
                      </div>
                    ) : null}
                  </div>
                  <div className="admin-window__times">
                    <Field label={t('admin.common.opensAt')} error={rowIssues.includes('invalid_start') ? t('admin.common.timeInvalid') : undefined}>
                      <Input type="time" value={w.start} disabled={disabled} onChange={(e) => update(w.key, { start: e.target.value })} />
                    </Field>
                    <Field label={t('admin.common.closesAt')} error={rowIssues.includes('invalid_end') ? t('admin.common.timeInvalid') : undefined}>
                      <Input type="time" value={w.end} disabled={disabled} onChange={(e) => update(w.key, { end: e.target.value })} />
                    </Field>
                  </div>
                  {kind === 'overnight' ? (
                    <p className="admin-window__hint">
                      <Icon name="moon" size={14} />
                      {t('admin.common.overnightHint', { start: w.start, end: w.end })}
                    </p>
                  ) : null}
                  {kind === 'all_day' ? (
                    <p className="admin-window__hint">
                      <Icon name="clock" size={14} />
                      {t('admin.common.allDayHint')}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ol>
        )}
        {disabled ? null : (
          <div>
            <Button size="sm" icon="plus" onClick={() => onChange([...windows, newWindowDraft()])} disabled={windows.length >= MAX_WINDOWS}>
              {t('admin.common.addWindow')}
            </Button>
          </div>
        )}
        {issues.tooMany ? (
          <div className="field__error" role="alert">
            <Icon name="alertCircle" size={13} />
            <span>{t('admin.common.tooManyWindows', { max: MAX_WINDOWS })}</span>
          </div>
        ) : null}
      </div>
    </fieldset>
  );
}
