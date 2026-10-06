/** Loads `/me` and exposes the user, organization, permission helpers and accessible stores. */
import { useQuery } from '@tanstack/react-query';
import { createContext, useContext, useEffect, useMemo, type ReactNode } from 'react';
import { getMe } from '@/api/auth';
import { qk } from '@/api/queryKeys';
import type { Me, Permission, UUID } from '@/api/types';
import { useLanguage } from '@/app/language';
import { storedLanguage } from '@/i18n';
import { createCan, hasAnyPermission, storesWith, type CanFn } from './permissions';

interface MeContextValue {
  me: Me;
  can: CanFn;
  canAny: (permissions: Permission[], storeId?: UUID | null) => boolean;
  storesWith: (permission: Permission) => UUID[];
  hasAccess: boolean;
}

const MeContext = createContext<MeContextValue | null>(null);

export function useMeQuery(enabled: boolean) {
  return useQuery({
    queryKey: qk.me,
    queryFn: ({ signal }) => getMe(signal),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function MeProvider({ me, children }: { me: Me; children: ReactNode }) {
  const { setLang } = useLanguage();

  // Without an explicit choice on this device, follow the profile (then org) language.
  useEffect(() => {
    if (!storedLanguage()) setLang(me.user.locale ?? me.org.default_locale ?? 'id', { persist: false });
  }, [me.user.locale, me.org.default_locale, setLang]);

  const value = useMemo<MeContextValue>(() => {
    const can = createCan(me);
    return {
      me,
      can,
      canAny: (permissions, storeId) => permissions.some((p) => can(p, storeId)),
      storesWith: (permission) => storesWith(me, permission),
      hasAccess: hasAnyPermission(me),
    };
  }, [me]);

  return <MeContext.Provider value={value}>{children}</MeContext.Provider>;
}

export function useMe(): MeContextValue {
  const ctx = useContext(MeContext);
  if (!ctx) throw new Error('useMe must be used inside <MeProvider>');
  return ctx;
}

/** Shortcut: `const can = useCan(); can('live.view', storeId)`. */
export function useCan(): CanFn {
  return useMe().can;
}
