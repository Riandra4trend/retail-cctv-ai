/**
 * Maps API errors to user-facing text. Server failures (5xx, unreadable responses) and client-side
 * failures get translated copy plus the request id to quote; 4xx envelopes still show the server
 * message, which is English only until the API localizes by code. Raw exception text is never shown.
 */
import type { TFunction } from 'i18next';
import { isApiError, type ApiError } from '@/api/client';
import { API_ERROR_CODE, isHttpFallbackCode, isServerErrorStatus, serverFailureCode, UNAVAILABLE_CODES } from '@/api/errorCodes';

/** Codes that have a translated title under `errors.codes.<code>`. */
const KNOWN_CODES = new Set([
  'network_error',
  'unauthenticated',
  'token_expired',
  'forbidden',
  'store_forbidden',
  'individual_reports_disabled',
  'not_found',
  'invalid_transition',
  'conflict',
  'duplicate',
  'payload_too_large',
  'validation_error',
  'rate_limited',
  'edge_error',
  'edge_unavailable',
  'edge_timeout',
  'llm_unavailable',
  'invalid_geometry',
  'invalid_calibration',
  'bad_request',
  'internal_error',
  'service_unavailable',
  'invalid_response',
  'range_not_satisfiable',
]);

export function isOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}

function isServerFailureApiError(error: ApiError): boolean {
  return isServerErrorStatus(error.status) || error.code === API_ERROR_CODE.INVALID_RESPONSE;
}

/** The server (or the proxy in front of it) failed: 5xx, an error page or an unreadable body. */
export function isServerFailure(error: unknown): boolean {
  return isApiError(error) && isServerFailureApiError(error);
}

/** The API cannot be used right now: offline, unreachable, down for maintenance or not routed. */
export function isServiceUnavailableError(error: unknown): boolean {
  return isApiError(error) && UNAVAILABLE_CODES.includes(error.code);
}

/** Short title for an error ("No access", "Store edge box is offline", …). */
export function errorTitle(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (error.isNetworkError && isOffline()) return t('errors.offlineTitle');
    if (KNOWN_CODES.has(error.code)) return t(`errors.codes.${error.code}`);
    if (error.status === 403) return t('errors.codes.forbidden');
    if (error.status === 404) return t('errors.codes.not_found');
    if (error.status >= 500) return t('errors.server');
  }
  return t('errors.generic');
}

/** "Reference: <request id>" for errors the server logged, so users can quote it to support. */
export function errorReference(error: unknown, t: TFunction): string | null {
  if (!isApiError(error) || !isServerFailureApiError(error) || !error.requestId) return null;
  return t('errors.reference', { id: error.requestId });
}

/** The most specific message available: validation details, translated server failures, the server message, or a fallback. */
export function errorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (error.isNetworkError) return isOffline() ? t('errors.offlineDetail') : t('errors.networkDetail');
    const issues = error.validationIssues;
    if (issues.length > 0) {
      return issues
        .map((i) => {
          const loc = i.loc.filter((p) => p !== 'body').join('.');
          return loc ? `${loc}: ${i.msg}` : i.msg;
        })
        .join('; ');
    }
    if (isServerFailureApiError(error)) {
      const detail = t(`errors.details.${serverFailureCode(error.code)}`);
      const reference = errorReference(error, t);
      return reference ? `${detail} ${reference}` : detail;
    }
    if (error.message && !isHttpFallbackCode(error.code)) return error.message;
    return t('errors.httpStatus', { status: error.status });
  }
  return t('errors.unexpectedDetail');
}

export function isForbiddenError(error: unknown): boolean {
  return isApiError(error) && error.status === 403;
}

export function isEdgeError(error: unknown): boolean {
  return isApiError(error) && (error.code === 'edge_unavailable' || error.code === 'edge_timeout');
}
