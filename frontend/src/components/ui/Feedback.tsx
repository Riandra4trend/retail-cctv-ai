/** Loading, empty, error and notice states. */
import type { CSSProperties, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { errorMessage, errorTitle, isForbiddenError } from '@/lib/errors';
import { Button } from './Button';
import { Icon, type IconName } from './Icon';

export function Spinner({ size = 'md', label }: { size?: 'md' | 'lg'; label?: string }) {
  return (
    <span role="status" className="row" style={{ color: 'var(--text-muted)' }}>
      <span className={size === 'lg' ? 'spinner spinner--lg' : 'spinner'} aria-hidden="true" />
      {label ? <span>{label}</span> : <span className="sr-only">…</span>}
    </span>
  );
}

export function Skeleton({ width = '100%', height = 14, radius, style, className }: { width?: number | string; height?: number | string; radius?: number; style?: CSSProperties; className?: string }) {
  return <span aria-hidden="true" className={['skeleton', className].filter(Boolean).join(' ')} style={{ width, height, borderRadius: radius, ...style }} />;
}

/** A block of skeleton lines; announces loading to screen readers once. */
export function SkeletonBlock({ lines = 3, height = 14, gap = 10 }: { lines?: number; height?: number; gap?: number }) {
  const { t } = useTranslation();
  return (
    <div aria-busy="true" style={{ display: 'flex', flexDirection: 'column', gap }}>
      <span className="sr-only" role="status">
        {t('common.loading')}
      </span>
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} height={height} width={i === lines - 1 && lines > 1 ? '60%' : '100%'} />
      ))}
    </div>
  );
}

export function SkeletonTable({ rows = 5, columns = 4 }: { rows?: number; columns?: number }) {
  const { t } = useTranslation();
  return (
    <div aria-busy="true" style={{ padding: '12px 16px', display: 'grid', gap: 12 }}>
      <span className="sr-only" role="status">
        {t('common.loading')}
      </span>
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} style={{ display: 'grid', gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, gap: 16 }}>
          {Array.from({ length: columns }, (__, c) => (
            <Skeleton key={c} height={14} width={c === 0 ? '80%' : '60%'} />
          ))}
        </div>
      ))}
    </div>
  );
}

export interface EmptyStateProps {
  icon?: IconName | string;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}

export function EmptyState({ icon = 'info', title, description, action, compact }: EmptyStateProps) {
  return (
    <div className={['state', compact && 'state--compact'].filter(Boolean).join(' ')}>
      <div className="state__icon">
        <Icon name={icon} size={20} />
      </div>
      <div className="state__title">{title}</div>
      {description ? <div className="state__body">{description}</div> : null}
      {action ? <div className="state__actions">{action}</div> : null}
    </div>
  );
}

export interface ErrorStateProps {
  error: unknown;
  onRetry?: () => void;
  title?: ReactNode;
  compact?: boolean;
}

/** Error with the API's message and a retry button; 403 renders a friendly "no access" state. */
export function ErrorState({ error, onRetry, title, compact }: ErrorStateProps) {
  const { t } = useTranslation();
  const forbidden = isForbiddenError(error);
  return (
    <div role="alert" className={['state', forbidden ? 'state--locked' : 'state--error', compact && 'state--compact'].filter(Boolean).join(' ')}>
      <div className="state__icon">
        <Icon name={forbidden ? 'lock' : 'alertCircle'} size={20} />
      </div>
      <div className="state__title">{title ?? errorTitle(error, t)}</div>
      <div className="state__body">{forbidden ? t('errors.forbiddenDetail') : errorMessage(error, t)}</div>
      {onRetry && !forbidden ? (
        <div className="state__actions">
          <Button size="sm" icon="refresh" onClick={onRetry}>
            {t('common.retry')}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

export function LockedState({ title, description, action }: { title: ReactNode; description?: ReactNode; action?: ReactNode }) {
  return (
    <div className="state state--locked">
      <div className="state__icon">
        <Icon name="lock" size={20} />
      </div>
      <div className="state__title">{title}</div>
      {description ? <div className="state__body">{description}</div> : null}
      {action ? <div className="state__actions">{action}</div> : null}
    </div>
  );
}

export type BannerTone = 'info' | 'success' | 'warning' | 'critical' | 'neutral';

const BANNER_ICONS: Record<BannerTone, IconName> = {
  info: 'info',
  success: 'checkCircle',
  warning: 'alert',
  critical: 'alertCircle',
  neutral: 'info',
};

export function Banner({
  tone = 'info',
  title,
  children,
  icon,
  action,
  role,
}: {
  tone?: BannerTone;
  title?: ReactNode;
  children?: ReactNode;
  icon?: IconName | string;
  action?: ReactNode;
  role?: 'alert' | 'status';
}) {
  return (
    <div className={`banner banner--${tone}`} role={role}>
      <Icon name={icon ?? BANNER_ICONS[tone]} size={16} />
      <div className="grow">
        {title ? <div className="banner__title">{title}</div> : null}
        {children ? <div className="banner__body">{children}</div> : null}
      </div>
      {action}
    </div>
  );
}

/** Inline error for mutations (forms, dialogs). */
export function InlineError({ error }: { error: unknown }) {
  const { t } = useTranslation();
  if (!error) return null;
  return (
    <Banner tone="critical" title={errorTitle(error, t)} role="alert">
      {errorMessage(error, t)}
    </Banner>
  );
}

interface QueryLike<T> {
  data: T | undefined;
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => unknown;
}

export interface QueryStateProps<T> {
  query: QueryLike<T>;
  /** Rendered while loading (defaults to skeleton lines). */
  loading?: ReactNode;
  /** Return true when `data` is empty to render `empty`. */
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  compact?: boolean;
  children: (data: T) => ReactNode;
}

/** Standard loading / error (with retry) / empty / data rendering for a query. */
export function QueryState<T>({ query, loading, isEmpty, empty, compact, children }: QueryStateProps<T>) {
  if (query.isLoading) return <>{loading ?? <SkeletonBlock lines={4} />}</>;
  if (query.isError && query.data === undefined) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} compact={compact} />;
  }
  if (query.data === undefined) return <>{loading ?? <SkeletonBlock lines={4} />}</>;
  if (isEmpty?.(query.data) && empty) return <>{empty}</>;
  return <>{children(query.data)}</>;
}
