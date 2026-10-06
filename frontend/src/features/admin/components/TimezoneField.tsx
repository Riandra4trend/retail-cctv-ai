/** Timezone picker: the three Indonesian zones, or any IANA name ("Other…") with validation. */
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Field, Input, Select } from '@/components/ui/Form';
import { allTimeZones, INDONESIA_TIMEZONES, isIndonesiaTimeZone, type IndonesiaTimeZone } from '../utils/timezones';

const OTHER = '__other__';

export interface TimezoneFieldProps {
  label: string;
  value: string;
  onChange: (tz: string) => void;
  hint?: ReactNode;
  /** Shown under the free-text input (only reachable in "Other" mode). */
  error?: ReactNode;
  required?: boolean;
  disabled?: boolean;
}

export function TimezoneField({ label, value, onChange, hint, error, required, disabled }: TimezoneFieldProps) {
  const { t } = useTranslation();
  const listId = useId();
  const [other, setOther] = useState(() => !isIndonesiaTimeZone(value));
  const zones = other ? allTimeZones() : [];

  const zoneLabel = (tz: IndonesiaTimeZone) =>
    tz === 'Asia/Jakarta' ? t('admin.common.tzJakarta') : tz === 'Asia/Makassar' ? t('admin.common.tzMakassar') : t('admin.common.tzJayapura');

  return (
    <div className="stack-sm">
      <Field label={label} hint={other ? undefined : hint} required={required}>
        <Select
          value={other ? OTHER : value}
          disabled={disabled}
          onChange={(e) => {
            const next = e.target.value;
            if (next === OTHER) {
              setOther(true);
              if (isIndonesiaTimeZone(value)) onChange('');
            } else {
              setOther(false);
              onChange(next);
            }
          }}
        >
          {INDONESIA_TIMEZONES.map((tz) => (
            <option key={tz} value={tz}>
              {zoneLabel(tz)}
            </option>
          ))}
          <option value={OTHER}>{t('admin.common.tzOther')}</option>
        </Select>
      </Field>
      {other ? (
        <Field label={t('admin.common.tzIana')} hint={hint ?? t('admin.common.tzIanaHint')} error={error} required={required}>
          <Input
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="Asia/Singapore"
            list={zones.length > 0 ? listId : undefined}
            spellCheck={false}
            autoComplete="off"
            disabled={disabled}
          />
        </Field>
      ) : null}
      {other && zones.length > 0 ? (
        <datalist id={listId}>
          {zones.map((z) => (
            <option key={z} value={z} />
          ))}
        </datalist>
      ) : null}
    </div>
  );
}
