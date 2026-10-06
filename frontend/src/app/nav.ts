/**
 * Navigation entries with their permission rules (docs/api.md §1). The same predicates guard
 * the routes, so a hidden menu item is also an inaccessible page.
 */
import type { UUID } from '@/api/types';
import type { CanFn } from '@/auth/permissions';

export interface AccessContext {
  can: CanFn;
  storeId: UUID | null;
}

export type AccessRule = (ctx: AccessContext) => boolean;

export const access = {
  dashboard: ({ can, storeId }) => can('events.view', storeId) || can('reports.customer', storeId),
  live: ({ can, storeId }) => can('live.view', storeId),
  events: ({ can }) => can('events.view'),
  cameras: ({ can, storeId }) => can('cameras.manage', storeId),
  zones: ({ can, storeId }) => can('zones.manage', storeId),
  shifts: ({ can, storeId }) => can('shifts.manage', storeId) || can('zones.manage', storeId),
  rules: ({ can, storeId }) => can('rules.manage', storeId) || can('events.view', storeId),
  workforce: ({ can, storeId }) => can('reports.workforce', storeId),
  customer: ({ can, storeId }) => can('reports.customer', storeId),
  comparison: ({ can }) => can('reports.comparison'),
  summaries: ({ can, storeId }) => can('reports.customer', storeId) || can('reports.workforce', storeId),
  kpis: ({ can, storeId }) => can('reports.customer', storeId) || can('health.view', storeId),
  ask: ({ can, storeId }) => can('ai.chat', storeId),
  users: ({ can }) => can('users.manage'),
  audit: ({ can }) => can('audit.view'),
  retention: ({ can }) => can('retention.manage') || can('audit.view'),
  organization: ({ can }) => can('org.manage'),
  channels: ({ can }) => can('notifications.manage'),
  stores: ({ can }) => can('stores.manage'),
  health: ({ can }) => can('health.view'),
  dataset: ({ can }) => can('dataset.manage'),
} satisfies Record<string, AccessRule>;

export type AccessKey = keyof typeof access;

export interface NavItem {
  key: AccessKey;
  to: string;
  labelKey: string;
  icon: string;
}

export interface NavSection {
  titleKey: string;
  items: NavItem[];
}

export const NAV_SECTIONS: NavSection[] = [
  {
    titleKey: 'nav.sections.monitor',
    items: [
      { key: 'dashboard', to: '/dashboard', labelKey: 'nav.dashboard', icon: 'dashboard' },
      { key: 'live', to: '/live', labelKey: 'nav.live', icon: 'live' },
      { key: 'events', to: '/events', labelKey: 'nav.events', icon: 'events' },
    ],
  },
  {
    titleKey: 'nav.sections.configure',
    items: [
      { key: 'cameras', to: '/cameras', labelKey: 'nav.cameras', icon: 'camera' },
      { key: 'zones', to: '/zones', labelKey: 'nav.zones', icon: 'zones' },
      { key: 'shifts', to: '/shifts', labelKey: 'nav.shifts', icon: 'shifts' },
      { key: 'rules', to: '/rules', labelKey: 'nav.rules', icon: 'rules' },
    ],
  },
  {
    titleKey: 'nav.sections.insights',
    items: [
      { key: 'workforce', to: '/reports/workforce', labelKey: 'nav.workforce', icon: 'workforce' },
      { key: 'customer', to: '/reports/customer', labelKey: 'nav.customer', icon: 'customer' },
      { key: 'comparison', to: '/reports/comparison', labelKey: 'nav.comparison', icon: 'compare' },
      { key: 'summaries', to: '/reports/summaries', labelKey: 'nav.summaries', icon: 'summary' },
      { key: 'kpis', to: '/reports/kpis', labelKey: 'nav.kpis', icon: 'target' },
      { key: 'ask', to: '/ask', labelKey: 'nav.ask', icon: 'chat' },
    ],
  },
  {
    titleKey: 'nav.sections.admin',
    items: [
      { key: 'users', to: '/admin/users', labelKey: 'nav.users', icon: 'userCog' },
      { key: 'stores', to: '/admin/stores', labelKey: 'nav.storesFloors', icon: 'store' },
      { key: 'channels', to: '/admin/channels', labelKey: 'nav.channels', icon: 'send' },
      { key: 'health', to: '/admin/health', labelKey: 'nav.health', icon: 'activity' },
      { key: 'dataset', to: '/admin/dataset', labelKey: 'nav.dataset', icon: 'database' },
      { key: 'audit', to: '/admin/audit', labelKey: 'nav.audit', icon: 'audit' },
      { key: 'retention', to: '/admin/retention', labelKey: 'nav.retention', icon: 'archive' },
      { key: 'organization', to: '/admin/organization', labelKey: 'nav.organization', icon: 'building' },
    ],
  },
];

/** First page the user can open (used for `/` and after login). */
export function firstAccessiblePath(ctx: AccessContext): string | null {
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) if (access[item.key](ctx)) return item.to;
  }
  return null;
}
