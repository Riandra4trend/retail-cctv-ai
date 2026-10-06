/** Staff role lists (organization `staff_roles`, store overrides). */
import { normalizeRole } from '@/contracts';

export const MAX_STAFF_ROLES = 50;

export type AddRolesResult =
  | { ok: true; roles: string[]; added: string[] }
  | { ok: false; reason: 'empty' | 'invalid' | 'duplicate' | 'too_many'; value?: string };

/**
 * Adds one or more comma-separated role names, normalized like the backend's `normalize_role`
 * (lower case, single spaces). Fails on the first invalid name; duplicates are skipped, and a
 * single duplicate is reported.
 */
export function addStaffRoles(roles: readonly string[], input: string): AddRolesResult {
  const parts = input
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) return { ok: false, reason: 'empty' };
  const next = [...roles];
  const added: string[] = [];
  for (const part of parts) {
    const role = normalizeRole(part);
    if (!role) return { ok: false, reason: 'invalid', value: part };
    if (next.includes(role)) continue;
    if (next.length >= MAX_STAFF_ROLES) return { ok: false, reason: 'too_many' };
    next.push(role);
    added.push(role);
  }
  if (added.length === 0) return { ok: false, reason: 'duplicate', value: normalizeRole(parts[0] ?? '') ?? parts[0] };
  return { ok: true, roles: next, added };
}

/** Element-wise equality of two string lists. */
export function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}
