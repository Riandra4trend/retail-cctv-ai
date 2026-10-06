/** Dates and times rendered in a store's timezone, with full timestamp as tooltip. */
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import type { UUID } from '@/api/types';
import { formatDateTime, formatDuration, formatRelativeTime } from '@/lib/format';
import { useNow } from '@/lib/hooks';

type Style = Parameters<typeof formatDateTime>[3];

export interface DateTimeProps {
  value: string | null | undefined;
  /** Store whose timezone to use (defaults to the selected store). */
  storeId?: UUID | null;
  /** Explicit timezone (wins over storeId). */
  timeZone?: string;
  format?: Style;
  className?: string;
}

/** Hook returning a formatter bound to the current language and a timezone. */
export function useDateFormatter(storeId?: UUID | null, timeZone?: string) {
  const { lang } = useLanguage();
  const { timezone, timezoneOf } = useStoreContext();
  const tz = timeZone ?? (storeId !== undefined ? timezoneOf(storeId) : timezone);
  return {
    tz,
    lang,
    format: (value: string | null | undefined, style: Style = 'datetime') => formatDateTime(value, lang, tz, style),
  };
}

export function DateTime({ value, storeId, timeZone, format = 'datetime', className }: DateTimeProps) {
  const { format: fmt, tz } = useDateFormatter(storeId, timeZone);
  if (!value) return <span className={className}>{fmt(null)}</span>;
  return (
    <time dateTime={value} title={`${fmt(value, 'datetime-seconds')} (${tz})`} className={className}>
      {fmt(value, format)}
    </time>
  );
}

/** "3 minutes ago", refreshed every 30 s, with the absolute time as tooltip. */
export function RelativeTime({ value, storeId, className }: { value: string | null | undefined; storeId?: UUID | null; className?: string }) {
  const now = useNow(30_000);
  const { lang } = useLanguage();
  const { format: fmt, tz } = useDateFormatter(storeId);
  if (!value) return <span className={className}>{fmt(null)}</span>;
  return (
    <time dateTime={value} title={`${fmt(value, 'datetime-seconds')} (${tz})`} className={className}>
      {formatRelativeTime(value, lang, now)}
    </time>
  );
}

export function Duration({ seconds }: { seconds: number | null | undefined }) {
  const { lang } = useLanguage();
  return <span className="nums">{formatDuration(seconds, lang)}</span>;
}
