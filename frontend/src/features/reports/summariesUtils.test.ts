import { describe, expect, it } from 'vitest';
import type { Summary } from '@/api/types';
import { formatLocalDate } from '@/lib/format';
import { addGenerated, formatMetrics, formatPeriodRange, mergeSummaries } from './summariesUtils';

function summary(partial: Partial<Summary> & Pick<Summary, 'id'>): Summary {
  return {
    store_id: 'store-1',
    period: 'daily',
    period_start: '2026-10-04',
    period_end: '2026-10-04',
    locale: 'id',
    headline: `Headline ${partial.id}`,
    highlights: [],
    concerns: [],
    recommendations: [],
    source: 'template',
    model: null,
    created_at: '2026-10-05T01:00:00Z',
    metrics: {},
    ...partial,
  };
}

describe('mergeSummaries', () => {
  const server = [
    summary({ id: 's3', period_start: '2026-10-04', period_end: '2026-10-04' }),
    summary({ id: 'w1', period: 'weekly', period_start: '2026-09-28', period_end: '2026-10-04' }),
    summary({ id: 's2', period_start: '2026-10-03', period_end: '2026-10-03' }),
  ];

  it('puts generated summaries on top, newest first', () => {
    let generated: Summary[] = [];
    generated = addGenerated(generated, summary({ id: 'g1', period_start: '2026-09-01', period_end: '2026-09-01' }));
    generated = addGenerated(generated, summary({ id: 'g2', period: 'weekly', period_start: '2026-08-31', period_end: '2026-09-06' }));
    expect(mergeSummaries(server, generated, 'all', 'store-1').map((s) => s.id)).toEqual(['g2', 'g1', 's3', 'w1', 's2']);
  });

  it('does not duplicate a generated summary once the server returns it, and prefers the server copy', () => {
    const generated = [summary({ id: 's2', headline: 'local copy' })];
    const merged = mergeSummaries(server, generated, 'all', 'store-1');
    expect(merged.map((s) => s.id)).toEqual(['s2', 's3', 'w1']);
    expect(merged[0]?.headline).toBe('Headline s2');
  });

  it('respects the period filter and the store', () => {
    const generated = [summary({ id: 'g-daily' }), summary({ id: 'g-weekly', period: 'weekly' }), summary({ id: 'g-other', store_id: 'store-2' })];
    const weeklyServer = server.filter((s) => s.period === 'weekly');
    expect(mergeSummaries(weeklyServer, generated, 'weekly', 'store-1').map((s) => s.id)).toEqual(['g-weekly', 'w1']);
    expect(mergeSummaries([], generated, 'all', 'store-1').map((s) => s.id)).toEqual(['g-daily', 'g-weekly']);
  });

  it('addGenerated replaces an existing entry with the same id', () => {
    const first = summary({ id: 'g1', headline: 'old' });
    const again = summary({ id: 'g1', headline: 'new' });
    expect(addGenerated([first, summary({ id: 'g0' })], again).map((s) => [s.id, s.headline])).toEqual([
      ['g1', 'new'],
      ['g0', 'Headline g0'],
    ]);
  });
});

describe('formatPeriodRange', () => {
  it('formats a single day or a date range', () => {
    expect(formatPeriodRange({ period_start: '2026-10-05', period_end: '2026-10-05' }, 'en')).toBe(formatLocalDate('2026-10-05', 'en', 'date-long'));
    expect(formatPeriodRange({ period_start: '2026-09-28', period_end: '2026-10-04' }, 'id')).toBe(
      `${formatLocalDate('2026-09-28', 'id')} – ${formatLocalDate('2026-10-04', 'id')}`,
    );
    expect(formatPeriodRange({ period_start: '2026-10-05', period_end: '2026-10-05' }, 'en')).toContain('2026');
  });
});

describe('formatMetrics', () => {
  it('pretty-prints non-empty metrics', () => {
    expect(formatMetrics({ entries: 120 })).toBe('{\n  "entries": 120\n}');
    expect(formatMetrics({})).toBeNull();
    expect(formatMetrics(null)).toBeNull();
  });
});
