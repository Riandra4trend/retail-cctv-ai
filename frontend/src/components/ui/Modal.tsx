/**
 * Accessible modal dialog and drawer: portal, focus trap, Escape to close, focus restore,
 * body scroll lock, `aria-modal` with labelled title.
 */
import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { Button, IconButton, type ButtonVariant } from './Button';
import { Field, Textarea } from './Form';
import { InlineError } from './Feedback';

const FOCUSABLE =
  'a[href], area[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), video[controls]';

let openLayers = 0;

function useDialogBehaviour(open: boolean, containerRef: RefObject<HTMLElement | null>, onClose: () => void, initialFocus?: RefObject<HTMLElement | null>) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return undefined;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    openLayers += 1;
    const layer = openLayers;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const focusFirst = () => {
      const el = containerRef.current;
      if (!el) return;
      const target = initialFocus?.current ?? el.querySelector<HTMLElement>('[data-autofocus]') ?? el.querySelector<HTMLElement>(FOCUSABLE) ?? el;
      target.focus({ preventScroll: true });
    };
    const raf = window.requestAnimationFrame(focusFirst);

    const onKeyDown = (e: KeyboardEvent) => {
      if (layer !== openLayers) return; // only the top-most layer reacts
      if (e.key === 'Escape') {
        e.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const el = containerRef.current;
      if (!el) return;
      const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((n) => n.offsetParent !== null || n === document.activeElement);
      if (items.length === 0) {
        e.preventDefault();
        return;
      }
      const first = items[0]!;
      const last = items[items.length - 1]!;
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKeyDown, true);
      openLayers -= 1;
      if (openLayers === 0) document.body.style.overflow = prevOverflow;
      previouslyFocused?.focus?.({ preventScroll: true });
    };
  }, [open, containerRef, initialFocus]);
}

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  children?: ReactNode;
  footer?: ReactNode;
  /** Close when clicking the backdrop (default true). */
  dismissible?: boolean;
  initialFocus?: RefObject<HTMLElement | null>;
}

export function Modal({ open, onClose, title, description, size = 'md', children, footer, dismissible = true, initialFocus }: ModalProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descId = useId();
  useDialogBehaviour(open, ref, onClose, initialFocus);
  if (!open) return null;
  return createPortal(
    <div
      className="backdrop"
      onMouseDown={(e) => {
        if (dismissible && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        className={['modal', size !== 'md' && `modal--${size}`].filter(Boolean).join(' ')}
      >
        <div className="modal__header">
          <div className="grow">
            <h2 id={titleId} className="modal__title">
              {title}
            </h2>
            {description ? (
              <p id={descId} className="modal__desc">
                {description}
              </p>
            ) : null}
          </div>
          <IconButton icon="x" label={t('common.close')} onClick={onClose} size="sm" />
        </div>
        <div className="modal__body">{children}</div>
        {footer ? <div className="modal__footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  side?: 'right' | 'left';
  width?: number | string;
  children?: ReactNode;
  actions?: ReactNode;
}

export function Drawer({ open, onClose, title, side = 'right', width, children, actions }: DrawerProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useDialogBehaviour(open, ref, onClose);
  if (!open) return null;
  return createPortal(
    <>
      <div className="drawer-backdrop" onMouseDown={onClose} />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={['drawer', side === 'left' && 'drawer--left'].filter(Boolean).join(' ')}
        style={width ? { width } : undefined}
      >
        <div className="drawer__header">
          <h2 id={titleId} className="modal__title truncate">
            {title}
          </h2>
          <div className="row">
            {actions}
            <IconButton icon="x" label={t('common.close')} onClick={onClose} size="sm" />
          </div>
        </div>
        <div className="drawer__body">{children}</div>
      </div>
    </>,
    document.body,
  );
}

export interface ConfirmDialogProps {
  open: boolean;
  title: ReactNode;
  message?: ReactNode;
  confirmLabel?: ReactNode;
  cancelLabel?: ReactNode;
  variant?: ButtonVariant;
  loading?: boolean;
  error?: unknown;
  /** When set, a free-text reason is collected and passed to onConfirm. */
  requireText?: { label: string; placeholder?: string; required?: boolean };
  onConfirm: (text?: string) => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  cancelLabel,
  variant = 'danger',
  loading,
  error,
  requireText,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  useEffect(() => {
    if (open) setText('');
  }, [open]);
  const blocked = Boolean(requireText?.required && !text.trim());
  return (
    <Modal
      open={open}
      onClose={onCancel}
      title={title}
      size="sm"
      footer={
        <>
          <Button onClick={onCancel} disabled={loading}>
            {cancelLabel ?? t('common.cancel')}
          </Button>
          <Button variant={variant} loading={loading} disabled={blocked} onClick={() => onConfirm(requireText ? text.trim() : undefined)} data-autofocus>
            {confirmLabel ?? t('common.confirm')}
          </Button>
        </>
      }
    >
      <div className="stack">
        {message ? <div className="text-sm" style={{ color: 'var(--text-2)' }}>{message}</div> : null}
        {requireText ? (
          <Field label={requireText.label} required={requireText.required}>
            <Textarea value={text} placeholder={requireText.placeholder} onChange={(e) => setText(e.target.value)} rows={3} />
          </Field>
        ) : null}
        <InlineError error={error} />
      </div>
    </Modal>
  );
}
