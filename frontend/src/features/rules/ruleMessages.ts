/**
 * Translated text for the rule builder: validation issues, units, notification targets, metric
 * explanations, operator labels and compact weekday lists.
 */
import type { TFunction } from 'i18next';
import type { Locale, RuleCatalog } from '@/api/types';
import { normalizeLocalTime, type AlertChannel, type MetricSpecDict, type Operator, type TimeWindow } from '@/contracts';
import { formatDuration, formatNumber, weekdayName } from '@/lib/format';
import type { RuleIssue, TargetError } from '@/lib/ruleBuilder';

const DURATION_FIELDS = new Set<RuleIssue['field']>(['duration_seconds', 'grace_seconds', 'cooldown_seconds']);

function listOf(value: unknown, label: (v: string) => string): string {
  return String(value ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .map(label)
    .join(', ');
}

/** Human message for a `RuleIssue` from `validateRuleSpec`. */
export function issueMessage(issue: RuleIssue, t: TFunction, lang: Locale): string {
  const p = issue.params ?? {};
  const num = (v: unknown) => (typeof v === 'number' ? formatNumber(v, lang, { maximumFractionDigits: 2 }) : String(v ?? ''));
  const index = num(p.index);
  switch (issue.code) {
    case 'required':
      if (issue.field === 'name') return t('rules.issues.nameRequired');
      if (issue.field === 'metric') return t('rules.issues.metricRequired');
      return t('rules.issues.required');
    case 'too_long':
      return t('rules.issues.tooLong', { max: num(p.max) });
    case 'out_of_range':
      if (DURATION_FIELDS.has(issue.field)) {
        return t('rules.issues.outOfRange', { min: formatDuration(Number(p.min ?? 0), lang), max: formatDuration(Number(p.max ?? 0), lang) });
      }
      return t('rules.issues.outOfRange', { min: num(p.min), max: num(p.max) });
    case 'subject_not_allowed':
      return t('rules.issues.subjectNotAllowed', { allowed: listOf(p.allowed, (s) => t(`enums.subject.${s}`, { defaultValue: s })) });
    case 'operator_not_allowed':
      return t('rules.issues.operatorNotAllowed', { allowed: String(p.allowed ?? '') });
    case 'bool_required':
      return t('rules.issues.boolRequired');
    case 'number_required':
      return t('rules.issues.numberRequired');
    case 'not_finite':
      return t('rules.issues.notFinite');
    case 'below_min':
      return t('rules.issues.belowMin', { min: num(p.min) });
    case 'above_max':
      return t('rules.issues.aboveMax', { max: num(p.max) });
    case 'list_required':
      return t('rules.issues.listRequired');
    case 'invalid_value':
      return t('rules.issues.invalidValue', { value: String(p.value ?? '') });
    case 'use_in_operator':
      return t('rules.issues.useInOperator');
    case 'zone_scope_required':
      return t('rules.issues.zoneScopeRequired');
    case 'zone_types_not_allowed':
      return t('rules.issues.zoneTypesNotAllowed', { types: listOf(p.types, (z) => t(`enums.zoneType.${z}`, { defaultValue: z })) });
    case 'invalid_role':
      return t('rules.issues.invalidRole', { role: String(p.role ?? '') });
    case 'windows_required':
      return t('rules.issues.windowsRequired');
    case 'too_many_windows':
      return t('rules.issues.tooManyWindows', { max: num(p.max) });
    case 'window_days_required':
      return t('rules.issues.windowDaysRequired', { index });
    case 'window_time_invalid':
      return t('rules.issues.windowTimeInvalid', { index });
    case 'too_many_actions':
      return t('rules.issues.tooManyActions', { max: num(p.max) });
    case 'target_webhook':
      return t('rules.issues.targetWebhook', { index });
    case 'target_email':
      return t('rules.issues.targetEmail', { index });
    case 'target_telegram':
      return t('rules.issues.targetTelegram', { index });
    case 'target_whatsapp':
      return t('rules.issues.targetWhatsapp', { index });
    case 'target_too_long':
      return t('rules.issues.targetTooLong', { index, max: num(p.max) });
    default:
      return t('rules.issues.unknown', { code: issue.code });
  }
}

/** Unit suffix for numeric thresholds (`people` → "orang", `s` → "detik", `people/m2` → "orang/m²"). */
export function unitLabel(unit: string | null | undefined, t: TFunction): string {
  switch (unit) {
    case null:
    case undefined:
    case '':
      return '';
    case 'people':
      return t('rules.units.people');
    case 's':
      return t('rules.units.seconds');
    case 'people/m2':
      return t('rules.units.peoplePerM2');
    default:
      return unit;
  }
}

export function targetPlaceholder(channel: AlertChannel, t: TFunction): string {
  switch (channel) {
    case 'telegram':
      return t('rules.actions.placeholder.telegram');
    case 'whatsapp':
      return t('rules.actions.placeholder.whatsapp');
    case 'email':
      return t('rules.actions.placeholder.email');
    case 'webhook':
      return t('rules.actions.placeholder.webhook');
    default:
      return '';
  }
}

export function targetHelp(channel: AlertChannel, t: TFunction): string {
  switch (channel) {
    case 'telegram':
      return t('rules.actions.help.telegram');
    case 'whatsapp':
      return t('rules.actions.help.whatsapp');
    case 'email':
      return t('rules.actions.help.email');
    case 'webhook':
      return t('rules.actions.help.webhook');
    default:
      return t('rules.actions.inAppNote');
  }
}

export function targetErrorMessage(error: TargetError, t: TFunction): string {
  switch (error) {
    case 'telegram':
      return t('rules.actions.error.telegram');
    case 'whatsapp':
      return t('rules.actions.error.whatsapp');
    case 'email':
      return t('rules.actions.error.email');
    default:
      return t('rules.actions.error.webhook');
  }
}

/** Translated explanation of a metric (the catalog's English description as fallback). */
export function metricHelp(metric: Pick<MetricSpecDict, 'key' | 'description'>, t: TFunction): string {
  return t(`rules.metricHelp.${metric.key}`, { defaultValue: metric.description });
}

/** Operator label from the catalog in the UI language, falling back to the base enum labels. */
export function operatorLabel(op: Operator, catalog: Pick<RuleCatalog, 'operators'>, lang: Locale, t: TFunction): string {
  const entry = catalog.operators.find((o) => o.value === op);
  if (entry) return lang === 'id' ? entry.label_id : entry.label_en;
  return t(`enums.operator.${op}`, { defaultValue: op });
}

/**
 * Compact weekday list: runs of three or more consecutive days collapse to a range
 * (`Mon–Fri, Sun`); every day is `Every day`.
 */
export function formatDays(days: readonly number[], lang: Locale, t: TFunction): string {
  const sorted = Array.from(new Set(days.filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))).sort((a, b) => a - b);
  if (sorted.length === 7) return t('rules.schedule.everyDay');
  const parts: string[] = [];
  let i = 0;
  while (i < sorted.length) {
    let j = i;
    while (j + 1 < sorted.length && sorted[j + 1] === (sorted[j] ?? 0) + 1) j += 1;
    const start = sorted[i] ?? 0;
    const end = sorted[j] ?? 0;
    if (j - i >= 2) parts.push(`${weekdayName(start, lang)}–${weekdayName(end, lang)}`);
    else for (let k = i; k <= j; k += 1) parts.push(weekdayName(sorted[k] ?? 0, lang));
    i = j + 1;
  }
  return parts.join(', ');
}

/** `Mon–Fri 07:00–22:00; Sat, Sun 08:00–23:00` for store opening hours or custom windows. */
export function formatWindows(windows: readonly TimeWindow[], lang: Locale, t: TFunction): string {
  return windows
    .map((w) => `${formatDays(w.days, lang, t)} ${normalizeLocalTime(w.start)}–${normalizeLocalTime(w.end)}`)
    .join('; ');
}
