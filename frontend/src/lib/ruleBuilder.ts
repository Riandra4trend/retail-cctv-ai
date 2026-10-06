/**
 * Rule builder logic mirroring `cctv_contracts.rules` (CV-FR-80/81). The backend validation
 * (`POST /rules/validate`) stays authoritative; these helpers give instant, offline feedback and
 * keep the builder's state consistent while the user switches subject / metric / operator.
 */
import {
  ACTIVITY_THRESHOLD_VALUES,
  EMAIL_TARGET_RE,
  OPERATORS_BY_TYPE,
  PHONE_TARGET_RE,
  RULE_LIMITS,
  TELEGRAM_TARGET_RE,
  isValidLocalTime,
  normalizeLocalTime,
  normalizeRole,
  type AlertChannel,
  type MetricSpecDict,
  type Operator,
  type RuleAction,
  type RuleMetric,
  type RuleSpec,
  type RuleSubject,
  type RuleTemplateDict,
  type Threshold,
  type ValueType,
  type ZoneType,
} from '@/contracts';
import type { Locale } from '@/api/types';
import { formatDuration } from './format';

type MetricLike = Pick<MetricSpecDict, 'value_type' | 'min_value' | 'max_value' | 'enum_values'>;

// --------------------------------------------------------------------------------------------
// Operators and metrics
// --------------------------------------------------------------------------------------------

export function operatorsForValueType(valueType: ValueType): readonly Operator[] {
  return OPERATORS_BY_TYPE[valueType];
}

/** Operators allowed for a metric (the catalog lists them; fall back to the value type). */
export function operatorsForMetric(metric: MetricSpecDict | null | undefined): readonly Operator[] {
  if (!metric) return [];
  const byType = OPERATORS_BY_TYPE[metric.value_type];
  const listed = metric.operators?.filter((op) => byType.includes(op));
  return listed && listed.length > 0 ? listed : byType;
}

/** A metric is unavailable when its feature flag is explicitly off (e.g. `outside_food`). */
export function isMetricAvailable(metric: Pick<MetricSpecDict, 'feature_flag'>, flags: Record<string, boolean>): boolean {
  return !metric.feature_flag || flags[metric.feature_flag] !== false;
}

export interface MetricOption {
  metric: MetricSpecDict;
  available: boolean;
}

/** Metrics that apply to a subject, keeping catalog order; disabled features are flagged. */
export function metricsForSubject(
  metrics: readonly MetricSpecDict[],
  subject: RuleSubject,
  flags: Record<string, boolean>,
): MetricOption[] {
  return metrics
    .filter((m) => m.subjects.includes(subject))
    .map((metric) => ({ metric, available: isMetricAvailable(metric, flags) }));
}

export function findMetric(metrics: readonly MetricSpecDict[], key: RuleMetric | string | null | undefined): MetricSpecDict | undefined {
  return key ? metrics.find((m) => m.key === key) : undefined;
}

export function metricLabel(metric: Pick<MetricSpecDict, 'label_en' | 'label_id' | 'key'> | undefined, lang: Locale): string {
  if (!metric) return '';
  return lang === 'id' ? metric.label_id : metric.label_en;
}

// --------------------------------------------------------------------------------------------
// Threshold coercion (mirrors _coerce_threshold)
// --------------------------------------------------------------------------------------------

export type ThresholdError =
  | { code: 'bool_required' }
  | { code: 'number_required' }
  | { code: 'not_finite' }
  | { code: 'below_min'; min: number }
  | { code: 'above_max'; max: number }
  | { code: 'list_required' }
  | { code: 'invalid_value'; value: string }
  | { code: 'use_in_operator' };

export type CoerceResult = { ok: true; value: Threshold } | { ok: false; error: ThresholdError };

const TRUE_WORDS = new Set(['true', 'yes', '1', 'ya', 'benar']);
const FALSE_WORDS = new Set(['false', 'no', '0', 'tidak', 'salah']);
const NUMBER_RE = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const NON_FINITE_RE = /^[+-]?(inf|infinity|nan)$/i;

export function coerceThreshold(metric: MetricLike, operator: Operator, threshold: unknown): CoerceResult {
  if (metric.value_type === 'bool') {
    if (typeof threshold === 'boolean') return { ok: true, value: threshold };
    if (typeof threshold === 'string') {
      const low = threshold.trim().toLowerCase();
      if (TRUE_WORDS.has(low)) return { ok: true, value: true };
      if (FALSE_WORDS.has(low)) return { ok: true, value: false };
    }
    if (typeof threshold === 'number' && (threshold === 0 || threshold === 1)) return { ok: true, value: threshold === 1 };
    return { ok: false, error: { code: 'bool_required' } };
  }

  if (metric.value_type === 'number') {
    let value: number;
    if (typeof threshold === 'boolean') return { ok: false, error: { code: 'number_required' } };
    if (typeof threshold === 'number') {
      value = threshold;
    } else if (typeof threshold === 'string') {
      const text = threshold.trim().replace(/%+$/, '').replace(',', '.').trim();
      if (NON_FINITE_RE.test(text)) return { ok: false, error: { code: 'not_finite' } };
      if (!NUMBER_RE.test(text)) return { ok: false, error: { code: 'number_required' } };
      value = Number(text);
    } else {
      return { ok: false, error: { code: 'number_required' } };
    }
    if (!Number.isFinite(value)) return { ok: false, error: { code: 'not_finite' } };
    if (metric.min_value !== null && value < metric.min_value) return { ok: false, error: { code: 'below_min', min: metric.min_value } };
    if (metric.max_value !== null && value > metric.max_value) return { ok: false, error: { code: 'above_max', max: metric.max_value } };
    return { ok: true, value };
  }

  // enum
  const allowed = new Set(metric.enum_values);
  if (operator === 'in') {
    const items = typeof threshold === 'string' ? [threshold] : threshold;
    if (!Array.isArray(items) || items.length === 0) return { ok: false, error: { code: 'list_required' } };
    const values: string[] = [];
    for (const item of items) {
      const s = String(item).trim().toLowerCase();
      if (!allowed.has(s)) return { ok: false, error: { code: 'invalid_value', value: String(item) } };
      if (!values.includes(s)) values.push(s);
    }
    return { ok: true, value: values };
  }
  let single = threshold;
  if (Array.isArray(single)) {
    if (single.length !== 1) return { ok: false, error: { code: 'use_in_operator' } };
    single = single[0];
  }
  const s = String(single ?? '').trim().toLowerCase();
  if (!allowed.has(s)) return { ok: false, error: { code: 'invalid_value', value: String(single ?? '') } };
  return { ok: true, value: s };
}

export function defaultThreshold(metric: MetricLike, operator: Operator): Threshold {
  if (metric.value_type === 'bool') return true;
  if (metric.value_type === 'number') return Math.max(0, metric.min_value ?? 0);
  const first = metric.enum_values[0] ?? ACTIVITY_THRESHOLD_VALUES[0] ?? 'idle';
  return operator === 'in' ? [first] : first;
}

/** Keeps the current threshold when it is still valid for (metric, operator), else adapts it. */
export function adaptThreshold(metric: MetricLike, operator: Operator, current: unknown): Threshold {
  if (metric.value_type === 'enum') {
    if (operator === 'in' && typeof current === 'string') {
      const r = coerceThreshold(metric, operator, [current]);
      if (r.ok) return r.value;
    }
    if (operator !== 'in' && Array.isArray(current) && current.length > 0) {
      const r = coerceThreshold(metric, operator, current[0]);
      if (r.ok) return r.value;
    }
  }
  const r = coerceThreshold(metric, operator, current);
  return r.ok ? r.value : defaultThreshold(metric, operator);
}

// --------------------------------------------------------------------------------------------
// Spec construction and transitions
// --------------------------------------------------------------------------------------------

export function defaultActions(): RuleAction[] {
  return [{ channel: 'in_app', target: null, notify_on_resolve: false }];
}

export function createDefaultRuleSpec(): RuleSpec {
  return {
    name: '',
    description: null,
    enabled: true,
    subject: 'employee',
    metric: 'phone_use',
    operator: '==',
    threshold: true,
    duration_seconds: 180,
    grace_seconds: 3,
    cooldown_seconds: 300,
    schedule: { mode: 'shift', windows: [] },
    scope: { store_ids: [], camera_ids: [], zone_ids: [], zone_types: [], roles: [] },
    severity: 'medium',
    actions: defaultActions(),
    template: null,
  };
}

/** Fills missing fields of a (possibly partial) spec from the API with contract defaults. */
export function completeRuleSpec(partial: Partial<RuleSpec>): RuleSpec {
  const base = createDefaultRuleSpec();
  return {
    ...base,
    ...partial,
    description: partial.description ?? null,
    template: partial.template ?? null,
    schedule: {
      mode: partial.schedule?.mode ?? 'always',
      windows: (partial.schedule?.windows ?? []).map((w) => ({
        days: [...(w.days ?? [])],
        start: normalizeLocalTime(w.start),
        end: normalizeLocalTime(w.end),
      })),
    },
    scope: {
      store_ids: [...(partial.scope?.store_ids ?? [])],
      camera_ids: [...(partial.scope?.camera_ids ?? [])],
      zone_ids: [...(partial.scope?.zone_ids ?? [])],
      zone_types: [...(partial.scope?.zone_types ?? [])],
      roles: [...(partial.scope?.roles ?? [])],
    },
    actions: (partial.actions ?? defaultActions()).map((a) => ({
      channel: a.channel,
      target: a.target ?? null,
      notify_on_resolve: a.notify_on_resolve ?? false,
    })),
  };
}

export function specFromTemplate(template: RuleTemplateDict, lang: Locale): RuleSpec {
  return completeRuleSpec({
    ...template.spec,
    name: lang === 'id' ? template.name_id : template.name_en,
    template: template.key,
  });
}

/** Switches the subject; keeps the metric when it still applies, else picks the first available one. */
export function withSubject(
  spec: RuleSpec,
  subject: RuleSubject,
  metrics: readonly MetricSpecDict[],
  flags: Record<string, boolean>,
): RuleSpec {
  const options = metricsForSubject(metrics, subject, flags);
  const keep = options.find((o) => o.metric.key === spec.metric && o.available);
  const next = keep?.metric ?? options.find((o) => o.available)?.metric ?? options[0]?.metric;
  if (!next) return { ...spec, subject };
  return withMetric({ ...spec, subject }, next, findMetric(metrics, spec.metric));
}

/**
 * Switches the metric. The operator is kept when the value type is unchanged and it is still
 * allowed; otherwise the metric's first operator is used (e.g. `>` for numbers).
 */
export function withMetric(spec: RuleSpec, metric: MetricSpecDict, previous?: MetricSpecDict): RuleSpec {
  const ops = operatorsForMetric(metric);
  const sameMetric = spec.metric === metric.key;
  const sameType = sameMetric || (previous !== undefined && previous.value_type === metric.value_type);
  const operator = sameType && ops.includes(spec.operator) ? spec.operator : (ops[0] ?? '==');
  const threshold = sameMetric ? adaptThreshold(metric, operator, spec.threshold) : defaultThreshold(metric, operator);
  return { ...spec, metric: metric.key, operator, threshold };
}

export function withOperator(spec: RuleSpec, operator: Operator, metric: MetricSpecDict): RuleSpec {
  return { ...spec, operator, threshold: adaptThreshold(metric, operator, spec.threshold) };
}

export function splitSeconds(total: number): { minutes: number; seconds: number } {
  const t = Math.max(0, Math.round(total || 0));
  return { minutes: Math.floor(t / 60), seconds: t % 60 };
}

export function joinSeconds(minutes: number, seconds: number): number {
  const m = Number.isFinite(minutes) ? Math.max(0, Math.floor(minutes)) : 0;
  const s = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return m * 60 + s;
}

// --------------------------------------------------------------------------------------------
// Validation (mirrors RuleSpec validators)
// --------------------------------------------------------------------------------------------

export type RuleField =
  | 'name'
  | 'description'
  | 'subject'
  | 'metric'
  | 'operator'
  | 'threshold'
  | 'duration_seconds'
  | 'grace_seconds'
  | 'cooldown_seconds'
  | 'schedule'
  | 'scope'
  | 'actions';

export interface RuleIssue {
  field: RuleField;
  code: string;
  params?: Record<string, string | number>;
}

export type TargetError = 'webhook' | 'email' | 'telegram' | 'whatsapp';

/** Validates a notification target like `RuleAction._check_target` (in-app targets are ignored). */
export function actionTargetError(channel: AlertChannel, target: string | null | undefined): TargetError | null {
  const t = target?.trim();
  if (channel === 'in_app' || !t) return null;
  if (channel === 'webhook' && !/^https?:\/\//.test(t)) return 'webhook';
  if (channel === 'email' && !EMAIL_TARGET_RE.test(t)) return 'email';
  if (channel === 'telegram' && !TELEGRAM_TARGET_RE.test(t)) return 'telegram';
  if (channel === 'whatsapp' && !PHONE_TARGET_RE.test(t)) return 'whatsapp';
  return null;
}

export function collapseName(name: string): string {
  return name.split(/\s+/).filter(Boolean).join(' ');
}

function checkRange(issues: RuleIssue[], field: RuleField, value: number, max: number) {
  if (!Number.isInteger(value) || value < 0 || value > max) issues.push({ field, code: 'out_of_range', params: { min: 0, max } });
}

export function validateRuleSpec(spec: RuleSpec, metric: MetricSpecDict | undefined): RuleIssue[] {
  const issues: RuleIssue[] = [];
  const name = collapseName(spec.name ?? '');
  if (!name) issues.push({ field: 'name', code: 'required' });
  else if (name.length > RULE_LIMITS.nameMax) issues.push({ field: 'name', code: 'too_long', params: { max: RULE_LIMITS.nameMax } });
  if (spec.description && spec.description.length > RULE_LIMITS.descriptionMax) {
    issues.push({ field: 'description', code: 'too_long', params: { max: RULE_LIMITS.descriptionMax } });
  }

  checkRange(issues, 'duration_seconds', spec.duration_seconds, RULE_LIMITS.durationMax);
  checkRange(issues, 'grace_seconds', spec.grace_seconds, RULE_LIMITS.graceMax);
  checkRange(issues, 'cooldown_seconds', spec.cooldown_seconds, RULE_LIMITS.cooldownMax);

  if (!metric) {
    issues.push({ field: 'metric', code: 'required' });
  } else {
    if (!metric.subjects.includes(spec.subject)) {
      issues.push({ field: 'subject', code: 'subject_not_allowed', params: { allowed: metric.subjects.join(', ') } });
    }
    const ops = operatorsForMetric(metric);
    if (!ops.includes(spec.operator)) {
      issues.push({ field: 'operator', code: 'operator_not_allowed', params: { allowed: ops.join(' ') } });
    } else {
      const r = coerceThreshold(metric, spec.operator, spec.threshold);
      if (!r.ok) {
        const { code, ...params } = r.error;
        issues.push({ field: 'threshold', code, params: params as Record<string, string | number> });
      }
    }
    const hasZoneFilter = spec.scope.zone_ids.length > 0 || spec.scope.zone_types.length > 0;
    if (metric.requires_zone_scope && !hasZoneFilter) issues.push({ field: 'scope', code: 'zone_scope_required' });
    if (
      metric.zone_types.length > 0 &&
      spec.subject === 'zone' &&
      spec.scope.zone_types.length > 0 &&
      !spec.scope.zone_types.every((z: ZoneType) => metric.zone_types.includes(z))
    ) {
      issues.push({ field: 'scope', code: 'zone_types_not_allowed', params: { types: metric.zone_types.join(', ') } });
    }
  }

  for (const role of spec.scope.roles) {
    if (!normalizeRole(role)) issues.push({ field: 'scope', code: 'invalid_role', params: { role } });
  }

  if (spec.schedule.mode === 'custom' && spec.schedule.windows.length === 0) {
    issues.push({ field: 'schedule', code: 'windows_required' });
  }
  if (spec.schedule.windows.length > RULE_LIMITS.windowsMax) {
    issues.push({ field: 'schedule', code: 'too_many_windows', params: { max: RULE_LIMITS.windowsMax } });
  }
  if (spec.schedule.mode === 'custom') {
    spec.schedule.windows.forEach((w, index) => {
      if (w.days.length === 0) issues.push({ field: 'schedule', code: 'window_days_required', params: { index: index + 1 } });
      if (!isValidLocalTime(w.start) || !isValidLocalTime(w.end)) {
        issues.push({ field: 'schedule', code: 'window_time_invalid', params: { index: index + 1 } });
      }
    });
  }

  if (spec.actions.length > RULE_LIMITS.actionsMax) issues.push({ field: 'actions', code: 'too_many_actions', params: { max: RULE_LIMITS.actionsMax } });
  spec.actions.forEach((a, index) => {
    const err = actionTargetError(a.channel, a.target);
    if (err) issues.push({ field: 'actions', code: `target_${err}`, params: { index: index + 1 } });
    if (a.target && a.target.length > RULE_LIMITS.targetMax) {
      issues.push({ field: 'actions', code: 'target_too_long', params: { index: index + 1, max: RULE_LIMITS.targetMax } });
    }
  });
  return issues;
}

/** Cleans a spec before sending it (same normalization the backend applies). */
export function normalizeRuleSpec(spec: RuleSpec, metric: MetricSpecDict | undefined): RuleSpec {
  let threshold = spec.threshold;
  if (metric) {
    const r = coerceThreshold(metric, spec.operator, spec.threshold);
    if (r.ok) threshold = r.value;
  }
  const seen = new Set<string>();
  const actions: RuleAction[] = [];
  for (const a of spec.actions) {
    const target = a.channel === 'in_app' ? null : a.target?.trim() || null;
    const key = `${a.channel}|${target ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    actions.push({ channel: a.channel, target, notify_on_resolve: a.notify_on_resolve });
  }
  const uniq = <T,>(list: readonly T[]) => Array.from(new Set(list));
  return {
    ...spec,
    name: collapseName(spec.name),
    description: spec.description?.trim() ? spec.description.trim() : null,
    threshold,
    schedule: {
      mode: spec.schedule.mode,
      windows: spec.schedule.windows.map((w) => ({
        days: uniq(w.days).sort((a, b) => a - b),
        start: normalizeLocalTime(w.start),
        end: normalizeLocalTime(w.end),
      })),
    },
    scope: {
      store_ids: uniq(spec.scope.store_ids),
      camera_ids: uniq(spec.scope.camera_ids),
      zone_ids: uniq(spec.scope.zone_ids),
      zone_types: uniq(spec.scope.zone_types),
      roles: uniq(spec.scope.roles.map((r) => normalizeRole(r) ?? r)),
    },
    actions,
  };
}

// --------------------------------------------------------------------------------------------
// Description (mirrors describe_rule) — used until the server's description arrives.
// --------------------------------------------------------------------------------------------

const SUBJECT_LABELS: Record<Locale, Record<RuleSubject, string>> = {
  en: { employee: 'Employee', customer: 'Customer', person: 'Person', zone: 'Zone', store: 'Store', camera: 'Camera' },
  id: { employee: 'Karyawan', customer: 'Pelanggan', person: 'Orang', zone: 'Zona', store: 'Toko', camera: 'Kamera' },
};

const OPERATOR_LABELS: Record<Locale, Record<Operator, string>> = {
  en: { '>': 'above', '>=': 'at least', '<': 'below', '<=': 'at most', '==': 'is', '!=': 'is not', in: 'is one of' },
  id: {
    '>': 'lebih dari',
    '>=': 'minimal',
    '<': 'kurang dari',
    '<=': 'maksimal',
    '==': 'adalah',
    '!=': 'bukan',
    in: 'salah satu dari',
  },
};

const SCHEDULE_LABELS: Record<Locale, Record<RuleSpec['schedule']['mode'], string>> = {
  en: { always: '', opening_hours: 'during opening hours', shift: 'during shift', custom: 'during scheduled hours' },
  id: { always: '', opening_hours: 'selama jam buka', shift: 'selama shift', custom: 'selama jam terjadwal' },
};

const UNIT_LABELS: Record<Locale, Record<string, string>> = {
  en: { people: 'people', 'people/m2': 'people/m²' },
  id: { people: 'orang', 'people/m2': 'orang/m²' },
};

/** Python's `f"{x:g}"` for the value ranges used by thresholds. */
function formatG(x: number): string {
  return String(Number(x.toPrecision(6)));
}

export function describeRule(spec: RuleSpec, metric: MetricSpecDict, lang: Locale): string {
  const subject = SUBJECT_LABELS[lang][spec.subject];
  const label = metricLabel(metric, lang).toLowerCase();
  let text: string;
  if (metric.value_type === 'bool') {
    const positive = (spec.operator === '==') === Boolean(spec.threshold);
    text = `${subject}: ${positive ? '' : lang === 'id' ? 'tidak ' : 'not '}${label}`;
  } else {
    const op = OPERATOR_LABELS[lang][spec.operator];
    let thr: string;
    if (Array.isArray(spec.threshold)) {
      thr = spec.threshold.join(', ');
    } else if (typeof spec.threshold === 'number') {
      thr = formatG(spec.threshold);
      if (metric.unit === '%') thr += '%';
      else if (metric.unit === 's') thr = formatDuration(spec.threshold, lang);
      else if (metric.unit) thr += ` ${UNIT_LABELS[lang][metric.unit] ?? metric.unit}`;
    } else {
      thr = String(spec.threshold);
    }
    text = `${subject}: ${label} ${op} ${thr}`;
  }
  if (spec.duration_seconds) {
    text += ` ${lang === 'id' ? 'selama lebih dari' : 'for more than'} ${formatDuration(spec.duration_seconds, lang)}`;
  }
  const sched = SCHEDULE_LABELS[lang][spec.schedule.mode];
  if (sched) text += ` ${sched}`;
  return text;
}
