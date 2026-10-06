/** Timezone choices for stores and the organization (Indonesia first, any IANA zone allowed). */
import { isValidTimeZone } from '@/lib/time';

export const INDONESIA_TIMEZONES = ['Asia/Jakarta', 'Asia/Makassar', 'Asia/Jayapura'] as const;
export type IndonesiaTimeZone = (typeof INDONESIA_TIMEZONES)[number];

export function isIndonesiaTimeZone(tz: string): tz is IndonesiaTimeZone {
  return (INDONESIA_TIMEZONES as readonly string[]).includes(tz);
}

/**
 * Canonical IANA spelling of a timezone (`asia/jakarta` -> `Asia/Jakarta`), or `null` when the
 * name is not a valid timezone. The backend validates with zoneinfo, which is case-sensitive.
 */
export function canonicalTimeZone(value: string): string | null {
  const tz = value.trim();
  if (!tz || !isValidTimeZone(tz)) return null;
  try {
    return new Intl.DateTimeFormat('en-US', { timeZone: tz }).resolvedOptions().timeZone;
  } catch {
    return null;
  }
}

export type TimeZoneIssue = 'required' | 'invalid';

export function timeZoneIssue(value: string): TimeZoneIssue | null {
  if (!value.trim()) return 'required';
  return canonicalTimeZone(value) ? null : 'invalid';
}

let cachedZones: string[] | null = null;

/** All IANA timezones known to the browser (for autocomplete); empty when unsupported. */
export function allTimeZones(): string[] {
  if (cachedZones) return cachedZones;
  try {
    cachedZones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [];
  } catch {
    cachedZones = [];
  }
  return cachedZones;
}
