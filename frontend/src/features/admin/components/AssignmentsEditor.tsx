/** Role assignment rows: role, scope type (org / region / store) and the scope itself. */
import { useTranslation } from 'react-i18next';
import { useRegions, useStores } from '@/api/org';
import { ROLES, SCOPE_TYPES, type Role, type ScopeType } from '@/api/types';
import { useMe } from '@/auth/MeProvider';
import { Button, IconButton } from '@/components/ui/Button';
import { Field, Input, Select } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import {
  assignmentIssues,
  assignmentListIssue,
  MAX_ASSIGNMENTS,
  newAssignmentDraft,
  withScopeType,
  type AssignmentDraft,
} from '../utils/assignments';

export interface AssignmentsEditorProps {
  rows: AssignmentDraft[];
  onChange: (rows: AssignmentDraft[]) => void;
  /** Show validation messages (after the first submit attempt). */
  showIssues: boolean;
  disabled?: boolean;
}

function roleHint(t: (key: string) => string, role: Role): string {
  switch (role) {
    case 'owner':
      return t('admin.users.roleHints.owner');
    case 'area_manager':
      return t('admin.users.roleHints.area_manager');
    case 'store_manager':
      return t('admin.users.roleHints.store_manager');
    case 'hr_viewer':
      return t('admin.users.roleHints.hr_viewer');
    case 'analyst':
      return t('admin.users.roleHints.analyst');
    default:
      return t('admin.users.roleHints.admin');
  }
}

export function AssignmentsEditor({ rows, onChange, showIssues, disabled }: AssignmentsEditorProps) {
  const { t } = useTranslation();
  const { me } = useMe();
  const regions = useRegions();
  const stores = useStores();
  const issues = assignmentIssues(rows);
  const listIssue = assignmentListIssue(rows);

  const patch = (key: string, next: (row: AssignmentDraft) => AssignmentDraft) => onChange(rows.map((r) => (r.key === key ? next(r) : r)));

  const scopePicker = (row: AssignmentDraft, missing: boolean) => {
    const error = showIssues && missing ? t('admin.users.scopeRequired') : undefined;
    if (row.scope_type === 'org') {
      return (
        <Field label={t('enums.scopeType.org')}>
          <Input value={me.org.name} readOnly aria-readonly="true" />
        </Field>
      );
    }
    const isRegion = row.scope_type === 'region';
    const query = isRegion ? regions : stores;
    const options = (isRegion ? regions.data : stores.data)?.map((o) => ({ id: o.id, name: o.name })) ?? [];
    const listed = options.some((o) => o.id === row.scope_id);
    return (
      <Field
        label={isRegion ? t('enums.scopeType.region') : t('enums.scopeType.store')}
        error={error ?? (query.isError ? t('admin.common.optionsFailed') : undefined)}
      >
        <Select value={row.scope_id} disabled={disabled} onChange={(e) => patch(row.key, (r) => ({ ...r, scope_id: e.target.value, scope_name: undefined }))}>
          <option value="">{query.isLoading ? t('common.loading') : t('common.select')}</option>
          {row.scope_id && !listed ? <option value={row.scope_id}>{row.scope_name ?? row.scope_id}</option> : null}
          {options.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </Field>
    );
  };

  return (
    <fieldset className="fieldset">
      <legend>{t('admin.users.assignments')}</legend>
      <div className="stack-sm">
        <div className="field__hint">{t('admin.users.assignmentsHint')}</div>
        {rows.length > 0 ? (
          <ul className="admin-assignments">
            {rows.map((row, index) => {
              const rowIssues = issues[index] ?? [];
              return (
                <li key={row.key} className="admin-assignment">
                  <Field label={t('admin.users.role')} error={showIssues && rowIssues.includes('role_required') ? t('admin.users.roleRequired') : undefined}>
                    <Select value={row.role} disabled={disabled} onChange={(e) => patch(row.key, (r) => ({ ...r, role: e.target.value as Role | '' }))}>
                      <option value="">{t('common.select')}</option>
                      {ROLES.map((role) => (
                        <option key={role} value={role}>
                          {t(`enums.role.${role}`)}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  <Field label={t('admin.users.scopeType')}>
                    <Select
                      value={row.scope_type}
                      disabled={disabled}
                      onChange={(e) => patch(row.key, (r) => withScopeType(r, e.target.value as ScopeType, me.org.id))}
                    >
                      {SCOPE_TYPES.map((s) => (
                        <option key={s} value={s}>
                          {t(`enums.scopeType.${s}`)}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  {scopePicker(row, rowIssues.includes('scope_required'))}
                  <div className="admin-assignment__remove">
                    <IconButton
                      icon="trash"
                      label={t('admin.users.removeAssignment', { n: index + 1 })}
                      onClick={() => onChange(rows.filter((r) => r.key !== row.key))}
                      disabled={disabled || rows.length <= 1}
                    />
                  </div>
                  {row.role ? <p className="admin-assignment__note field__hint">{roleHint(t, row.role)}</p> : null}
                  {showIssues && rowIssues.includes('duplicate') ? (
                    <div className="admin-assignment__note field__error" role="alert">
                      <Icon name="alertCircle" size={13} />
                      <span>{t('admin.users.duplicateAssignment')}</span>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
        <div>
          <Button
            size="sm"
            icon="plus"
            disabled={disabled || rows.length >= MAX_ASSIGNMENTS}
            onClick={() => onChange([...rows, newAssignmentDraft()])}
          >
            {t('admin.users.addAssignment')}
          </Button>
        </div>
        {showIssues && listIssue === 'empty' ? (
          <div className="field__error" role="alert">
            <Icon name="alertCircle" size={13} />
            <span>{t('admin.users.assignmentsRequired')}</span>
          </div>
        ) : null}
        <div className="field__hint">{t('admin.users.orgScopeNote')}</div>
      </div>
    </fieldset>
  );
}
