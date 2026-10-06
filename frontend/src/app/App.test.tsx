/**
 * App-level smoke test: dev-mode sign-in → /me → permission-aware shell → home redirect.
 * Network and WebSockets are mocked; feature pages may show their own error/empty states.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { createTestQueryClient, makeMe, mockFetch, STORE_KEMANG } from '@/test/render';
import { App } from './App';

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = 0;
  binaryType = 'blob';
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  readonly url: string;
  sent: string[] = [];
  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
}

const OWNER_PERMS = [
  'org.manage',
  'users.manage',
  'stores.manage',
  'cameras.manage',
  'zones.manage',
  'shifts.manage',
  'rules.manage',
  'notifications.manage',
  'live.view',
  'events.view',
  'events.manage',
  'clips.view',
  'clips.export',
  'reports.workforce',
  'reports.workforce_individual',
  'reports.customer',
  'reports.comparison',
  'ai.chat',
  'audit.view',
  'retention.manage',
  'health.view',
  'dataset.manage',
] as const;

describe('App', () => {
  beforeEach(async () => {
    window.sessionStorage.clear();
    window.localStorage.clear();
    window.history.replaceState(null, '', '/');
    FakeWebSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('signs in with a demo user and opens the permission-aware shell', async () => {
    const me = makeMe({ orgPermissions: [...OWNER_PERMS], storePermissions: { [STORE_KEMANG.id]: [...OWNER_PERMS] } });
    vi.stubGlobal(
      'fetch',
      mockFetch({
        '/auth/config': { mode: 'dev', issuer: null, client_id: null, audience: null },
        '/auth/dev-login': { access_token: 'dev-token', token_type: 'bearer', expires_in: 3600 },
        '/me': me,
        '/notifications/unread-count': { count: 2 },
        '/notifications': { items: [], next_cursor: null },
      }),
    );

    render(<App queryClient={createTestQueryClient()} />);

    expect(await screen.findByRole('heading', { name: 'Development sign-in' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /owner@demo\.local/ }));

    const nav = await screen.findByRole('navigation', { name: 'Main navigation' });
    expect(within(nav).getByRole('link', { name: 'Users' })).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'Live view' })).toBeInTheDocument();
    await waitFor(() => expect(window.location.pathname).toBe('/dashboard'));

    // Store selector lists the accessible stores; the bell shows the unread count.
    expect(screen.getByLabelText('Store')).toHaveValue(STORE_KEMANG.id);
    expect(await screen.findByRole('button', { name: 'Notifications (2 unread)' })).toBeInTheDocument();

    // One shared realtime socket subscribing to the selected store.
    await waitFor(() => expect(FakeWebSocket.instances.length).toBeGreaterThan(0));
    const ws = FakeWebSocket.instances[0]!;
    expect(ws.url).toContain('/api/v1/ws?token=dev-token');
    ws.readyState = 1;
    ws.onopen?.();
    expect(ws.sent.map((s) => JSON.parse(s) as { type: string })).toContainEqual({ type: 'subscribe', store_ids: [STORE_KEMANG.id] });
    expect(window.sessionStorage.getItem('cctv.devToken')).toBe('dev-token');
  });

  it('shows the no-access page for users without permissions', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch({
        '/auth/config': { mode: 'dev', issuer: null, client_id: null, audience: null },
        '/me': makeMe(),
      }),
    );
    window.sessionStorage.setItem('cctv.devToken', 'dev-token');
    render(<App queryClient={createTestQueryClient()} />);
    expect(await screen.findByText('No access yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
  });

  it('returns to the dev login when the session is rejected', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch({
        '/auth/config': { mode: 'dev', issuer: null, client_id: null, audience: null },
        '/me': () => new Response(JSON.stringify({ error: { code: 'token_expired', message: 'expired', details: null } }), { status: 401 }),
      }),
    );
    window.sessionStorage.setItem('cctv.devToken', 'stale-token');
    render(<App queryClient={createTestQueryClient()} />);
    expect(await screen.findByText('Your session expired. Please sign in again.')).toBeInTheDocument();
    expect(window.sessionStorage.getItem('cctv.devToken')).toBeNull();
  });
});
