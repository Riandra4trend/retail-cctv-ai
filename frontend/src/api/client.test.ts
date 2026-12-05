import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, buildQueryString, resolveMediaUrl, setApiLocale, setAuthBridge, wsUrl } from './client';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => {
  setAuthBridge(null);
  setApiLocale('id');
  vi.unstubAllGlobals();
});

describe('buildQueryString', () => {
  it('joins arrays with commas and skips empty values', () => {
    expect(buildQueryString({ store_ids: ['a', 'b'], q: '', x: undefined, y: null, limit: 50, flag: true, empty: [] })).toBe(
      '?store_ids=a%2Cb&limit=50&flag=true',
    );
    expect(buildQueryString({})).toBe('');
  });
});

describe('URLs', () => {
  it('derives WebSocket URLs from the page origin', () => {
    expect(wsUrl('/ws', { token: 'abc' })).toBe(`ws://${window.location.host}/api/v1/ws?token=abc`);
  });

  it('resolves media URLs', () => {
    expect(resolveMediaUrl('https://cdn.example.com/x.jpg')).toBe('https://cdn.example.com/x.jpg');
    expect(resolveMediaUrl('/api/v1/media/stream/t')).toBe('/api/v1/media/stream/t');
    expect(resolveMediaUrl('media/stream/t')).toBe('/api/v1/media/stream/t');
  });
});

describe('apiRequest', () => {
  it('sends the bearer token and Accept-Language', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    setApiLocale('en');
    setAuthBridge({ getAccessToken: () => 'tok', refresh: async () => null, onUnauthorized: () => undefined });
    await apiRequest('GET', '/me');
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/me');
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe('Bearer tok');
    expect(headers['Accept-Language']).toBe('en');
  });

  it('turns error bodies into ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ error: { code: 'invalid_transition', message: 'Not allowed', details: null } }, 409)),
    );
    const err = await apiRequest('POST', '/events/1/transition', { body: { to: 'resolved' } }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: 'invalid_transition', message: 'Not allowed' });
  });

  it('exposes validation issues', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({ error: { code: 'validation_error', message: 'Invalid', details: [{ loc: ['body', 'name'], msg: 'required' }] } }, 422),
      ),
    );
    const err = (await apiRequest('POST', '/rules').catch((e: unknown) => e)) as ApiError;
    expect(err.validationIssues).toEqual([{ loc: ['body', 'name'], msg: 'required' }]);
  });

  it('renews the token once on 401 and retries', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'token_expired', message: 'expired', details: null } }, 401))
      .mockResolvedValueOnce(jsonResponse({ count: 3 }));
    vi.stubGlobal('fetch', fetchMock);
    const onUnauthorized = vi.fn();
    setAuthBridge({ getAccessToken: () => 'old', refresh: async () => 'new', onUnauthorized });
    await expect(apiRequest('GET', '/notifications/unread-count')).resolves.toEqual({ count: 3 });
    const retryHeaders = (fetchMock.mock.calls[1] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(retryHeaders.Authorization).toBe('Bearer new');
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it('asks for re-login when renewal fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ error: { code: 'unauthenticated', message: 'no', details: null } }, 401)));
    const onUnauthorized = vi.fn();
    setAuthBridge({ getAccessToken: () => 'old', refresh: async () => null, onUnauthorized });
    await expect(apiRequest('GET', '/me')).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it('maps network failures and non-JSON errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(apiRequest('GET', '/me')).rejects.toMatchObject({ status: 0, code: 'network_error' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>Bad gateway</html>', { status: 502, statusText: 'Bad Gateway' })));
    await expect(apiRequest('GET', '/me')).rejects.toMatchObject({ status: 502, code: 'service_unavailable' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>Not here</html>', { status: 404, statusText: 'Not Found' })));
    await expect(apiRequest('GET', '/me')).rejects.toMatchObject({ status: 404, code: 'http_404' });
  });

  it('returns undefined for 204', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(apiRequest('POST', '/notifications/read-all')).resolves.toBeUndefined();
  });
});
