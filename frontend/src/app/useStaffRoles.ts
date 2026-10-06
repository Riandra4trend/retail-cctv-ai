import { useStoreDetail } from '@/api/org';
import type { UUID } from '@/api/types';
import { useMe } from '@/auth/MeProvider';

/**
 * Staff roles available in a store: the store's own list, or the organization's roles when the
 * store's list is empty (docs/api.md §3 `Store.staff_roles`).
 */
export function useStaffRoles(storeId: UUID | null | undefined): { roles: string[]; isLoading: boolean } {
  const { me } = useMe();
  const store = useStoreDetail(storeId);
  const orgRoles = me.org.settings?.staff_roles ?? [];
  const storeRoles = store.data?.staff_roles ?? [];
  return { roles: storeRoles.length > 0 ? storeRoles : orgRoles, isLoading: store.isLoading };
}
