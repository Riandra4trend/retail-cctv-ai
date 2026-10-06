/** Audit log filters (CV-FR-101, docs/api.md §11 `GET /audit-logs`). */
import type { AuditLogFilters } from '@/api/types';

/** The actions the UI filters on; free-form actions can be typed in "Other actions". */
export const AUDIT_ACTIONS = [
  'clip.view',
  'snapshot.view',
  'snapshot.live',
  'clip.export',
  'live.view',
  'rule.create',
  'rule.update',
  'rule.delete',
  'dataset.export',
  'user.create',
  'user.update',
  'assignments.update',
  'retention.update',
  'org.update',
  'store.create',
  'store.update',
  'store.delete',
  'edge_device.create',
  'edge_device.rotate_token',
  'edge_device.delete',
  'channel.create',
  'channel.update',
  'channel.delete',
  'camera.create',
  'camera.update',
  'camera.delete',
  'privacy_masks.update',
  'calibration.update',
  'zone.create',
  'zone.update',
  'zone.delete',
  'shift.create',
  'shift.update',
  'shift.delete',
  'event.transition',
  'track.label',
] as const;
export type AuditAction = (typeof AUDIT_ACTIONS)[number];

/** Resource types written by the backend (suggestions for the free-text filter). */
export const AUDIT_RESOURCE_TYPES = [
  'event',
  'camera',
  'rule',
  'zone',
  'zone_template',
  'shift',
  'store',
  'edge_device',
  'notification_channel',
  'user',
  'organization',
  'retention',
  'dataset',
  'track',
] as const;

export function isKnownAuditAction(action: string): action is AuditAction {
  return (AUDIT_ACTIONS as readonly string[]).includes(action);
}

/** Translation key segment for an action (`edge_device.rotate_token` -> `edge_device_rotate_token`). */
export function auditActionKey(action: string): string {
  return action.replace(/[^A-Za-z0-9_]+/g, '_');
}

/** Splits free text on commas, semicolons and whitespace; unique, in order. */
export function parseActionList(text: string): string[] {
  return Array.from(
    new Set(
      text
        .split(/[\s,;]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  );
}

export function mergeActions(selected: readonly string[], other: string): string[] {
  return Array.from(new Set([...selected, ...parseActionList(other)]));
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_RE.test(value.trim());
}

export interface AuditFilterForm {
  userId: string;
  actions: readonly string[];
  otherActions: string;
  resourceType: string;
  storeId: string;
  from: string;
  to: string;
}

/** Filters for `useAuditLogs`; an incomplete user id is ignored (the field shows the error). */
export function buildAuditFilters(form: AuditFilterForm): AuditLogFilters {
  const filters: AuditLogFilters = { from: form.from, to: form.to };
  const userId = form.userId.trim();
  if (userId && isUuid(userId)) filters.user_id = userId;
  const actions = mergeActions(form.actions, form.otherActions);
  if (actions.length > 0) filters.action = actions;
  const resourceType = form.resourceType.trim();
  if (resourceType) filters.resource_type = resourceType;
  if (form.storeId) filters.store_id = form.storeId;
  return filters;
}

/** Pretty-printed JSON for the details viewer. */
export function prettyJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2) ?? '{}';
  } catch {
    return String(value);
  }
}

/** In-app page of an audited resource, when there is one. */
export function auditResourcePath(resourceType: string, resourceId: string | null): string | null {
  if (!resourceId) return null;
  const id = encodeURIComponent(resourceId);
  switch (resourceType) {
    case 'event':
      return `/events/${id}`;
    case 'rule':
      return `/rules/${id}`;
    case 'camera':
      return `/cameras/${id}`;
    default:
      return null;
  }
}
