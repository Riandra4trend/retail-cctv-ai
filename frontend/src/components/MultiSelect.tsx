/** Checkbox dropdown for multi-value filters (stores, severities, zone types, …). */
import { useId, useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Popover } from './ui/Popover';
import { Icon } from './ui/Icon';

export interface MultiSelectOption<T extends string = string> {
  value: T;
  label: ReactNode;
  /** Text used for filtering when `label` is not a string. */
  searchText?: string;
  disabled?: boolean;
  hint?: ReactNode;
}

export interface MultiSelectProps<T extends string = string> {
  label: string;
  options: MultiSelectOption<T>[];
  value: T[];
  onChange: (value: T[]) => void;
  placeholder?: string;
  /** Show a filter box when there are more options than this (default 8). */
  searchThreshold?: number;
  hideLabel?: boolean;
  disabled?: boolean;
  width?: number | string;
  size?: 'sm' | 'md';
}

export function MultiSelect<T extends string = string>({
  label,
  options,
  value,
  onChange,
  placeholder,
  searchThreshold = 8,
  hideLabel,
  disabled,
  width = 260,
  size = 'md',
}: MultiSelectProps<T>) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const labelId = useId();
  const selected = useMemo(() => new Set(value), [value]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter((o) => (o.searchText ?? (typeof o.label === 'string' ? o.label : String(o.value))).toLowerCase().includes(q));
  }, [options, query]);

  const summary = (() => {
    if (value.length === 0) return placeholder ?? t('multiSelect.placeholder');
    if (value.length === 1) {
      const opt = options.find((o) => o.value === value[0]);
      return opt ? opt.label : value[0];
    }
    return t('multiSelect.selected', { count: value.length });
  })();

  const toggle = (v: T) => {
    const next = new Set(selected);
    if (next.has(v)) next.delete(v);
    else next.add(v);
    onChange(options.filter((o) => next.has(o.value)).map((o) => o.value));
  };

  return (
    <div className="field" style={{ minWidth: 0 }}>
      <span id={labelId} className={hideLabel ? 'sr-only' : 'field__label'}>
        {label}
      </span>
      <Popover
        align="left"
        kind="dialog"
        width={width}
        label={label}
        trigger={({ triggerProps }) => (
          <button
            type="button"
            className={['select', size === 'sm' && 'select--sm'].filter(Boolean).join(' ')}
            style={{ textAlign: 'left', minWidth: 140 }}
            aria-labelledby={labelId}
            aria-describedby={undefined}
            disabled={disabled}
            {...triggerProps}
          >
            <span className="truncate" style={{ display: 'block', color: value.length ? 'var(--text)' : 'var(--text-muted)' }}>
              {summary}
            </span>
          </button>
        )}
      >
        <div className="stack-sm" style={{ padding: 4 }}>
          {options.length > searchThreshold ? (
            <input
              className="input input--sm"
              type="search"
              value={query}
              placeholder={t('multiSelect.search')}
              aria-label={t('multiSelect.search')}
              onChange={(e) => setQuery(e.target.value)}
              autoFocus
            />
          ) : null}
          <div role="group" aria-labelledby={labelId} style={{ maxHeight: 280, overflowY: 'auto' }}>
            {filtered.length === 0 ? <div className="muted text-sm" style={{ padding: 8 }}>{t('multiSelect.noOptions')}</div> : null}
            {filtered.map((o) => (
              <label key={o.value} className="menu__item" style={{ cursor: o.disabled ? 'not-allowed' : 'pointer' }}>
                <input type="checkbox" checked={selected.has(o.value)} disabled={o.disabled} onChange={() => toggle(o.value)} />
                <span className="grow" style={{ minWidth: 0 }}>
                  <span className="truncate" style={{ display: 'block' }}>
                    {o.label}
                  </span>
                  {o.hint ? <span className="text-xs muted">{o.hint}</span> : null}
                </span>
              </label>
            ))}
          </div>
          {value.length > 0 ? (
            <button type="button" className="menu__item" onClick={() => onChange([])}>
              <Icon name="x" size={14} />
              {t('multiSelect.clear')}
            </button>
          ) : null}
        </div>
      </Popover>
    </div>
  );
}
