import { describe, expect, it } from 'vitest';
import type { RoleAssignment } from '@/api/types';
import {
  assignmentIssues,
  assignmentListIssue,
  assignmentsValid,
  fromRoleAssignments,
  grantsOrgUserManagement,
  newAssignmentDraft,
  sameAssignments,
  toAssignmentInputs,
  withScopeType,
  type AssignmentDraft,
} from './assignments';

const row = (partial: Partial<AssignmentDraft>): AssignmentDraft => ({ ...newAssignmentDraft(), ...partial });

describe('assignment validation', () => {
  it('requires a role and a scope on every row', () => {
    expect(assignmentIssues([row({})])).toEqual([['role_required', 'scope_required']]);
    expect(assignmentIssues([row({ role: 'store_manager', scope_id: 's1' })])).toEqual([[]]);
  });

  it('flags the second identical role + scope as a duplicate', () => {
    const rows = [
      row({ role: 'store_manager', scope_type: 'store', scope_id: 's1' }),
      row({ role: 'store_manager', scope_type: 'store', scope_id: 's1' }),
      row({ role: 'analyst', scope_type: 'store', scope_id: 's1' }),
    ];
    expect(assignmentIssues(rows)).toEqual([[], ['duplicate'], []]);
    expect(assignmentsValid(rows)).toBe(false);
  });

  it('requires at least one row', () => {
    expect(assignmentListIssue([])).toBe('empty');
    expect(assignmentsValid([])).toBe(false);
    expect(assignmentListIssue([row({})])).toBeNull();
  });
});

describe('withScopeType', () => {
  it('points org scopes at the organization and clears other scopes', () => {
    const r = row({ role: 'owner', scope_type: 'store', scope_id: 's1' });
    expect(withScopeType(r, 'org', 'org-1')).toMatchObject({ role: 'owner', scope_type: 'org', scope_id: 'org-1', key: r.key });
    expect(withScopeType(r, 'region', 'org-1')).toMatchObject({ scope_type: 'region', scope_id: '' });
    expect(withScopeType(r, 'store', 'org-1')).toBe(r);
  });
});

describe('payload conversion', () => {
  it('drops incomplete rows and duplicates', () => {
    expect(
      toAssignmentInputs([
        row({ role: 'admin', scope_type: 'org', scope_id: 'org-1' }),
        row({ role: 'admin', scope_type: 'org', scope_id: 'org-1' }),
        row({ role: '', scope_type: 'store', scope_id: 's1' }),
      ]),
    ).toEqual([{ role: 'admin', scope_type: 'org', scope_id: 'org-1' }]);
  });

  it('round-trips server assignments and keeps the scope name', () => {
    const list: RoleAssignment[] = [{ id: 'a1', role: 'store_manager', scope_type: 'store', scope_id: 's1', scope_name: 'Kemang' }];
    const drafts = fromRoleAssignments(list);
    expect(drafts[0]).toMatchObject({ role: 'store_manager', scope_type: 'store', scope_id: 's1', scope_name: 'Kemang' });
    expect(toAssignmentInputs(drafts)).toEqual([{ role: 'store_manager', scope_type: 'store', scope_id: 's1' }]);
  });

  it('compares assignment sets regardless of order', () => {
    const a = [
      { role: 'admin' as const, scope_type: 'org' as const, scope_id: 'o' },
      { role: 'analyst' as const, scope_type: 'store' as const, scope_id: 's' },
    ];
    expect(sameAssignments(a, [...a].reverse())).toBe(true);
    expect(sameAssignments(a, a.slice(0, 1))).toBe(false);
  });

  it('detects organization-wide user management', () => {
    expect(grantsOrgUserManagement([{ role: 'admin', scope_type: 'org', scope_id: 'o' }])).toBe(true);
    expect(grantsOrgUserManagement([{ role: 'owner', scope_type: 'store', scope_id: 's' }])).toBe(false);
  });
});
