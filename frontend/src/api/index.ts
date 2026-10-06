/**
 * Typed API layer: one function per endpoint in docs/api.md plus React Query hooks.
 *
 * - `client.ts`      HTTP core (`http`, `ApiError`, URLs for WebSockets and signed media)
 * - `types.ts`       request/response shapes
 * - `queryKeys.ts`   React Query keys
 * - domain modules   endpoint functions + hooks
 */
export * from './admin';
export * from './analytics';
export * from './auth';
export * from './cameras';
export * from './client';
export * from './common';
export * from './events';
export * from './notifications';
export * from './org';
export * from './queryKeys';
export * from './reports';
export * from './rules';
export type * from './types';
export { PERMISSIONS, RETENTION_BOUNDS, ROLES, SCOPE_TYPES } from './types';
export * from './zones';
