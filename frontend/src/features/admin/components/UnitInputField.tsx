/** Labelled input with a unit suffix ("days", "m"); same markup and ARIA wiring as `Field`. */
import { useId, type InputHTMLAttributes, type ReactNode } from 'react';
import { Icon } from '@/components/ui/Icon';

export interface UnitInputFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'id'> {
  label: ReactNode;
  /** Visible suffix; also read after the label by screen readers. */
  unit: string;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
}

export function UnitInputField({ label, unit, hint, error, required, className, ...input }: UnitInputFieldProps) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  return (
    <div className={['field', className].filter(Boolean).join(' ')}>
      <label htmlFor={id} className="field__label">
        {label}
        <span className="sr-only"> ({unit})</span>
        {required ? (
          <span className="req" aria-hidden="true">
            *
          </span>
        ) : null}
      </label>
      <div className="input-group">
        <input
          id={id}
          className="input"
          aria-describedby={[hintId, errorId].filter(Boolean).join(' ') || undefined}
          aria-invalid={error ? true : undefined}
          aria-required={required || undefined}
          {...input}
        />
        <span className="input-group__addon" aria-hidden="true">
          {unit}
        </span>
      </div>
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
