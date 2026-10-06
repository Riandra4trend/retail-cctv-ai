/**
 * Pure state for the rule editor (CV-FR-80/81). A reducer over `RuleSpec` that keeps subject /
 * metric / operator / threshold / scope consistent with the helpers in `@/lib/ruleBuilder`, plus
 * helpers for saving, dirty checks, scope dimensions per subject and section navigation.
 */
import type { RuleFromTextResponse, UUID } from '@/api/types';
import {
  RULE_LIMITS,
  localTimeToMinutes,
  type AlertChannel,
  type MetricSpecDict,
  type Operator,
  type RuleAction,
  type RuleMetric,
  type RuleScope,
  type RuleSpec,
  type RuleSubject,
  type ScheduleMode,
  type Threshold,
  type TimeWindow,
  type ZoneType,
} from '@/contracts';
import { coerceThreshold, findMetric, normalizeRuleSpec, withMetric, withOperator, withSubject, type RuleField, type RuleIssue } from '@/lib/ruleBuilder';

/** A new rule is created for the selected store or for the whole organization (`store_id = null`). */
export type ScopeKind = 'store' | 'org';

export interface EditorState {
  spec: RuleSpec;
  scopeKind: ScopeKind;
}

/** Catalog data the reducer needs to keep the condition valid. */
export interface BuilderCatalog {
  metrics: readonly MetricSpecDict[];
  flags: Record<string, boolean>;
}

type SimplePatch = Partial<
  Pick<RuleSpec, 'name' | 'description' | 'enabled' | 'severity' | 'duration_seconds' | 'grace_seconds' | 'cooldown_seconds'>
>;

export type BuilderAction =
  | { type: 'replace'; spec: RuleSpec }
  | { type: 'patch'; patch: SimplePatch }
  | { type: 'subject'; subject: RuleSubject; catalog: BuilderCatalog }
  | { type: 'metric'; metric: RuleMetric; catalog: BuilderCatalog }
  | { type: 'operator'; operator: Operator; metric: MetricSpecDict }
  | { type: 'threshold'; threshold: Threshold }
  | { type: 'boolChoice'; positive: boolean }
  | { type: 'scheduleMode'; mode: ScheduleMode }
  | { type: 'addWindow' }
  | { type: 'updateWindow'; index: number; patch: Partial<TimeWindow> }
  | { type: 'toggleWindowDay'; index: number; day: number }
  | { type: 'removeWindow'; index: number }
  | { type: 'scope'; patch: Partial<RuleScope> }
  | { type: 'scopeKind'; kind: ScopeKind }
  | { type: 'addAction'; channels: readonly AlertChannel[] }
  | { type: 'updateAction'; index: number; patch: Partial<RuleAction> }
  | { type: 'removeAction'; index: number };

// --------------------------------------------------------------------------------------------
// Spec helpers
// --------------------------------------------------------------------------------------------

/** Exactly the `RuleSpec` fields of a stored rule or a draft (drops id, stats, description_text…). */
export function pickRuleSpec(source: RuleSpec): RuleSpec {
  return {
    name: source.name,
    description: source.description,
    enabled: source.enabled,
    subject: source.subject,
    metric: source.metric,
    operator: source.operator,
    threshold: source.threshold,
    duration_seconds: source.duration_seconds,
    grace_seconds: source.grace_seconds,
    cooldown_seconds: source.cooldown_seconds,
    schedule: source.schedule,
    scope: source.scope,
    severity: source.severity,
    actions: source.actions,
    template: source.template,
  };
}

/** The body sent to the API: normalized like the backend, windows only for custom schedules. */
export function prepareSpecForSave(spec: RuleSpec, metric: MetricSpecDict | undefined): RuleSpec {
  const clean = normalizeRuleSpec(pickRuleSpec(spec), metric);
  if (clean.schedule.mode === 'custom' || clean.schedule.windows.length === 0) return clean;
  return { ...clean, schedule: { mode: clean.schedule.mode, windows: [] } };
}

/** Stable fingerprint for the unsaved-changes check. */
export function specFingerprint(spec: RuleSpec, metric: MetricSpecDict | undefined, scopeKind: ScopeKind): string {
  return JSON.stringify([scopeKind, prepareSpecForSave(spec, metric)]);
}

const BOOL_METRIC: Pick<MetricSpecDict, 'value_type' | 'min_value' | 'max_value' | 'enum_values'> = {
  value_type: 'bool',
  min_value: null,
  max_value: null,
  enum_values: [],
};

/** For true/false metrics: does the rule fire when the condition is detected (vs. not detected)? */
export function isPositiveBool(spec: Pick<RuleSpec, 'operator' | 'threshold'>): boolean {
  const r = coerceThreshold(BOOL_METRIC, '==', spec.threshold);
  const value = r.ok ? r.value === true : true;
  return (spec.operator === '==') === value;
}

// --------------------------------------------------------------------------------------------
// Scope per subject (mirrors the edge scope semantics, see RuleScope)
// --------------------------------------------------------------------------------------------

export interface ScopeDimensions {
  cameras: boolean;
  zones: boolean;
  zoneTypes: boolean;
  roles: boolean;
}

/**
 * Which scope filters mean something for a subject: people use cameras, zones and (employees)
 * roles; zones also filter by staff role; store rules only by store; camera rules by camera.
 */
export function scopeDimensions(subject: RuleSubject): ScopeDimensions {
  switch (subject) {
    case 'store':
      return { cameras: false, zones: false, zoneTypes: false, roles: false };
    case 'camera':
      return { cameras: true, zones: false, zoneTypes: false, roles: false };
    case 'customer':
      return { cameras: true, zones: true, zoneTypes: true, roles: false };
    default:
      return { cameras: true, zones: true, zoneTypes: true, roles: true };
  }
}

/** Clears scope filters that the subject ignores so the saved rule matches what the form shows. */
export function pruneScopeForSubject(scope: RuleScope, subject: RuleSubject): RuleScope {
  const d = scopeDimensions(subject);
  return {
    store_ids: scope.store_ids,
    camera_ids: d.cameras ? scope.camera_ids : [],
    zone_ids: d.zones ? scope.zone_ids : [],
    zone_types: d.zoneTypes ? scope.zone_types : [],
    roles: d.roles ? scope.roles : [],
  };
}

/** Zone types offered in the scope: zone metrics such as queue length only work for some types. */
export function allowedZoneTypes(all: readonly ZoneType[], subject: RuleSubject, metric: MetricSpecDict | undefined): ZoneType[] {
  if (subject === 'zone' && metric && metric.zone_types.length > 0) {
    return all.filter((z) => metric.zone_types.includes(z));
  }
  return [...all];
}

function restrictZoneTypes(spec: RuleSpec, metric: MetricSpecDict | undefined): RuleSpec {
  if (spec.subject !== 'zone' || !metric || metric.zone_types.length === 0) return spec;
  const kept = spec.scope.zone_types.filter((z) => metric.zone_types.includes(z));
  if (kept.length === spec.scope.zone_types.length) return spec;
  return { ...spec, scope: { ...spec.scope, zone_types: kept } };
}

/** Store-specific references (cameras, zones) that become invalid when the target store changes. */
export function clearStoreReferences(scope: RuleScope): RuleScope {
  return { ...scope, camera_ids: [], zone_ids: [] };
}

// --------------------------------------------------------------------------------------------
// Schedule windows and actions
// --------------------------------------------------------------------------------------------

export function defaultWindow(): TimeWindow {
  return { days: [0, 1, 2, 3, 4, 5, 6], start: '08:00', end: '17:00' };
}

export type WindowKind = 'same_day' | 'overnight' | 'all_day' | 'invalid';

/** `start == end` covers the whole day; `end < start` runs past midnight (schedule contract). */
export function windowKind(window: Pick<TimeWindow, 'start' | 'end'>): WindowKind {
  const s = localTimeToMinutes(window.start);
  const e = localTimeToMinutes(window.end);
  if (Number.isNaN(s) || Number.isNaN(e)) return 'invalid';
  if (s === e) return 'all_day';
  return e < s ? 'overnight' : 'same_day';
}

/** The channel for a newly added action: the first one not used yet (e.g. Telegram after in-app). */
export function nextActionChannel(actions: readonly RuleAction[], channels: readonly AlertChannel[]): AlertChannel {
  const used = new Set(actions.map((a) => a.channel));
  return channels.find((c) => !used.has(c)) ?? channels.find((c) => c !== 'in_app') ?? channels[0] ?? 'in_app';
}

// --------------------------------------------------------------------------------------------
// Reducer
// --------------------------------------------------------------------------------------------

export function specReducer(spec: RuleSpec, action: BuilderAction): RuleSpec {
  switch (action.type) {
    case 'replace':
      return action.spec;
    case 'patch':
      return { ...spec, ...action.patch };
    case 'subject': {
      if (action.subject === spec.subject) return spec;
      const next = withSubject(spec, action.subject, action.catalog.metrics, action.catalog.flags);
      const pruned = { ...next, scope: pruneScopeForSubject(next.scope, next.subject) };
      return restrictZoneTypes(pruned, findMetric(action.catalog.metrics, pruned.metric));
    }
    case 'metric': {
      const metric = findMetric(action.catalog.metrics, action.metric);
      if (!metric || metric.key === spec.metric) return spec;
      return restrictZoneTypes(withMetric(spec, metric, findMetric(action.catalog.metrics, spec.metric)), metric);
    }
    case 'operator':
      return withOperator(spec, action.operator, action.metric);
    case 'threshold':
      return { ...spec, threshold: action.threshold };
    case 'boolChoice':
      return { ...spec, operator: '==', threshold: action.positive };
    case 'scheduleMode': {
      const windows = action.mode === 'custom' && spec.schedule.windows.length === 0 ? [defaultWindow()] : spec.schedule.windows;
      return { ...spec, schedule: { mode: action.mode, windows } };
    }
    case 'addWindow':
      if (spec.schedule.windows.length >= RULE_LIMITS.windowsMax) return spec;
      return { ...spec, schedule: { ...spec.schedule, windows: [...spec.schedule.windows, defaultWindow()] } };
    case 'updateWindow':
      return {
        ...spec,
        schedule: {
          ...spec.schedule,
          windows: spec.schedule.windows.map((w, i) => (i === action.index ? { ...w, ...action.patch } : w)),
        },
      };
    case 'toggleWindowDay':
      return {
        ...spec,
        schedule: {
          ...spec.schedule,
          windows: spec.schedule.windows.map((w, i) => {
            if (i !== action.index) return w;
            const days = w.days.includes(action.day) ? w.days.filter((d) => d !== action.day) : [...w.days, action.day];
            return { ...w, days: days.sort((a, b) => a - b) };
          }),
        },
      };
    case 'removeWindow':
      return { ...spec, schedule: { ...spec.schedule, windows: spec.schedule.windows.filter((_, i) => i !== action.index) } };
    case 'scope':
      return { ...spec, scope: { ...spec.scope, ...action.patch } };
    case 'scopeKind':
      // Handled by `editorReducer` (it is not part of the spec).
      return spec;
    case 'addAction': {
      if (spec.actions.length >= RULE_LIMITS.actionsMax) return spec;
      const channel = nextActionChannel(spec.actions, action.channels);
      return { ...spec, actions: [...spec.actions, { channel, target: null, notify_on_resolve: false }] };
    }
    case 'updateAction':
      return {
        ...spec,
        actions: spec.actions.map((a, i) => {
          if (i !== action.index) return a;
          const next: RuleAction = { ...a, ...action.patch };
          // A target valid for one channel is meaningless for another; in-app has no target.
          if (action.patch.channel !== undefined && action.patch.channel !== a.channel) next.target = null;
          if (next.channel === 'in_app') next.target = null;
          return next;
        }),
      };
    case 'removeAction':
      return { ...spec, actions: spec.actions.filter((_, i) => i !== action.index) };
    default:
      return spec;
  }
}

export function editorReducer(state: EditorState, action: BuilderAction): EditorState {
  if (action.type === 'scopeKind') {
    if (action.kind === state.scopeKind) return state;
    // A store rule cannot target other stores, so the store list only exists for org-wide rules.
    const scope = action.kind === 'store' ? { ...state.spec.scope, store_ids: [] } : state.spec.scope;
    return { scopeKind: action.kind, spec: { ...state.spec, scope } };
  }
  const spec = specReducer(state.spec, action);
  return spec === state.spec ? state : { ...state, spec };
}

// --------------------------------------------------------------------------------------------
// Sections and issues
// --------------------------------------------------------------------------------------------

export type SectionId = 'basics' | 'condition' | 'timing' | 'schedule' | 'scope' | 'severity' | 'actions';

export const FIELD_SECTION: Record<RuleField, SectionId> = {
  name: 'basics',
  description: 'basics',
  subject: 'condition',
  metric: 'condition',
  operator: 'condition',
  threshold: 'condition',
  duration_seconds: 'timing',
  grace_seconds: 'timing',
  cooldown_seconds: 'timing',
  schedule: 'schedule',
  scope: 'scope',
  actions: 'actions',
};

export function sectionDomId(section: SectionId): string {
  return `rule-section-${section}`;
}

export function issuesFor(issues: readonly RuleIssue[], ...fields: RuleField[]): RuleIssue[] {
  return issues.filter((i) => fields.includes(i.field));
}

/** Issues reported for one schedule window or action (validation params use 1-based indexes). */
export function indexedIssues(issues: readonly RuleIssue[], field: 'schedule' | 'actions', index: number): RuleIssue[] {
  return issues.filter((i) => i.field === field && i.params?.index === index + 1);
}

/** The required-name error only shows once the user has left the field or tried to save. */
export function visibleIssues(issues: readonly RuleIssue[], showPristine: boolean): RuleIssue[] {
  return showPristine ? [...issues] : issues.filter((i) => !(i.field === 'name' && i.code === 'required'));
}

// --------------------------------------------------------------------------------------------
// Natural-language draft passed from the rules list to the editor (router state)
// --------------------------------------------------------------------------------------------

export interface NlDraft {
  id: string;
  text: string;
  storeId: UUID;
  response: RuleFromTextResponse & { rule: RuleSpec };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

/** Reads `{ nlDraft }` from `location.state`, validating its shape (history state is untyped). */
export function readNlDraft(state: unknown): NlDraft | null {
  if (!isObject(state) || !isObject(state.nlDraft)) return null;
  const { id, text, storeId, response } = state.nlDraft;
  if (typeof id !== 'string' || typeof text !== 'string' || typeof storeId !== 'string' || !isObject(response)) return null;
  const { rule, description, source, warnings } = response;
  if (!isObject(rule) || (source !== 'gemini' && source !== 'fallback')) return null;
  return {
    id,
    text,
    storeId,
    response: {
      rule: rule as unknown as RuleSpec,
      description: typeof description === 'string' ? description : null,
      source,
      warnings: Array.isArray(warnings) ? warnings.filter((w): w is string => typeof w === 'string') : [],
    },
  };
}
