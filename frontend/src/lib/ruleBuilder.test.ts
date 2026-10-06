import { describe, expect, it } from 'vitest';
import type { RuleSpec } from '@/contracts';
import { CATALOG, METRICS, TEMPLATES, metricByKey } from '@/test/fixtures';
import {
  actionTargetError,
  adaptThreshold,
  coerceThreshold,
  createDefaultRuleSpec,
  describeRule,
  isMetricAvailable,
  joinSeconds,
  metricsForSubject,
  normalizeRuleSpec,
  operatorsForMetric,
  operatorsForValueType,
  specFromTemplate,
  splitSeconds,
  validateRuleSpec,
  withMetric,
  withOperator,
  withSubject,
} from './ruleBuilder';

const flags = CATALOG.feature_flags;

function base(partial: Partial<RuleSpec> = {}): RuleSpec {
  return { ...createDefaultRuleSpec(), name: 'Phone', ...partial };
}

describe('operators per value type', () => {
  it('mirrors OPERATORS_BY_TYPE', () => {
    expect(operatorsForValueType('bool')).toEqual(['==', '!=']);
    expect(operatorsForValueType('number')).toEqual(['>', '>=', '<', '<=', '==', '!=']);
    expect(operatorsForValueType('enum')).toEqual(['==', '!=', 'in']);
    expect(operatorsForMetric(metricByKey('occupancy_pct'))).toContain('>');
    expect(operatorsForMetric(undefined)).toEqual([]);
  });
});

describe('metric filtering by subject and feature flags', () => {
  it('lists only metrics for the subject', () => {
    const keys = metricsForSubject(METRICS, 'employee', flags).map((o) => o.metric.key);
    expect(keys).toEqual(['outside_assigned_zone', 'phone_use', 'activity_state', 'in_zone']);
    const store = metricsForSubject(METRICS, 'store', flags).map((o) => o.metric.key);
    expect(store).toContain('occupancy_pct');
    expect(store).not.toContain('queue_length');
    expect(metricsForSubject(METRICS, 'camera', flags)).toHaveLength(4);
  });

  it('flags disabled features instead of hiding them', () => {
    const customer = metricsForSubject(METRICS, 'customer', flags);
    const food = customer.find((o) => o.metric.key === 'outside_food');
    expect(food?.available).toBe(false);
    expect(isMetricAvailable(metricByKey('outside_food'), { outside_food: true })).toBe(true);
    expect(isMetricAvailable(metricByKey('phone_use'), {})).toBe(true);
  });
});

describe('threshold coercion (mirrors _coerce_threshold)', () => {
  const phone = metricByKey('phone_use');
  const occ = metricByKey('occupancy_pct');
  const activity = metricByKey('activity_state');

  it('coerces booleans', () => {
    expect(coerceThreshold(phone, '==', 'true')).toEqual({ ok: true, value: true });
    expect(coerceThreshold(phone, '==', 'tidak')).toEqual({ ok: true, value: false });
    expect(coerceThreshold(phone, '==', 1)).toEqual({ ok: true, value: true });
    expect(coerceThreshold(phone, '==', 'maybe')).toEqual({ ok: false, error: { code: 'bool_required' } });
  });

  it('coerces numbers with bounds', () => {
    expect(coerceThreshold(occ, '>', '80%')).toEqual({ ok: true, value: 80 });
    expect(coerceThreshold(occ, '>', '12,5')).toEqual({ ok: true, value: 12.5 });
    expect(coerceThreshold(occ, '>', true)).toEqual({ ok: false, error: { code: 'number_required' } });
    expect(coerceThreshold(occ, '>', '')).toEqual({ ok: false, error: { code: 'number_required' } });
    expect(coerceThreshold(occ, '>', 'inf')).toEqual({ ok: false, error: { code: 'not_finite' } });
    expect(coerceThreshold(occ, '>', 5000)).toEqual({ ok: false, error: { code: 'above_max', max: 1000 } });
    expect(coerceThreshold(occ, '>', -1)).toEqual({ ok: false, error: { code: 'below_min', min: 0 } });
  });

  it('coerces enums', () => {
    expect(coerceThreshold(activity, 'in', ['Idle', 'sitting', 'idle'])).toEqual({ ok: true, value: ['idle', 'sitting'] });
    expect(coerceThreshold(activity, '==', ['idle'])).toEqual({ ok: true, value: 'idle' });
    expect(coerceThreshold(activity, '==', 'dancing')).toEqual({ ok: false, error: { code: 'invalid_value', value: 'dancing' } });
    expect(coerceThreshold(activity, '==', ['idle', 'sitting'])).toEqual({ ok: false, error: { code: 'use_in_operator' } });
    expect(coerceThreshold(activity, 'in', [])).toEqual({ ok: false, error: { code: 'list_required' } });
  });

  it('adapts thresholds when the operator changes', () => {
    expect(adaptThreshold(activity, 'in', 'idle')).toEqual(['idle']);
    expect(adaptThreshold(activity, '==', ['sitting', 'idle'])).toBe('sitting');
    expect(adaptThreshold(occ, '>', 'abc')).toBe(0);
  });
});

describe('state transitions', () => {
  it('switching subject picks a compatible metric', () => {
    const spec = withSubject(base(), 'store', METRICS, flags);
    expect(spec.subject).toBe('store');
    expect(spec.metric).toBe('occupancy_count');
    expect(spec.operator).toBe('>');
    expect(spec.threshold).toBe(0);
  });

  it('keeps the metric when it still applies', () => {
    const spec = withSubject(base(), 'customer', METRICS, flags);
    expect(spec.metric).toBe('phone_use');
  });

  it('skips unavailable metrics', () => {
    const spec = withSubject(base({ metric: 'outside_food', subject: 'customer' }), 'customer', METRICS, flags);
    expect(spec.metric).not.toBe('outside_food');
  });

  it('switching metric resets operator and threshold', () => {
    const spec = withMetric(base(), metricByKey('activity_state'));
    expect(spec.operator).toBe('==');
    expect(spec.threshold).toBe('working');
    const inSpec = withOperator(spec, 'in', metricByKey('activity_state'));
    expect(inSpec.threshold).toEqual(['working']);
  });

  it('splits and joins durations', () => {
    expect(splitSeconds(185)).toEqual({ minutes: 3, seconds: 5 });
    expect(joinSeconds(3, 5)).toBe(185);
    expect(joinSeconds(Number.NaN, 4)).toBe(4);
  });
});

describe('validateRuleSpec (mirrors RuleSpec validators)', () => {
  const codes = (spec: RuleSpec) => validateRuleSpec(spec, METRICS.find((m) => m.key === spec.metric)).map((i) => i.code);

  it('accepts the templates', () => {
    for (const t of TEMPLATES) expect(codes(specFromTemplate(t, 'en'))).toEqual([]);
  });

  it('checks metric/subject compatibility and operators', () => {
    expect(codes(base({ subject: 'store' }))).toContain('subject_not_allowed');
    expect(codes(base({ operator: '>' }))).toContain('operator_not_allowed');
  });

  it('requires a zone scope for in_zone and restricts zone types', () => {
    expect(codes(base({ subject: 'customer', metric: 'in_zone' }))).toContain('zone_scope_required');
    const ok = base({ subject: 'customer', metric: 'in_zone', scope: { ...base().scope, zone_types: ['staff_only'] } });
    expect(codes(ok)).toEqual([]);
    const queue = base({
      subject: 'zone',
      metric: 'queue_length',
      operator: '>',
      threshold: 5,
      scope: { ...base().scope, zone_types: ['seating'] },
    });
    expect(codes(queue)).toContain('zone_types_not_allowed');
  });

  it('needs windows for custom schedules', () => {
    expect(codes(base({ schedule: { mode: 'custom', windows: [] } }))).toContain('windows_required');
    expect(codes(base({ schedule: { mode: 'custom', windows: [{ days: [0], start: '08:00', end: '12:00' }] } }))).toEqual([]);
    expect(codes(base({ schedule: { mode: 'custom', windows: [{ days: [], start: '08:00', end: '25:00' }] } }))).toEqual([
      'window_days_required',
      'window_time_invalid',
    ]);
  });

  it('validates names, ranges and action targets', () => {
    expect(codes(base({ name: '   ' }))).toContain('required');
    expect(codes(base({ duration_seconds: 90000 }))).toContain('out_of_range');
    expect(actionTargetError('webhook', 'ftp://x')).toBe('webhook');
    expect(actionTargetError('whatsapp', '0812345')).toBe('whatsapp');
    expect(actionTargetError('email', 'not-an-email')).toBe('email');
    expect(actionTargetError('telegram', '@store_alerts')).toBeNull();
    expect(actionTargetError('telegram', '-1001234567')).toBeNull();
    expect(actionTargetError('in_app', 'ignored')).toBeNull();
    expect(codes(base({ actions: [{ channel: 'email', target: 'nope', notify_on_resolve: false }] }))).toContain('target_email');
    expect(codes(base({ scope: { ...base().scope, roles: ['bad/role'] } }))).toContain('invalid_role');
  });
});

describe('normalizeRuleSpec', () => {
  it('dedupes actions, drops in-app targets and normalizes roles', () => {
    const spec = normalizeRuleSpec(
      base({
        name: '  Phone   use ',
        actions: [
          { channel: 'in_app', target: 'ignored', notify_on_resolve: false },
          { channel: 'in_app', target: null, notify_on_resolve: false },
          { channel: 'telegram', target: ' -1001234567 ', notify_on_resolve: true },
        ],
        scope: { ...base().scope, roles: ['Barista', 'barista'] },
        schedule: { mode: 'custom', windows: [{ days: [2, 0, 2], start: '07:00:00', end: '15:00' }] },
      }),
      metricByKey('phone_use'),
    );
    expect(spec.name).toBe('Phone use');
    expect(spec.actions).toEqual([
      { channel: 'in_app', target: null, notify_on_resolve: false },
      { channel: 'telegram', target: '-1001234567', notify_on_resolve: true },
    ]);
    expect(spec.scope.roles).toEqual(['barista']);
    expect(spec.schedule.windows[0]).toEqual({ days: [0, 2], start: '07:00', end: '15:00' });
  });
});

describe('describeRule (mirrors describe_rule)', () => {
  it('matches the backend for every fixture template in both languages', () => {
    for (const t of TEMPLATES) {
      const m = metricByKey(t.spec.metric);
      expect(describeRule(t.spec, m, 'en')).toBe(t.description_en);
      expect(describeRule(t.spec, m, 'id')).toBe(t.description_id);
    }
  });

  it('describes negated booleans and enum lists', () => {
    expect(describeRule(base({ operator: '!=' }), metricByKey('phone_use'), 'en')).toBe(
      'Employee: not using phone for more than 3 min during shift',
    );
    const enumSpec = base({ metric: 'activity_state', operator: 'in', threshold: ['idle', 'sitting'], duration_seconds: 0, schedule: { mode: 'always', windows: [] } });
    expect(describeRule(enumSpec, metricByKey('activity_state'), 'en')).toBe('Employee: activity state is one of idle, sitting');
    const wait = base({ subject: 'zone', metric: 'queue_wait_seconds', operator: '>', threshold: 300, duration_seconds: 0, schedule: { mode: 'always', windows: [] } });
    expect(describeRule(wait, metricByKey('queue_wait_seconds'), 'id')).toBe('Zona: estimasi waktu tunggu lebih dari 5 mnt');
  });
});
