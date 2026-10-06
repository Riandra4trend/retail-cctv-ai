/** Date range presets (computed in the store timezone) with a custom from/to option. */
import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { localDatesToRange, presetRange, rangeToLocalDates, RANGE_PRESETS, type DateRange, type RangePreset } from '@/lib/dateRange';
import { Button } from './ui/Button';

export interface DateRangePickerProps {
  value: DateRange;
  onChange: (range: DateRange) => void;
  timeZone: string;
  presets?: readonly RangePreset[];
  label?: string;
  /** Maximum span in days for custom ranges (API max is 400). */
  maxDays?: number;
}

export function DateRangePicker({ value, onChange, timeZone, presets = RANGE_PRESETS, label, maxDays = 400 }: DateRangePickerProps) {
  const { t } = useTranslation();
  const uid = useId();
  const local = rangeToLocalDates(value, timeZone);
  const [fromDate, setFromDate] = useState(local.fromDate);
  const [toDate, setToDate] = useState(local.toDate);

  useEffect(() => {
    const l = rangeToLocalDates(value, timeZone);
    setFromDate(l.fromDate);
    setToDate(l.toDate);
  }, [value, timeZone]);

  const spanDays = fromDate && toDate ? Math.abs(Date.parse(toDate) - Date.parse(fromDate)) / 86_400_000 + 1 : 0;
  const customInvalid = !fromDate || !toDate || spanDays > maxDays;

  return (
    <div className="row-wrap" style={{ alignItems: 'flex-end' }}>
      <div className="field">
        <label className="field__label" htmlFor={`${uid}-preset`}>
          {label ?? t('dateRange.label')}
        </label>
        <select
          id={`${uid}-preset`}
          className="select"
          value={value.preset}
          onChange={(e) => {
            const preset = e.target.value as RangePreset;
            if (preset === 'custom') onChange({ ...value, preset: 'custom' });
            else onChange(presetRange(preset, timeZone));
          }}
        >
          {presets.map((p) => (
            <option key={p} value={p}>
              {t(`dateRange.presets.${p}`)}
            </option>
          ))}
        </select>
      </div>
      {value.preset === 'custom' ? (
        <>
          <div className="field">
            <label className="field__label" htmlFor={`${uid}-from`}>
              {t('dateRange.from')}
            </label>
            <input id={`${uid}-from`} type="date" className="input" value={fromDate} max={toDate || undefined} onChange={(e) => setFromDate(e.target.value)} />
          </div>
          <div className="field">
            <label className="field__label" htmlFor={`${uid}-to`}>
              {t('dateRange.to')}
            </label>
            <input id={`${uid}-to`} type="date" className="input" value={toDate} min={fromDate || undefined} onChange={(e) => setToDate(e.target.value)} />
          </div>
          <Button onClick={() => onChange(localDatesToRange(fromDate, toDate, timeZone))} disabled={customInvalid}>
            {t('dateRange.apply')}
          </Button>
        </>
      ) : null}
    </div>
  );
}
