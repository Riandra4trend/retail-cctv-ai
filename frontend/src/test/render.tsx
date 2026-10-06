/**
 * Test helpers: render a component inside the app providers with a fake `/me`
 * (no network, realtime disabled).
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, type RenderResult } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import '@/i18n';
import type { Me, Permission } from '@/api/types';
import { StoreProvider } from '@/app/StoreProvider';
import { MeProvider } from '@/auth/MeProvider';
import { ToastProvider } from '@/components/ui/Toast';
import { RealtimeProvider } from '@/realtime/RealtimeProvider';

export const STORE_KEMANG = { id: 'store-kemang', name: 'Kopi Senja - Kemang', code: 'JKT-KMG', region_id: 'region-jkt', timezone: 'Asia/Jakarta' };
export const STORE_SENOPATI = { id: 'store-senopati', name: 'Kopi Senja - Senopati', code: 'JKT-SNP', region_id: 'region-jkt', timezone: 'Asia/Jakarta' };

export function makeMe(options: { orgPermissions?: Permission[]; storePermissions?: Record<string, Permission[]>; locale?: 'id' | 'en' } = {}): Me {
  return {
    user: {
      id: 'user-1',
      email: 'manager.kemang@demo.local',
      name: 'Manager Kemang',
      locale: options.locale ?? 'en',
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
      last_login_at: null,
    },
    org: {
      id: 'org-1',
      name: 'Kopi Senja',
      default_locale: 'id',
      settings: {
        hr_individual_reports: false,
        default_timezone: 'Asia/Jakarta',
        staff_roles: ['barista', 'cashier'],
        gemini_enabled: true,
        gemini_paid_tier: false,
        summary_local_time: '22:30',
        weekly_summary_day: 0,
      },
    },
    assignments: [],
    org_permissions: options.orgPermissions ?? [],
    store_permissions: options.storePermissions ?? {},
    stores: [STORE_KEMANG, STORE_SENOPATI],
  };
}

export function createTestQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } });
}

export function renderWithProviders(
  ui: ReactElement,
  options: { me?: Me; route?: string; queryClient?: QueryClient } = {},
): RenderResult & { queryClient: QueryClient } {
  const queryClient = options.queryClient ?? createTestQueryClient();
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[options.route ?? '/']}>
        <ToastProvider>
          <MeProvider me={options.me ?? makeMe()}>
            <StoreProvider>
              <RealtimeProvider enabled={false}>{ui}</RealtimeProvider>
            </StoreProvider>
          </MeProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

/** A `fetch` mock that answers JSON per path (suffix match on the URL path). */
export function mockFetch(routes: Record<string, unknown | ((init: RequestInit | undefined) => Response)>): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const path = url.split('?')[0] ?? url;
    const key = Object.keys(routes).find((k) => path.endsWith(k));
    if (!key) return new Response(JSON.stringify({ error: { code: 'not_found', message: 'not found', details: null } }), { status: 404 });
    const handler = routes[key];
    if (typeof handler === 'function') return (handler as (i: RequestInit | undefined) => Response)(init);
    return new Response(JSON.stringify(handler), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;
}
