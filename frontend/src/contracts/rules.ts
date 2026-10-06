/**
 * Mirror of `contracts/cctv_contracts/rules.py` (CV-FR-80/81).
 *
 * A rule = subject + metric + operator + threshold + duration + schedule + scope + severity +
 * cooldown + actions. The backend validates with the same Python code the edge evaluates with;
 * the helpers in `lib/ruleBuilder.ts` mirror that validation for instant feedback only.
 */
import type { ActivityState, AlertChannel, Severity, ZoneType } from './enums';
import type { TimeWindow } from './schedule';

type UUID = string;

export const RULE_SUBJECTS = ['employee', 'customer', 'person', 'zone', 'store', 'camera'] as const;
export type RuleSubject = (typeof RULE_SUBJECTS)[number];

export const TRACK_SUBJECTS: readonly RuleSubject[] = ['employee', 'customer', 'person'];

export const RULE_METRICS = [
  'outside_assigned_zone',
  'phone_use',
  'activity_state',
  'in_zone',
  'occupancy_count',
  'occupancy_pct',
  'density',
  'queue_length',
  'queue_wait_seconds',
  'staff_count',
  'customer_count',
  'bottleneck',
  'outside_food',
  'camera_offline',
  'camera_blocked',
  'camera_moved',
  'camera_low_light',
] as const;
export type RuleMetric = (typeof RULE_METRICS)[number];

export const VALUE_TYPES = ['bool', 'number', 'enum'] as const;
export type ValueType = (typeof VALUE_TYPES)[number];

export const OPERATORS = ['>', '>=', '<', '<=', '==', '!=', 'in'] as const;
export type Operator = (typeof OPERATORS)[number];

export const OPERATORS_BY_TYPE: Record<ValueType, readonly Operator[]> = {
  bool: ['==', '!='],
  number: ['>', '>=', '<', '<=', '==', '!='],
  enum: ['==', '!=', 'in'],
};

export const SCHEDULE_MODES = ['always', 'opening_hours', 'shift', 'custom'] as const;
export type ScheduleMode = (typeof SCHEDULE_MODES)[number];

/** `MetricSpec.to_dict()` */
export interface MetricSpecDict {
  key: RuleMetric;
  value_type: ValueType;
  subjects: RuleSubject[];
  priority: 'P0' | 'P1' | 'P2' | string;
  label_en: string;
  label_id: string;
  description: string;
  unit: string | null;
  min_value: number | null;
  max_value: number | null;
  enum_values: string[];
  operators: Operator[];
  requires_zone_scope: boolean;
  zone_types: ZoneType[];
  feature_flag: string | null;
}

export interface RuleSchedule {
  mode: ScheduleMode;
  windows: TimeWindow[];
}

/** Empty lists mean "no restriction" for that dimension. */
export interface RuleScope {
  store_ids: UUID[];
  camera_ids: UUID[];
  zone_ids: UUID[];
  zone_types: ZoneType[];
  roles: string[];
}

/** `target = null` uses the store's default recipients. */
export interface RuleAction {
  channel: AlertChannel;
  target: string | null;
  notify_on_resolve: boolean;
}

export type Threshold = boolean | number | string | string[];

/** `RuleSpec` serialized to JSON. */
export interface RuleSpec {
  name: string;
  description: string | null;
  enabled: boolean;
  subject: RuleSubject;
  metric: RuleMetric;
  operator: Operator;
  threshold: Threshold;
  duration_seconds: number;
  grace_seconds: number;
  cooldown_seconds: number;
  schedule: RuleSchedule;
  scope: RuleScope;
  severity: Severity;
  actions: RuleAction[];
  template: string | null;
}

/** `RuleTemplate.to_dict()` */
export interface RuleTemplateDict {
  key: string;
  priority: 'P0' | 'P1' | 'P2' | string;
  name_en: string;
  name_id: string;
  starter: boolean;
  auto_create: boolean;
  spec: RuleSpec;
  description_en: string;
  description_id: string;
}

/** Field bounds from the Pydantic model. */
export const RULE_LIMITS = {
  nameMax: 120,
  descriptionMax: 1000,
  durationMax: 86_400,
  graceMax: 600,
  cooldownMax: 86_400,
  windowsMax: 28,
  actionsMax: 20,
  targetMax: 500,
  rolesMax: 50,
} as const;

export const RULE_DEFAULTS = {
  duration_seconds: 0,
  grace_seconds: 3,
  cooldown_seconds: 300,
  severity: 'medium' as Severity,
};

/** The four starter rules from the PRD (CV-FR-80). */
export const STARTER_TEMPLATE_KEYS = [
  'employee_outside_zone',
  'employee_phone_use',
  'store_occupancy_high',
  'outside_food',
] as const;

export const TELEGRAM_TARGET_RE = /^(-?\d{3,20}|@[A-Za-z][A-Za-z0-9_]{3,64})$/;
export const PHONE_TARGET_RE = /^\+[1-9]\d{6,14}$/;
export const EMAIL_TARGET_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
export const ROLE_NAME_RE = /^[a-z0-9][a-z0-9 _-]{0,63}$/;

/**
 * `normalize_role`: staff role names are case-insensitive identifiers such as `barista`.
 * Returns `null` when the name is invalid.
 */
export function normalizeRole(role: string): string | null {
  const name = role.trim().toLowerCase().split(/\s+/).filter(Boolean).join(' ');
  return ROLE_NAME_RE.test(name) ? name : null;
}

/** Activity states usable as `activity_state` thresholds (everything except `unknown`). */
export const ACTIVITY_THRESHOLD_VALUES: readonly ActivityState[] = [
  'working',
  'walking',
  'standing',
  'sitting',
  'idle',
  'eating',
  'using_phone',
  'outside_zone',
  'queueing',
  'drinking',
  'carrying_food',
  'carrying_drink',
];
