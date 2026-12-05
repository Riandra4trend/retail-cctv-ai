import { Component, type ErrorInfo, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { logger } from '@/lib/logger';

interface Props {
  children: ReactNode;
  /** Changing this value clears the error (e.g. the route path). */
  resetKey?: unknown;
}

interface State {
  error: Error | null;
}

/** Catches render errors so one broken page never takes the whole app down. */
export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    // Details go to the log for developers; users see a friendly message.
    logger.error('page_crashed', { path: window.location.pathname, error, component_stack: info.componentStack ?? null });
  }

  override componentDidUpdate(prev: Props): void {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  override render(): ReactNode {
    if (this.state.error) return <CrashMessage error={this.state.error} onRetry={() => this.setState({ error: null })} />;
    return this.props.children;
  }
}

function CrashMessage({ error, onRetry }: { error: Error; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="state state--error" role="alert">
      <div className="state__icon">
        <Icon name="alertCircle" size={20} />
      </div>
      <div className="state__title">{t('errors.pageCrashed')}</div>
      <div className="state__body">
        {t('errors.pageCrashedBody')}
        {import.meta.env.DEV ? <div className="text-xs faint mt-1 mono">{error.message}</div> : null}
      </div>
      <div className="state__actions">
        <Button size="sm" icon="refresh" onClick={onRetry}>
          {t('common.retry')}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => window.location.reload()}>
          {t('errors.reload')}
        </Button>
      </div>
    </div>
  );
}
