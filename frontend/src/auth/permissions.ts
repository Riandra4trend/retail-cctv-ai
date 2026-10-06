/** Permission checks from `/me` (docs/api.md §1). */
import type { Me, Permission, UUID } from '@/api/types';

export type CanFn = (permission: Permission, storeId?: UUID | null) => boolean;

/**
 * `can(perm)` — granted at org scope or for at least one accessible store.
 * `can(perm, storeId)` — granted at org scope or for that store.
 */
export function createCan(me: Pick<Me, 'org_permissions' | 'store_permissions'>): CanFn {
  const org = new Set(me.org_permissions);
  const stores = new Map<string, Set<Permission>>(
    Object.entries(me.store_permissions ?? {}).map(([id, perms]) => [id, new Set(perms)]),
  );
  return (permission, storeId) => {
    if (org.has(permission)) return true;
    if (storeId) return stores.get(storeId)?.has(permission) ?? false;
    for (const perms of stores.values()) if (perms.has(permission)) return true;
    return false;
  };
}

export function hasAnyPermission(me: Pick<Me, 'org_permissions' | 'store_permissions'>): boolean {
  if (me.org_permissions.length > 0) return true;
  return Object.values(me.store_permissions ?? {}).some((perms) => perms.length > 0);
}

/** Store ids where the user holds a permission (org-level grants cover every store). */
export function storesWith(me: Pick<Me, 'org_permissions' | 'store_permissions' | 'stores'>, permission: Permission): UUID[] {
  if (me.org_permissions.includes(permission)) return me.stores.map((s) => s.id);
  return me.stores.filter((s) => me.store_permissions[s.id]?.includes(permission)).map((s) => s.id);
}
