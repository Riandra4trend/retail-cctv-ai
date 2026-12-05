/** Full-screen auth states, "no access", 403 and 404 pages. */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useAuth } from '@/auth/AuthProvider';
import { buttonClass, Button } from '@/components/ui/Button';
import { ErrorState, LockedState, Spinner } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { isServiceUnavailableError } from '@/lib/errors';
import { ServiceUnavailableNotice } from './ServiceUnavailableNotice';

export function FullScreenMessage({ children }: { children: ReactNode }) {
  return (
    <div className="auth-page">
      <main className="auth-card">
        <div className="card">
          <div className="card__body" style={{ padding: 28 }}>
            {children}
          </div>
        </div>
      </main>
    </div>
  );
}

export function LoadingScreen({ label }: { label?: string }) {
  const { t } = useTranslation();
  return (
    <div className="fullscreen-center">
      <Spinner size="lg" label={label ?? t('common.loading')} />
    </div>
  );
}

export function RedirectingScreen() {
  const { t } = useTranslation();
  const { login } = useAuth();
  return (
    <FullScreenMessage>
      <div className="stack" style={{ alignItems: 'center', textAlign: 'center' }}>
        <Spinner size="lg" label={t('auth.redirecting')} />
        <Button variant="link" onClick={login}>
          {t('auth.continueToSignIn')}
        </Button>
      </div>
    </FullScreenMessage>
  );
}

export function AuthErrorScreen({ kind }: { kind: 'config' | 'callback' }) {
  const { t } = useTranslation();
  const { error, retry, login, mode } = useAuth();
  if (kind === 'config' && isServiceUnavailableError(error)) {
    return (
      <FullScreenMessage>
        <ServiceUnavailableNotice error={error} onRetry={retry} />
      </FullScreenMessage>
    );
  }
  return (
    <FullScreenMessage>
      <ErrorState error={error} title={kind === 'config' ? t('auth.configError') : t('auth.callbackError')} onRetry={kind === 'config' ? retry : undefined} />
      {kind === 'callback' && mode === 'oidc' ? (
        <div className="row" style={{ justifyContent: 'center' }}>
          <Button variant="primary" onClick={login}>
            {t('auth.signInAgain')}
          </Button>
        </div>
      ) : null}
    </FullScreenMessage>
  );
}

export function NoAccessPage({ email }: { email: string }) {
  const { t } = useTranslation();
  const { logout } = useAuth();
  return (
    <FullScreenMessage>
      <LockedState
        title={t('auth.noAccessTitle')}
        description={
          <>
            <p>{t('auth.noAccessBody')}</p>
            <p className="mt-2 faint">{t('auth.signedInAs', { email })}</p>
          </>
        }
        action={
          <Button icon="logout" onClick={() => void logout()}>
            {t('shell.logout')}
          </Button>
        }
      />
    </FullScreenMessage>
  );
}

export function ForbiddenPage() {
  const { t } = useTranslation();
  return (
    <LockedState
      title={t('errors.codes.forbidden')}
      description={t('errors.forbiddenDetail')}
      action={
        <Link to="/" className={buttonClass('secondary', 'sm')}>
          <Icon name="dashboard" size={15} />
          {t('errors.goHome')}
        </Link>
      }
    />
  );
}

export function NotFoundPage() {
  const { t } = useTranslation();
  return (
    <div className="state">
      <div className="state__icon">
        <Icon name="search" size={20} />
      </div>
      <div className="state__title">{t('errors.notFoundTitle')}</div>
      <div className="state__body">{t('errors.notFoundBody')}</div>
      <div className="state__actions">
        <Link to="/" className={buttonClass('secondary', 'sm')}>
          {t('errors.goHome')}
        </Link>
      </div>
    </div>
  );
}
