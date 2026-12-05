/** Pure helpers for narrative summaries (CV-FR-95). */
import type { Locale, Summary } from '@/api/types';
import { formatLocalDate } from '@/lib/format';
import { toIntlLocale } from '@/lib/time';

export type SummaryPeriodFilter = 'all' | 'daily' | 'weekly';

/** Headline numbers of a summary, read defensively from its metrics JSON (older rows may lack fields). */
export interface SummaryKpis {
  entries: number | null;
  entriesChangePct: number | null;
  previousEntries: number | null;
  peakHour: number | null;
  peakHourEntries: number | null;
  busiestDay: string | null;
  busiestDayEntries: number | null;
  occupancyPeak: number | null;
  occupancyPeakPct: number | null;
  queueWaitSeconds: number | null;
  queueWaitChangePct: number | null;
  dwellMedianSeconds: number | null;
  staffCoveragePct: number | null;
  phoneMinutes: number | null;
  eventsTotal: number | null;
  eventsOpen: number | null;
}

function section(metrics: Record<string, unknown> | null | undefined, key: string): Record<string, unknown> {
  const value = metrics?.[key];
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function summaryKpis(metrics: Record<string, unknown> | null | undefined): SummaryKpis {
  const traffic = section(metrics, 'traffic');
  const occupancy = section(metrics, 'occupancy');
  const queue = section(metrics, 'queue');
  const dwell = section(metrics, 'dwell');
  const workforce = section(metrics, 'workforce');
  const events = section(metrics, 'events');
  return {
    entries: num(traffic.entries),
    entriesChangePct: num(traffic.entries_change_pct),
    previousEntries: num(traffic.previous_entries),
    peakHour: num(traffic.peak_hour),
    peakHourEntries: num(traffic.peak_hour_entries),
    busiestDay: typeof traffic.busiest_day === 'string' ? traffic.busiest_day : null,
    busiestDayEntries: num(traffic.busiest_day_entries),
    occupancyPeak: num(occupancy.peak),
    occupancyPeakPct: num(occupancy.peak_pct),
    queueWaitSeconds: num(queue.avg_wait_seconds),
    queueWaitChangePct: num(queue.avg_wait_change_pct),
    dwellMedianSeconds: num(dwell.median_seconds),
    staffCoveragePct: num(workforce.staff_coverage_pct),
    phoneMinutes: num(workforce.phone_minutes),
    eventsTotal: num(events.total),
    eventsOpen: num(events.open),
  };
}

/** Template headlines start with "<store name>: "; the page already shows the store. */
export function stripStorePrefix(headline: string, storeName: string | null | undefined): string {
  if (!storeName) return headline;
  const prefix = `${storeName}: `;
  if (!headline.startsWith(prefix)) return headline;
  const rest = headline.slice(prefix.length);
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}

/** Whether a change is good news; `lowerIsBetter` flips it (e.g. queue wait). */
export function trendTone(changePct: number | null, lowerIsBetter = false): 'good' | 'bad' | 'flat' | null {
  if (changePct === null) return null;
  if (Math.abs(changePct) < 0.05) return 'flat';
  return changePct > 0 !== lowerIsBetter ? 'good' : 'bad';
}

/** Adds a freshly generated summary to the session list (newest first, no duplicates). */
export function addGenerated(previous: readonly Summary[], summary: Summary): Summary[] {
  return [summary, ...previous.filter((s) => s.id !== summary.id)];
}

/**
 * Summaries generated in this session go on top (newest first), followed by the server list
 * (which is ordered by period, so a summary generated for an older date would otherwise sink).
 * When the server already returns a generated summary, its copy is used.
 */
export function mergeSummaries(
  server: readonly Summary[],
  generated: readonly Summary[],
  filter: SummaryPeriodFilter,
  storeId: string,
): Summary[] {
  const serverById = new Map(server.map((s) => [s.id, s]));
  const top = generated
    .filter((s) => s.store_id === storeId && (filter === 'all' || s.period === filter))
    .map((s) => serverById.get(s.id) ?? s);
  const topIds = new Set(top.map((s) => s.id));
  return [...top, ...server.filter((s) => !topIds.has(s.id))];
}

/** Short label for the summary list: "Sen, 5 Okt" for a day, "28 Sep – 4 Okt" for a week. */
export function formatPeriodShort(summary: Pick<Summary, 'period_start' | 'period_end'>, lang: Locale): string {
  if (!summary.period_end || summary.period_end === summary.period_start) {
    const weekday = new Intl.DateTimeFormat(toIntlLocale(lang), { weekday: 'short', timeZone: 'UTC' }).format(
      new Date(`${summary.period_start}T12:00:00Z`),
    );
    return `${weekday}, ${formatLocalDate(summary.period_start, lang, 'month-day')}`;
  }
  return `${formatLocalDate(summary.period_start, lang, 'month-day')} – ${formatLocalDate(summary.period_end, lang, 'month-day')}`;
}

/** "Monday, 5 October 2026" for a day, "28 Sep 2026 – 4 Oct 2026" for a week. */
export function formatPeriodRange(summary: Pick<Summary, 'period_start' | 'period_end'>, lang: Locale): string {
  if (!summary.period_end || summary.period_end === summary.period_start) {
    return formatLocalDate(summary.period_start, lang, 'date-long');
  }
  return `${formatLocalDate(summary.period_start, lang)} – ${formatLocalDate(summary.period_end, lang)}`;
}

/** Pretty-printed metrics JSON, or null when there is nothing to show. */
export function formatMetrics(metrics: Record<string, unknown> | null | undefined): string | null {
  if (!metrics || typeof metrics !== 'object' || Object.keys(metrics).length === 0) return null;
  try {
    return JSON.stringify(metrics, null, 2);
  } catch {
    return null;
  }
}
