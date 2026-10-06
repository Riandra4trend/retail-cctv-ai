/** Role-assignment rows for the user invite / edit dialogs (docs/api.md §1, §11). */
import type { AssignmentInput, Role, RoleAssignment, ScopeType, UUID } from '@/api/types';
import { localKey } from './ids';

/** Backend limit (`assignments` max 100). */
export const MAX_ASSIGNMENTS = 100;

export interface AssignmentDraft {
  key: string;
  role: Role | '';
  scope_type: ScopeType;
  scope_id: UUID | '';
  /** Server-side name of the scope (kept for display when the scope is no longer listed). */
  scope_name?: string;
}

export type AssignmentIssue = 'role_required' | 'scope_required' | 'duplicate';
export type AssignmentListIssue = 'empty' | 'too_many';

export function newAssignmentDraft(scopeType: ScopeType = 'store', scopeId: UUID | '' = ''): AssignmentDraft {
  return { key: localKey('asg'), role: '', scope_type: scopeType, scope_id: scopeId };
}

/** Changing the scope type resets the scope (an org scope always points at the user's org). */
export function withScopeType(row: AssignmentDraft, scopeType: ScopeType, orgId: UUID): AssignmentDraft {
  if (row.scope_type === scopeType) return row;
  return { key: row.key, role: row.role, scope_type: scopeType, scope_id: scopeType === 'org' ? orgId : '' };
}

const keyOf = (a: { role: string; scope_type: string; scope_id: string }) => `${a.role}|${a.scope_type}|${a.scope_id}`;

/** Issues per row; the second identical role + scope is flagged as a duplicate. */
export function assignmentIssues(rows: readonly AssignmentDraft[]): AssignmentIssue[][] {
  const seen = new Set<string>();
  return rows.map((row) => {
    const issues: AssignmentIssue[] = [];
    if (!row.role) issues.push('role_required');
    if (!row.scope_id) issues.push('scope_required');
    if (row.role && row.scope_id) {
      const k = keyOf(row);
      if (seen.has(k)) issues.push('duplicate');
      else seen.add(k);
    }
    return issues;
  });
}

export function assignmentListIssue(rows: readonly AssignmentDraft[]): AssignmentListIssue | null {
  if (rows.length === 0) return 'empty';
  if (rows.length > MAX_ASSIGNMENTS) return 'too_many';
  return null;
}

export function assignmentsValid(rows: readonly AssignmentDraft[]): boolean {
  return assignmentListIssue(rows) === null && assignmentIssues(rows).every((issues) => issues.length === 0);
}

/** Complete, de-duplicated rows as the API payload. */
export function toAssignmentInputs(rows: readonly AssignmentDraft[]): AssignmentInput[] {
  const out: AssignmentInput[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    if (!row.role || !row.scope_id) continue;
    const k = keyOf(row);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ role: row.role, scope_type: row.scope_type, scope_id: row.scope_id });
  }
  return out;
}

export function fromRoleAssignments(list: readonly RoleAssignment[]): AssignmentDraft[] {
  return list.map((a) => ({ key: localKey('asg'), role: a.role, scope_type: a.scope_type, scope_id: a.scope_id, scope_name: a.scope_name }));
}

/** Set equality (order does not matter). */
export function sameAssignments(a: readonly AssignmentInput[], b: readonly AssignmentInput[]): boolean {
  const sa = new Set(a.map(keyOf));
  const sb = new Set(b.map(keyOf));
  if (sa.size !== sb.size) return false;
  for (const k of sa) if (!sb.has(k)) return false;
  return true;
}

/** Organization-wide owner or admin: the roles that grant `users.manage` at org scope. */
export function grantsOrgUserManagement(list: readonly AssignmentInput[]): boolean {
  return list.some((a) => a.scope_type === 'org' && (a.role === 'owner' || a.role === 'admin'));
}
