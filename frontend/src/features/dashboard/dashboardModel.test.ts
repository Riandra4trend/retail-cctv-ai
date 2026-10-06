import { describe, expect, it } from 'vitest';
import type { DashboardZone } from '@/api/types';
import {
  coverageTone,
  dashboardRefetchInterval,
  dataAgeMs,
  occupancyZones,
  OPEN_ALERTS_LINK,
  POLL_FALLBACK_MS,
  queueSummary,
  roleSplit,
  SAFETY_REFETCH_MS,
  severityCounts,
  trafficRows,
  trafficTotals,
} from './dashboardModel';

describe('dashboard model', () => {
  it('polls faster while the realtime socket is down', () => {
    expect(dashboardRefetchInterval('open')).toBe(SAFETY_REFETCH_MS);
    expect(dashboardRefetchInterval('reconnecting')).toBe(POLL_FALLBACK_MS);
    expect(dashboardRefetchInterval('closed')).toBe(POLL_FALLBACK_MS);
  });

  it('measures how old the data is', () => {
    const now = Date.parse('2026-10-05T03:00:00Z');
    expect(dataAgeMs('2026-10-05T02:59:00Z', now)).toBe(60_000);
    expect(dataAgeMs('2026-10-05T03:00:05Z', now)).toBe(0);
    expect(dataAgeMs(null, now)).toBe(Number.POSITIVE_INFINITY);
    expect(dataAgeMs('garbage', now)).toBe(Number.POSITIVE_INFINITY);
  });

  it('orders hourly traffic and labels it in the store timezone', () => {
    const rows = trafficRows(
      [
        { ts: '2026-10-05T03:00:00Z', entries: 5, exits: 2 },
        { ts: 'bad', entries: 1, exits: 1 },
        { ts: '2026-10-05T02:00:00Z', entries: -1, exits: 4 },
      ],
      'id',
      'Asia/Jakarta',
    );
    expect(rows.map((r) => r.ts)).toEqual(['2026-10-05T02:00:00Z', '2026-10-05T03:00:00Z']);
    expect(rows[0]?.label).toMatch(/09[.:]00/);
    expect(rows[0]?.entries).toBe(0);
    expect(trafficTotals(rows)).toEqual({ entries: 5, exits: 6 });
  });

  it('counts open alerts per severity in severity order', () => {
    expect(severityCounts({ high: 2, low: 1, bogus: 5 })).toEqual([
      { severity: 'critical', count: 0 },
      { severity: 'high', count: 2 },
      { severity: 'medium', count: 0 },
      { severity: 'low', count: 1 },
    ]);
  });

  it('summarises zones, queues, staff coverage and the role split', () => {
    const zone = (type: DashboardZone['type']): DashboardZone => ({ zone_id: type, zone_name: type, type, occupancy: 1, employees: 0, customers: 1, capacity: null, pct: null });
    expect(occupancyZones([zone('work'), zone('entrance_line'), zone('queue')]).map((z) => z.type)).toEqual(['work', 'queue']);
    expect(
      queueSummary([
        { zone_id: 'q1', zone_name: 'Kasir', length: 3, wait_seconds: 90 },
        { zone_id: 'q2', zone_name: 'Bar', length: 2, wait_seconds: null },
      ]),
    ).toEqual({ people: 5, longestWait: 90 });
    expect(queueSummary([])).toEqual({ people: 0, longestWait: null });
    expect(coverageTone(95)).toBe('success');
    expect(coverageTone(70)).toBe('warning');
    expect(coverageTone(69.9)).toBe('critical');
    expect(coverageTone(null)).toBeNull();
    expect(roleSplit(1, 2)).toEqual({ employeePct: 33.3, customerPct: 66.7 });
    expect(roleSplit(0, 0)).toEqual({ employeePct: 0, customerPct: 0 });
    expect(OPEN_ALERTS_LINK).toBe('/events?status=new,acknowledged&range=last_30d');
  });
});
