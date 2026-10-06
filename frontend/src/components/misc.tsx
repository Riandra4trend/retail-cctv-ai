/** Small shared widgets: copy button, load-more, info tooltip, timezone note, audit notice. */
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from './ui/Button';
import { Icon } from './ui/Icon';

export function CopyButton({ text, label, size = 'sm' }: { text: string; label?: string; size?: 'sm' | 'md' }) {
  const { t } = useTranslation();
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState('copied');
    } catch {
      setState('failed');
    }
    window.setTimeout(() => setState('idle'), 2000);
  };
  return (
    <>
      <Button size={size} icon={state === 'copied' ? 'check' : 'copy'} onClick={() => void copy()}>
        {state === 'copied' ? t('common.copied') : (label ?? t('common.copy'))}
      </Button>
      <span className="sr-only" role="status" aria-live="polite">
        {state === 'copied' ? t('common.copied') : state === 'failed' ? t('common.copyFailed') : ''}
      </span>
      {state === 'failed' ? <span className="text-xs muted">{t('common.copyFailed')}</span> : null}
    </>
  );
}

export function LoadMore({
  hasMore,
  loading,
  onLoadMore,
  count,
}: {
  hasMore: boolean;
  loading: boolean;
  onLoadMore: () => void;
  count?: number;
}) {
  const { t } = useTranslation();
  return (
    <div className="load-more">
      {hasMore ? (
        <Button onClick={onLoadMore} loading={loading} icon="chevronDown">
          {t('common.loadMore')}
        </Button>
      ) : (
        <span className="text-xs faint">{count !== undefined ? `${t('pagination.showing', { count })} · ${t('pagination.end')}` : t('pagination.end')}</span>
      )}
    </div>
  );
}

/** (i) button that shows an explanatory tooltip on hover/focus. */
export function InfoTip({ children, label }: { children: ReactNode; label?: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <span className="tooltip-host" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      <button
        type="button"
        className="btn btn--ghost btn--icon btn--sm"
        aria-label={label ?? t('common.details')}
        aria-describedby={open ? id : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={() => setOpen((o) => !o)}
        style={{ width: 22, minHeight: 22, height: 22 }}
      >
        <Icon name="info" size={14} />
      </button>
      {open ? (
        <span
          id={id}
          role="tooltip"
          className="chart-tooltip"
          style={{ position: 'absolute', zIndex: 40, top: 'calc(100% + 4px)', left: 0, width: 280, fontWeight: 400, whiteSpace: 'normal', lineHeight: 1.45 }}
        >
          {children}
        </span>
      ) : null}
    </span>
  );
}

export function TimezoneNote({ timeZone }: { timeZone: string }) {
  const { t } = useTranslation();
  return (
    <span className="text-xs muted row gap-1">
      <Icon name="globe" size={13} />
      {t('common.timesInZone', { tz: timeZone })}
    </span>
  );
}

export function AuditNotice({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <span className="text-xs muted row gap-1">
      <Icon name="shield" size={13} />
      {children ?? t('common.auditedNotice')}
    </span>
  );
}
