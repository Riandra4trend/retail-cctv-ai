import { describe, expect, it } from 'vitest';
import { evaluateGoal, evaluateKpis, goalTally, reviewRate } from './kpisGoals';

describe('evaluateGoal', () => {
  it('alert precision: at least 0.85 (ratio)', () => {
    expect(evaluateGoal('alert_precision', 0.9)).toBe('met');
    expect(evaluateGoal('alert_precision', 0.85)).toBe('met');
    expect(evaluateGoal('alert_precision', 0.849)).toBe('not_met');
    expect(evaluateGoal('alert_precision', 0)).toBe('not_met');
  });

  it('p95 alert latency: at most 10 000 ms', () => {
    expect(evaluateGoal('alert_latency_p95_ms', 3200)).toBe('met');
    expect(evaluateGoal('alert_latency_p95_ms', 10_000)).toBe('met');
    expect(evaluateGoal('alert_latency_p95_ms', 10_000.5)).toBe('not_met');
  });

  it('entry count error: within ±5 % in both directions', () => {
    expect(evaluateGoal('entry_count_error_pct', 0)).toBe('met');
    expect(evaluateGoal('entry_count_error_pct', 5)).toBe('met');
    expect(evaluateGoal('entry_count_error_pct', -5)).toBe('met');
    expect(evaluateGoal('entry_count_error_pct', 5.01)).toBe('not_met');
    expect(evaluateGoal('entry_count_error_pct', -7.5)).toBe('not_met');
  });

  it('queue wait change: a reduction of at least 15 %', () => {
    expect(evaluateGoal('queue_wait_change_pct', -20)).toBe('met');
    expect(evaluateGoal('queue_wait_change_pct', -15)).toBe('met');
    expect(evaluateGoal('queue_wait_change_pct', -14.9)).toBe('not_met');
    expect(evaluateGoal('queue_wait_change_pct', 10)).toBe('not_met');
  });

  it('reports missing values as no data', () => {
    expect(evaluateGoal('alert_precision', null)).toBe('no_data');
    expect(evaluateGoal('alert_latency_p95_ms', undefined)).toBe('no_data');
    expect(evaluateGoal('entry_count_error_pct', Number.NaN)).toBe('no_data');
    expect(evaluateGoal('queue_wait_change_pct', Number.POSITIVE_INFINITY)).toBe('no_data');
  });
});

describe('evaluateKpis / goalTally', () => {
  it('evaluates every goal and counts them', () => {
    const statuses = evaluateKpis({
      alert_precision: 0.91,
      alert_latency_p95_ms: 12_500,
      entry_count_error_pct: -3.2,
      queue_wait_change_pct: null,
      events_total: 120,
      events_reviewed: 80,
    });
    expect(statuses).toEqual({
      alert_precision: 'met',
      alert_latency_p95_ms: 'not_met',
      entry_count_error_pct: 'met',
      queue_wait_change_pct: 'no_data',
    });
    expect(goalTally(statuses)).toEqual({ met: 2, withData: 3, total: 4 });
  });
});

describe('reviewRate', () => {
  it('is the reviewed share, or null without events', () => {
    expect(reviewRate(200, 50)).toBe(0.25);
    expect(reviewRate(0, 0)).toBeNull();
    expect(reviewRate(10, 12)).toBe(1);
  });
});
