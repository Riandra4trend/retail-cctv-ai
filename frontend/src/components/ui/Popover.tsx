/** Anchored popover / dropdown menu with outside-click and Escape handling. */
import { useId, useRef, useState, type ReactNode } from 'react';
import { useClickOutside, useEscapeKey } from '@/lib/hooks';

export interface PopoverRenderProps {
  open: boolean;
  toggle: () => void;
  close: () => void;
  triggerProps: {
    'aria-expanded': boolean;
    'aria-haspopup': 'menu' | 'dialog' | 'listbox';
    'aria-controls': string;
    onClick: () => void;
  };
}

export interface PopoverProps {
  trigger: (props: PopoverRenderProps) => ReactNode;
  children: ReactNode | ((close: () => void) => ReactNode);
  align?: 'left' | 'right';
  kind?: 'menu' | 'dialog' | 'listbox';
  width?: number | string;
  label?: string;
  className?: string;
}

export function Popover({ trigger, children, align = 'right', kind = 'dialog', width, label, className }: PopoverProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = () => setOpen(false);
  useClickOutside([rootRef], open, close);
  useEscapeKey(open, () => {
    close();
    rootRef.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus();
  });
  return (
    <div ref={rootRef} style={{ position: 'relative', display: 'inline-flex' }} className={className}>
      {trigger({
        open,
        toggle: () => setOpen((o) => !o),
        close,
        triggerProps: { 'aria-expanded': open, 'aria-haspopup': kind, 'aria-controls': id, onClick: () => setOpen((o) => !o) },
      })}
      {open ? (
        <div
          id={id}
          role={kind === 'menu' ? 'menu' : kind === 'listbox' ? undefined : 'dialog'}
          aria-label={label}
          className={['popover', align === 'right' ? 'popover--right' : ''].join(' ')}
          style={{ top: 'calc(100% + 6px)', width, left: align === 'left' ? 0 : undefined }}
        >
          {typeof children === 'function' ? children(close) : children}
        </div>
      ) : null}
    </div>
  );
}

export function MenuItem({
  children,
  onSelect,
  icon,
  danger,
  checked,
  disabled,
}: {
  children: ReactNode;
  onSelect: () => void;
  icon?: ReactNode;
  danger?: boolean;
  checked?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role={checked === undefined ? 'menuitem' : 'menuitemradio'}
      aria-checked={checked}
      disabled={disabled}
      className={['menu__item', danger && 'menu__item--danger'].filter(Boolean).join(' ')}
      onClick={onSelect}
    >
      {icon}
      <span className="grow">{children}</span>
    </button>
  );
}
