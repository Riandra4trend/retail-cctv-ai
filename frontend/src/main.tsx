import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './i18n';
import './styles/index.css';
import { App } from './app/App';
import { OIDC_SILENT_CALLBACK_PATH } from './auth/oidcPaths';

if (window.location.pathname === OIDC_SILENT_CALLBACK_PATH) {
  // Hidden iframe used by oidc-client-ts for silent renew: hand the result to the parent.
  void import('./auth/oidc').then(({ completeSilentCallback }) => completeSilentCallback());
} else {
  const container = document.getElementById('root');
  if (!container) throw new Error('#root element missing');
  createRoot(container).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
