/** Toast notifications (aria-live polite region, auto-dismiss). */
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { IconButton } from './Button';
import { Icon } from './Icon';

export type ToastTone = 'info' | 'success' | 'warning' | 'error';

interface ToastItem {
  id: number;
  tone: ToastTone;
  title: ReactNode;
  body?: ReactNode;
  action?: { label: string; onClick: () => void };
}

interface ToastApi {
  show: (toast: Omit<ToastItem, 'id'> & { durationMs?: number }) => void;
  success: (title: ReactNode, body?: ReactNode) => void;
  error: (title: ReactNode, body?: ReactNode) => void;
  info: (title: ReactNode, body?: ReactNode) => void;
  warning: (title: ReactNode, body?: ReactNode) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

const ICONS: Record<ToastTone, string> = { info: 'info', success: 'checkCircle', warning: 'alert', error: 'alertCircle' };

export function ToastProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const [items, setItems] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => setItems((list) => list.filter((i) => i.id !== id)), []);

  const show = useCallback<ToastApi['show']>(
    ({ durationMs, ...toast }) => {
      const id = nextId.current++;
      setItems((list) => [...list.slice(-3), { ...toast, id }]);
      const ms = durationMs ?? (toast.tone === 'error' ? 8000 : 5000);
      window.setTimeout(() => dismiss(id), ms);
    },
    [dismiss],
  );

  const api = useMemo<ToastApi>(
    () => ({
      show,
      success: (title, body) => show({ tone: 'success', title, body }),
      error: (title, body) => show({ tone: 'error', title, body }),
      info: (title, body) => show({ tone: 'info', title, body }),
      warning: (title, body) => show({ tone: 'warning', title, body }),
    }),
    [show],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="toast-region" aria-live="polite" aria-relevant="additions">
        {items.map((item) => (
          <div key={item.id} className={`toast toast--${item.tone}`} role={item.tone === 'error' ? 'alert' : 'status'}>
            <Icon name={ICONS[item.tone]} size={18} />
            <div className="grow">
              <div className="toast__title">{item.title}</div>
              {item.body ? <div className="toast__body">{item.body}</div> : null}
              {item.action ? (
                <button
                  type="button"
                  className="btn btn--link btn--sm mt-1"
                  onClick={() => {
                    item.action?.onClick();
                    dismiss(item.id);
                  }}
                >
                  {item.action.label}
                </button>
              ) : null}
            </div>
            <IconButton icon="x" size="sm" label={t('common.dismiss')} onClick={() => dismiss(item.id)} />
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast must be used inside <ToastProvider>');
  return ctx;
}
