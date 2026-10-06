import { Suspense, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Outlet, useLocation } from 'react-router-dom';
import { SkeletonBlock } from '@/components/ui/Feedback';
import { useEscapeKey } from '@/lib/hooks';
import { ErrorBoundary } from '../ErrorBoundary';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';

export function AppShell() {
  const { t } = useTranslation();
  const location = useLocation();
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => setDrawerOpen(false), [location.pathname]);
  useEscapeKey(drawerOpen, () => {
    setDrawerOpen(false);
    document.querySelector<HTMLButtonElement>('.topbar__menu')?.focus();
  });

  return (
    <div className="shell">
      <a href="#main-content" className="skip-link">
        {t('shell.skipToContent')}
      </a>
      <Sidebar />
      {drawerOpen ? (
        <>
          <div className="drawer-backdrop" onClick={() => setDrawerOpen(false)} aria-hidden="true" />
          <Sidebar variant="drawer" onNavigate={() => setDrawerOpen(false)} />
        </>
      ) : null}
      <div className="main">
        <TopBar onOpenMenu={() => setDrawerOpen(true)} />
        <main id="main-content" className="content" tabIndex={-1}>
          <ErrorBoundary resetKey={location.pathname}>
            <Suspense fallback={<PageFallback />}>
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
    </div>
  );
}

function PageFallback() {
  return (
    <div className="stack">
      <span className="skeleton" style={{ width: 240, height: 28 }} aria-hidden="true" />
      <SkeletonBlock lines={6} />
    </div>
  );
}
