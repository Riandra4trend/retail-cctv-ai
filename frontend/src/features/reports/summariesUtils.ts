/** Pure helpers for narrative summaries (CV-FR-95). */
import type { Locale, Summary } from '@/api/types';
import { formatLocalDate } from '@/lib/format';

export type SummaryPeriodFilter = 'all' | 'daily' | 'weekly';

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
