/** Keycloak (OIDC Authorization Code + PKCE) via oidc-client-ts. */
import { UserManager, WebStorageStateStore } from 'oidc-client-ts';
import type { AuthConfig } from '@/api/types';
import { OIDC_CALLBACK_PATH, OIDC_SILENT_CALLBACK_PATH } from './oidcPaths';

export { OIDC_CALLBACK_PATH, OIDC_SILENT_CALLBACK_PATH };

export function createUserManager(config: AuthConfig): UserManager {
  if (!config.issuer || !config.client_id) {
    throw new Error('OIDC configuration is missing issuer or client_id');
  }
  const origin = window.location.origin;
  return new UserManager({
    authority: config.issuer,
    client_id: config.client_id,
    redirect_uri: `${origin}${OIDC_CALLBACK_PATH}`,
    silent_redirect_uri: `${origin}${OIDC_SILENT_CALLBACK_PATH}`,
    post_logout_redirect_uri: origin,
    response_type: 'code',
    scope: 'openid profile email',
    automaticSilentRenew: true,
    // Tokens live for the browser tab only.
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
}

/**
 * Runs inside the hidden iframe used for silent renew (when no refresh token is available)
 * and posts the result to the parent window. No app UI is rendered on that page.
 */
export async function completeSilentCallback(): Promise<void> {
  const um = new UserManager({
    authority: window.location.origin,
    client_id: 'silent-callback',
    redirect_uri: window.location.href,
  });
  await um.signinSilentCallback();
}
