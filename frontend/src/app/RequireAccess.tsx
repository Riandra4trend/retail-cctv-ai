import type { ReactNode } from 'react';
import { useMe } from '@/auth/MeProvider';
import { access, type AccessKey } from './nav';
import { ForbiddenPage } from './pages/SystemPages';
import { useStoreContext } from './StoreProvider';

/** Renders children only when the user may open the page; otherwise a friendly 403. */
export function RequireAccess({ rule, children }: { rule: AccessKey; children: ReactNode }) {
  const { can } = useMe();
  const { storeId } = useStoreContext();
  return access[rule]({ can, storeId }) ? <>{children}</> : <ForbiddenPage />;
}
