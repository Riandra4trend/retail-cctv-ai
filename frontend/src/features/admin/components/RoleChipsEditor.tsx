/** Staff role chips with add (normalized like the backend) and remove. */
import { useId, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { addStaffRoles, MAX_STAFF_ROLES } from '../utils/staffRoles';

export interface RoleChipsEditorProps {
  label: string;
  roles: string[];
  onChange: (roles: string[]) => void;
  hint?: ReactNode;
  /** Shown instead of chips when the list is empty. */
  emptyText?: ReactNode;
  disabled?: boolean;
}

export function RoleChipsEditor({ label, roles, onChange, hint, emptyText, disabled }: RoleChipsEditorProps) {
  const { t } = useTranslation();
  const id = useId();
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;

  const add = () => {
    const result = addStaffRoles(roles, input);
    if (result.ok) {
      onChange(result.roles);
      setInput('');
      setError(null);
      return;
    }
    if (result.reason === 'empty') setError(null);
    else if (result.reason === 'invalid') setError(t('admin.common.roleInvalid', { role: result.value ?? input }));
    else if (result.reason === 'duplicate') setError(t('admin.common.roleDuplicate', { role: result.value ?? input }));
    else setError(t('admin.common.roleTooMany', { max: MAX_STAFF_ROLES }));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      add();
    }
  };

  return (
    <div className="field">
      <span id={`${id}-label`} className="field__label">
        {label}
      </span>
      {roles.length > 0 ? (
        <ul className="admin-chip-list" aria-labelledby={`${id}-label`}>
          {roles.map((role) => (
            <li key={role}>
              <span className="chip admin-chip">
                {role}
                {disabled ? null : (
                  <button
                    type="button"
                    className="chip__remove"
                    aria-label={t('admin.common.removeRole', { role })}
                    title={t('admin.common.removeRole', { role })}
                    onClick={() => onChange(roles.filter((r) => r !== role))}
                  >
                    <Icon name="x" size={13} />
                  </button>
                )}
              </span>
            </li>
          ))}
        </ul>
      ) : emptyText ? (
        <div className="text-sm muted">{emptyText}</div>
      ) : null}
      {disabled ? null : (
        <div className="admin-inline-add mt-1">
          <input
            id={id}
            className="input"
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              if (error) setError(null);
            }}
            onKeyDown={onKeyDown}
            placeholder={t('admin.common.rolePlaceholder')}
            aria-label={t('admin.common.newRole', { list: label })}
            aria-describedby={[hintId, errorId].filter(Boolean).join(' ') || undefined}
            aria-invalid={error ? true : undefined}
            maxLength={200}
            autoComplete="off"
          />
          <Button icon="plus" onClick={add} disabled={!input.trim()}>
            {t('admin.common.addRole')}
          </Button>
        </div>
      )}
      {hint ? (
        <div id={hintId} className="field__hint">
          {hint}
        </div>
      ) : null}
      {error ? (
        <div id={errorId} className="field__error" role="alert">
          <Icon name="alertCircle" size={13} />
          <span>{error}</span>
        </div>
      ) : null}
    </div>
  );
}
