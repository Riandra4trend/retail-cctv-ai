/** Notification channel form (docs/api.md §11): validation mirrors `RuleAction._check_target`. */
import type { ChannelKind, NotificationChannel, NotificationChannelCreate, NotificationChannelUpdate, UUID } from '@/api/types';
import { RULE_LIMITS } from '@/contracts';
import { actionTargetError, type TargetError } from '@/lib/ruleBuilder';

export const CHANNEL_KINDS: readonly ChannelKind[] = ['telegram', 'whatsapp', 'email', 'webhook'];

export const CHANNEL_ICON: Record<ChannelKind, string> = {
  telegram: 'send',
  whatsapp: 'phone',
  email: 'chat',
  webhook: 'link',
};

export const CHANNEL_NAME_MAX = 200;

export interface ChannelDraft {
  /** `null` = organization-wide */
  storeId: UUID | null;
  channel: ChannelKind;
  name: string;
  /** Required on create; on edit an empty value keeps the current target. */
  target: string;
  enabled: boolean;
}

export type ChannelTargetIssue = 'required' | 'too_long' | TargetError;

export interface ChannelIssues {
  name?: 'required' | 'too_long';
  target?: ChannelTargetIssue;
}

/** Trims the target; WhatsApp numbers also lose spaces, dashes, dots and brackets (`+62 812-3456` -> `+628123456`). */
export function normalizeChannelTarget(channel: ChannelKind, raw: string): string {
  const value = raw.trim();
  return channel === 'whatsapp' ? value.replace(/[\s().-]/g, '') : value;
}

export function validateChannelDraft(d: ChannelDraft, mode: 'create' | 'edit'): ChannelIssues {
  const issues: ChannelIssues = {};
  const name = d.name.trim();
  if (!name) issues.name = 'required';
  else if (name.length > CHANNEL_NAME_MAX) issues.name = 'too_long';

  const target = normalizeChannelTarget(d.channel, d.target);
  if (!target) {
    if (mode === 'create') issues.target = 'required';
  } else if (target.length > RULE_LIMITS.targetMax) {
    issues.target = 'too_long';
  } else {
    const err = actionTargetError(d.channel, target);
    if (err) issues.target = err;
  }
  return issues;
}

export function buildChannelCreate(d: ChannelDraft): NotificationChannelCreate {
  return {
    store_id: d.storeId,
    channel: d.channel,
    name: d.name.trim(),
    target: normalizeChannelTarget(d.channel, d.target),
    enabled: d.enabled,
  };
}

/** Changed fields only (channel type and scope cannot be changed after creation). */
export function buildChannelUpdate(original: NotificationChannel, d: ChannelDraft): NotificationChannelUpdate | null {
  const body: NotificationChannelUpdate = {};
  const name = d.name.trim();
  if (name !== original.name) body.name = name;
  const target = normalizeChannelTarget(original.channel, d.target);
  if (target) body.target = target;
  if (d.enabled !== original.enabled) body.enabled = d.enabled;
  return Object.keys(body).length > 0 ? body : null;
}

/** `all` = every channel the user manages, `org` = organization-wide only, otherwise a store id. */
export type ChannelFilter = 'all' | 'org' | UUID;

/** Store id for `GET /notification-channels?store_id=` (the server adds org-wide channels for a store). */
export function channelQueryStore(filter: ChannelFilter): UUID | null {
  return filter === 'all' || filter === 'org' ? null : filter;
}

export function filterChannels(list: readonly NotificationChannel[], filter: ChannelFilter): NotificationChannel[] {
  return filter === 'org' ? list.filter((c) => c.store_id === null) : [...list];
}
