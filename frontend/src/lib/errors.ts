/**
 * Maps API errors to user-facing text. Server messages are already localized (Accept-Language),
 * so they are shown as-is; client-side failures and well-known codes get translated titles.
 */
import type { TFunction } from 'i18next';
import { isApiError } from '@/api/client';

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
  'edge_unavailable',
  'edge_timeout',
  'llm_unavailable',
  'invalid_geometry',
  'invalid_calibration',
  'bad_request',
]);

/** Short title for an error ("No access", "Store edge box is offline", …). */
export function errorTitle(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (KNOWN_CODES.has(error.code)) return t(`errors.codes.${error.code}`);
    if (error.status === 403) return t('errors.codes.forbidden');
    if (error.status === 404) return t('errors.codes.not_found');
    if (error.status >= 500) return t('errors.server');
  }
  return t('errors.generic');
}

/** The most specific message available: validation details, the server message, or a fallback. */
export function errorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (error.isNetworkError) return t('errors.networkDetail');
    const issues = error.validationIssues;
    if (issues.length > 0) {
      return issues
        .map((i) => {
          const loc = i.loc.filter((p) => p !== 'body').join('.');
          return loc ? `${loc}: ${i.msg}` : i.msg;
        })
        .join('; ');
    }
    if (error.message) return error.message;
    return t('errors.httpStatus', { status: error.status });
  }
  if (error instanceof Error && error.message) return error.message;
  return t('errors.generic');
}

export function isForbiddenError(error: unknown): boolean {
  return isApiError(error) && error.status === 403;
}

export function isEdgeError(error: unknown): boolean {
  return isApiError(error) && (error.code === 'edge_unavailable' || error.code === 'edge_timeout');
}
