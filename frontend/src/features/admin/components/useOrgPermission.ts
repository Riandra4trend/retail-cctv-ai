import { useCallback } from 'react';
import type { Permission } from '@/api/types';
import { useMe } from '@/auth/MeProvider';

/**
 * Permission granted at organization scope. Organization-level endpoints (org settings, users,
 * retention, regions, org-wide channels) require an org-scoped grant, so `can(perm)` — which
 * also accepts a single store — is not precise enough for them.
 */
export function useOrgPermission(): (permission: Permission) => boolean {
  const { me } = useMe();
  return useCallback((permission: Permission) => me.org_permissions.includes(permission), [me.org_permissions]);
}
