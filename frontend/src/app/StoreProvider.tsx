/** Currently selected store (persisted per device; defaults to the first accessible store). */
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import type { StoreSummary, UUID } from '@/api/types';
import { useMe } from '@/auth/MeProvider';
import { readStorage, STORAGE_KEYS, writeStorage } from '@/lib/storage';
import { DEFAULT_TIMEZONE, safeTimeZone } from '@/lib/time';

interface StoreContextValue {
  stores: StoreSummary[];
  store: StoreSummary | null;
  storeId: UUID | null;
  setStoreId: (id: UUID) => void;
  /** Selected store's timezone (org default when no store). */
  timezone: string;
  /** Timezone for any store id (falls back to the org default). */
  timezoneOf: (storeId: UUID | null | undefined) => string;
}

const StoreContext = createContext<StoreContextValue | null>(null);

export function StoreProvider({ children }: { children: ReactNode }) {
  const { me } = useMe();
  const stores = me.stores;
  const [selected, setSelected] = useState<UUID | null>(() => readStorage(STORAGE_KEYS.storeId));

  const store = useMemo(() => stores.find((s) => s.id === selected) ?? stores[0] ?? null, [stores, selected]);
  const orgTz = safeTimeZone(me.org.settings?.default_timezone ?? DEFAULT_TIMEZONE);

  const setStoreId = useCallback((id: UUID) => {
    writeStorage(STORAGE_KEYS.storeId, id);
    setSelected(id);
  }, []);

  const timezoneOf = useCallback(
    (id: UUID | null | undefined) => safeTimeZone(stores.find((s) => s.id === id)?.timezone ?? orgTz),
    [stores, orgTz],
  );

  const value = useMemo<StoreContextValue>(
    () => ({
      stores,
      store,
      storeId: store?.id ?? null,
      setStoreId,
      timezone: store ? safeTimeZone(store.timezone) : orgTz,
      timezoneOf,
    }),
    [stores, store, setStoreId, orgTz, timezoneOf],
  );

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}

export function useStoreContext(): StoreContextValue {
  const ctx = useContext(StoreContext);
  if (!ctx) throw new Error('useStoreContext must be used inside <StoreProvider>');
  return ctx;
}
