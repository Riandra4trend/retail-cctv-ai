/**
 * Low-level HTTP client for the v1 API (docs/api.md §0).
 *
 * - attaches `Authorization: Bearer <token>` and `Accept-Language` to every request,
 * - on 401 asks the auth layer for a silent renew and retries once, then triggers re-login,
 * - turns every non-2xx response into an {@link ApiError} with the server's
 *   `{ error: { code, message, details, request_id } }` payload; proxy error pages (5xx, 52x) become
 *   `service_unavailable` and unreadable success bodies become `invalid_response`,
 * - sends an `X-Request-ID` with every request and keeps the id the server answers with.
 */
import { API_ERROR_CODE, isServerErrorStatus } from './errorCodes';
import { apiFailureLog } from './requestLog';
import { REQUEST_ID_HEADER, requestIdCreate } from './requestId';
import { isJsonResponse, jsonParse, responseRequestId } from './responseBody';
import type { ApiErrorBody, Locale, ValidationIssue } from './types';

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').trim() || '/api/v1';
/** Base URL of the REST API without a trailing slash, e.g. `/api/v1`. */
export const API_BASE_URL = RAW_BASE.replace(/\/+$/, '');

const ABSOLUTE_URL = /^https?:\/\//i;

export class ApiError extends Error {
  /** HTTP status; `0` for network failures. */
  readonly status: number;
  /** Server error code (`forbidden`, `edge_unavailable`, …) or a client code (`network_error`). */
  readonly code: string;
  readonly details: unknown;
  /** Id to quote to support; the same id is in the server and proxy logs. */
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, details: unknown = null, requestId: string | null = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }

  /** `details` of a 422 `validation_error`, otherwise an empty list. */
  get validationIssues(): ValidationIssue[] {
    if (this.code !== 'validation_error' || !Array.isArray(this.details)) return [];
    return this.details.filter(
      (d): d is ValidationIssue =>
        typeof d === 'object' && d !== null && 'msg' in d && typeof (d as ValidationIssue).msg === 'string',
    );
  }

  get isForbidden(): boolean {
    return this.status === 403;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isNetworkError(): boolean {
    return this.status === 0;
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

// ---------------------------------------------------------------------------------------------
// Auth & language bridges (configured by the AuthProvider / i18n layer)
// ---------------------------------------------------------------------------------------------

export interface AuthBridge {
  /** Current access token, if any. */
  getAccessToken(): string | null;
  /** Try a silent renew; resolves to the new token or `null` when that is impossible. */
  refresh(): Promise<string | null>;
  /** Called when a request is still unauthorized after a renew attempt. */
  onUnauthorized(): void;
}

let authBridge: AuthBridge | null = null;
let currentLocale: Locale = 'id';

export function setAuthBridge(bridge: AuthBridge | null): void {
  authBridge = bridge;
}

export function getAccessToken(): string | null {
  return authBridge?.getAccessToken() ?? null;
}

/** Fresh token for WebSocket connects (renews first when the current one was rejected). */
export async function refreshAccessToken(): Promise<string | null> {
  return authBridge ? authBridge.refresh() : null;
}

export function setApiLocale(locale: Locale): void {
  currentLocale = locale;
}

export function getApiLocale(): Locale {
  return currentLocale;
}

// ---------------------------------------------------------------------------------------------
// URLs
// ---------------------------------------------------------------------------------------------

export type QueryValue = string | number | boolean | null | undefined | readonly (string | number)[];
export type QueryParams = { [key: string]: QueryValue };

/** Serializes query params; arrays become comma separated values, empty values are skipped. */
export function buildQueryString(params?: QueryParams): string {
  if (!params) return '';
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    if (Array.isArray(value)) {
      if (value.length === 0) continue;
      search.set(key, value.join(','));
    } else {
      search.set(key, String(value));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : '';
}

export function apiUrl(path: string, params?: QueryParams): string {
  return `${API_BASE_URL}${path}${buildQueryString(params)}`;
}

/** WebSocket URL for an API path (`/ws`, `/live/{id}`), honouring absolute API base URLs. */
export function wsUrl(path: string, params?: QueryParams): string {
  const base = ABSOLUTE_URL.test(API_BASE_URL)
    ? new URL(`${API_BASE_URL}${path}`)
    : new URL(`${API_BASE_URL}${path}`, window.location.origin);
  base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:';
  base.search = buildQueryString(params);
  return base.toString();
}

/**
 * Signed media URLs (`SignedUrl.url`, `Floor.plan_url`) may be absolute or root-relative
 * (`/api/v1/media/stream/<token>`); relative ones are resolved against the API origin.
 */
export function resolveMediaUrl(url: string): string {
  if (/^(https?:|blob:|data:)/i.test(url)) return url;
  if (url.startsWith('/')) {
    return ABSOLUTE_URL.test(API_BASE_URL) ? `${new URL(API_BASE_URL).origin}${url}` : url;
  }
  return `${API_BASE_URL}/${url}`;
}

// ---------------------------------------------------------------------------------------------
// Requests
// ---------------------------------------------------------------------------------------------

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
type ResponseType = 'json' | 'blob' | 'none';

export interface RequestOptions {
  query?: QueryParams;
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /** Send the bearer token (default `true`). */
  auth?: boolean;
  responseType?: ResponseType;
}

const INVALID_RESPONSE_MESSAGE = 'The response body is not JSON';
const BODY_READ_FAILED_MESSAGE = 'The response body could not be read';

async function toApiError(res: Response, requestId: string): Promise<ApiError> {
  const text = await res.text().catch(() => '');
  const parsed = text ? jsonParse(text) : null;
  const body = parsed?.ok ? parsed.value : null;
  const id = responseRequestId(res, body) ?? requestId;
  const err = (body as ApiErrorBody | null)?.error;
  if (err && typeof err.code === 'string') {
    return new ApiError(res.status, err.code, err.message || res.statusText, err.details ?? null, id);
  }
  // A proxy or Cloudflare error page (502/503/504, 52x) instead of the API's own envelope.
  if (isServerErrorStatus(res.status)) {
    return new ApiError(res.status, API_ERROR_CODE.SERVICE_UNAVAILABLE, res.statusText || `HTTP ${res.status}`, null, id);
  }
  // FastAPI default `{ detail: ... }` or another non-envelope body.
  const detail = (body as { detail?: unknown } | null)?.detail;
  const message = typeof detail === 'string' ? detail : res.statusText || `HTTP ${res.status}`;
  return new ApiError(res.status, `http_${res.status}`, message, detail ?? null, id);
}

async function readJson<T>(res: Response, requestId: string): Promise<T> {
  const text = await res.text().catch(() => null);
  if (text === null) throw new ApiError(0, API_ERROR_CODE.NETWORK_ERROR, BODY_READ_FAILED_MESSAGE, null, requestId);
  if (!text) return undefined as T;
  const parsed = isJsonResponse(res) ? jsonParse(text) : null;
  if (parsed?.ok) return parsed.value as T;
  // e.g. an SPA fallback answering /api with index.html and status 200.
  throw new ApiError(res.status, API_ERROR_CODE.INVALID_RESPONSE, INVALID_RESPONSE_MESSAGE, null, responseRequestId(res, null) ?? requestId);
}

function failed(method: HttpMethod, url: string, error: ApiError): ApiError {
  apiFailureLog(method, url, error);
  return error;
}

async function send(
  method: HttpMethod,
  url: string,
  options: RequestOptions,
  token: string | null,
  requestId: string,
): Promise<Response> {
  const headers: Record<string, string> = {
    Accept: options.responseType === 'blob' ? '*/*' : 'application/json',
    'Accept-Language': currentLocale,
    [REQUEST_ID_HEADER]: requestId,
    ...options.headers,
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  let body: BodyInit | undefined;
  if (options.body instanceof FormData || options.body instanceof Blob) {
    body = options.body;
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }

  try {
    return await fetch(url, { method, headers, body, signal: options.signal, credentials: 'same-origin' });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    const message = error instanceof Error ? error.message : 'Network error';
    throw failed(method, url, new ApiError(0, API_ERROR_CODE.NETWORK_ERROR, message, null, requestId));
  }
}

export async function apiRequest<T>(method: HttpMethod, path: string, options: RequestOptions = {}): Promise<T> {
  const url = apiUrl(path, options.query);
  const useAuth = options.auth !== false;
  const requestId = requestIdCreate();
  let res = await send(method, url, options, useAuth ? getAccessToken() : null, requestId);

  if (res.status === 401 && useAuth && authBridge) {
    const fresh = await authBridge.refresh().catch(() => null);
    if (fresh) res = await send(method, url, options, fresh, requestId);
    if (res.status === 401) authBridge.onUnauthorized();
  }

  if (!res.ok) throw failed(method, url, await toApiError(res, requestId));

  const responseType = options.responseType ?? 'json';
  if (res.status === 204 || responseType === 'none') return undefined as T;
  if (responseType === 'blob') return (await res.blob()) as T;
  return readJson<T>(res, requestId).catch((error: unknown) => {
    throw isApiError(error) ? failed(method, url, error) : error;
  });
}

export const http = {
  get: <T>(path: string, query?: QueryParams, options?: Omit<RequestOptions, 'query'>) =>
    apiRequest<T>('GET', path, { ...options, query }),
  post: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'body'>) =>
    apiRequest<T>('POST', path, { ...options, body }),
  put: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'body'>) =>
    apiRequest<T>('PUT', path, { ...options, body }),
  patch: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'body'>) =>
    apiRequest<T>('PATCH', path, { ...options, body }),
  delete: <T = void>(path: string, options?: RequestOptions) =>
    apiRequest<T>('DELETE', path, { responseType: 'none', ...options }),
  /** Authenticated binary download (snapshots), e.g. to build an object URL. */
  blob: (path: string, query?: QueryParams, options?: Omit<RequestOptions, 'query' | 'responseType'>) =>
    apiRequest<Blob>('GET', path, { ...options, query, responseType: 'blob' }),
};

/** `encodeURIComponent` for path segments. */
export const seg = (value: string | number): string => encodeURIComponent(String(value));
