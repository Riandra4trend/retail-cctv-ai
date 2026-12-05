import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BrowserRouter } from 'react-router-dom';
import { AuthProvider, useAuth } from '@/auth/AuthProvider';
import { DevLoginPage } from '@/auth/DevLoginPage';
import { MeProvider, useMeQuery } from '@/auth/MeProvider';
import { hasAnyPermission } from '@/auth/permissions';
import { Button } from '@/components/ui/Button';
import { ErrorState } from '@/components/ui/Feedback';
import { ToastProvider } from '@/components/ui/Toast';
import { isServiceUnavailableError } from '@/lib/errors';
import { RealtimeProvider } from '@/realtime/RealtimeProvider';
import { ServiceUnavailableNotice } from './pages/ServiceUnavailableNotice';
import { AuthErrorScreen, FullScreenMessage, LoadingScreen, NoAccessPage, RedirectingScreen } from './pages/SystemPages';
import { createQueryClient } from './queryClient';
import { AppRoutes } from './routes';
import { StoreProvider } from './StoreProvider';
import { ThemeProvider } from './theme';

export function App({ queryClient }: { queryClient?: QueryClient }) {
  const [client] = useState(() => queryClient ?? createQueryClient());
  return (
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <BrowserRouter>
          <ToastProvider>
            <AuthProvider>
              <AuthGate />
            </AuthProvider>
          </ToastProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

function AuthGate() {
  const { status } = useAuth();
  switch (status) {
    case 'loading':
      return <LoadingScreen />;
    case 'config_error':
      return <AuthErrorScreen kind="config" />;
    case 'callback_error':
      return <AuthErrorScreen kind="callback" />;
    case 'redirecting':
      return <RedirectingScreen />;
    case 'dev_login':
      return <DevLoginPage />;
    case 'authenticated':
      return <AuthenticatedApp />;
    default:
      return null;
  }
}

function AuthenticatedApp() {
  const { t } = useTranslation();
  const { logout } = useAuth();
  const meQuery = useMeQuery(true);

  if (meQuery.isLoading) return <LoadingScreen />;
  if (!meQuery.data) {
    const logoutButton = (
      <Button variant="ghost" icon="logout" onClick={() => void logout()}>
        {t('shell.logout')}
      </Button>
    );
    if (isServiceUnavailableError(meQuery.error)) {
      return (
        <FullScreenMessage>
          <ServiceUnavailableNotice error={meQuery.error} onRetry={() => void meQuery.refetch()} action={logoutButton} />
        </FullScreenMessage>
      );
    }
    return (
      <FullScreenMessage>
        <ErrorState error={meQuery.error} title={t('auth.meError')} onRetry={() => void meQuery.refetch()} />
        <div className="row" style={{ justifyContent: 'center' }}>
          {logoutButton}
        </div>
      </FullScreenMessage>
    );
  }
  const me = meQuery.data;
  if (!hasAnyPermission(me)) return <NoAccessPage email={me.user.email} />;

  return (
    <MeProvider me={me}>
      <StoreProvider>
        <RealtimeProvider>
          <AppRoutes />
        </RealtimeProvider>
      </StoreProvider>
    </MeProvider>
  );
}
