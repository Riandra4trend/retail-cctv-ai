/**
 * Pure helpers for event display and the review workflow (CV-FR-83/84/85).
 */
import type { Event, Locale } from '@/api/types';
import { canTransition, EVENT_STATUS_TRANSITIONS, type EventStatus, type MetricSpecDict } from '@/contracts';
import { EMPTY, formatDuration, formatNumber, formatPercent } from '@/lib/format';
import { findMetric, metricLabel } from '@/lib/ruleBuilder';

// ------------------------------------------------------------------------------- workflow
export type WorkflowAction = 'acknowledge' | 'resolve' | 'false_positive' | 'reopen';

export interface WorkflowStep {
  action: WorkflowAction;
  to: EventStatus;
}

function actionFor(from: EventStatus, to: EventStatus): WorkflowAction {
  if (to === 'resolved') return 'resolve';
  if (to === 'false_positive') return 'false_positive';
  return from === 'new' ? 'acknowledge' : 'reopen';
}

/** Buttons offered for an event status, in workflow order (EVENT_STATUS_TRANSITIONS). */
export function workflowSteps(status: EventStatus): WorkflowStep[] {
  return (EVENT_STATUS_TRANSITIONS[status] ?? [])
    .filter((to) => canTransition(status, to))
    .map((to) => ({ to, action: actionFor(status, to) }));
}

/** Stable reason codes sent as `false_positive_reason`. */
export const FALSE_POSITIVE_REASONS = ['wrong_role', 'wrong_activity', 'not_a_person', 'occlusion', 'duplicate', 'other'] as const;
export type FalsePositiveReason = (typeof FALSE_POSITIVE_REASONS)[number];

export function isFalsePositiveReason(value: unknown): value is FalsePositiveReason {
  return typeof value === 'string' && (FALSE_POSITIVE_REASONS as readonly string[]).includes(value);
}

// ------------------------------------------------------------------------------- comments
export const COMMENT_MAX = 2000;
export type CommentError = 'required' | 'tooLong';

/** Comments are 1..2000 characters after trimming (docs/api.md §7). */
export function commentError(body: string, required: boolean): CommentError | null {
  const trimmed = body.trim();
  if (trimmed.length > COMMENT_MAX) return 'tooLong';
  if (required && trimmed.length === 0) return 'required';
  return null;
}

// --------------------------------------------------------------------------- value format
export interface ValueLabels {
  yes: string;
  no: string;
  /** Unit suffix for a metric unit (`people` → "people" / "orang"). */
  unit: (unit: string) => string;
  /** Label for enum values such as activity states. */
  enumValue: (value: string) => string;
}

/** Numbers in a metric's unit: seconds as a duration, `%` (0..100), people, people/m². */
export function formatMetricNumber(value: number | null | undefined, unit: string | null | undefined, lang: Locale, labels: Pick<ValueLabels, 'unit'>): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  if (unit === 's') return formatDuration(value, lang);
  if (unit === '%') return formatPercent(value, lang, 1);
  const n = formatNumber(value, lang, { maximumFractionDigits: 2 });
  return unit ? `${n} ${labels.unit(unit)}` : n;
}

/** Formats an event `value` / `threshold` (boolean, number, enum string or list of enum values). */
export function formatEventValue(value: Event['threshold'] | undefined, unit: string | null | undefined, lang: Locale, labels: ValueLabels): string {
  if (value === null || value === undefined) return EMPTY;
  if (typeof value === 'boolean') return value ? labels.yes : labels.no;
  if (typeof value === 'number') return formatMetricNumber(value, unit, lang, labels);
  if (Array.isArray(value)) {
    const items = value.filter((v) => typeof v === 'string' && v.trim() !== '');
    return items.length ? items.map((v) => labels.enumValue(v)).join(', ') : EMPTY;
  }
  return value.trim() === '' ? EMPTY : labels.enumValue(value);
}

// ------------------------------------------------------------------------------ type label
/** `phone_use` → `Phone use` (fallback for event types missing from the catalog). */
export function humanizeKey(key: string): string {
  const text = key.replace(/[_-]+/g, ' ').trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : key;
}

export function eventTypeLabel(type: string, metrics: readonly MetricSpecDict[] | undefined, lang: Locale): string {
  const label = metricLabel(findMetric(metrics ?? [], type), lang);
  return label || humanizeKey(type);
}

/** Initials for comment avatars (`Rina Wijaya` → `RW`). */
export function initials(name: string | null | undefined): string {
  const parts = (name ?? '').trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  const first = parts[0]!.charAt(0);
  const last = parts.length > 1 ? parts[parts.length - 1]!.charAt(0) : '';
  return `${first}${last}`.toUpperCase();
}
