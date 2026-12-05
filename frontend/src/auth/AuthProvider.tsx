/**
 * Authentication (docs/api.md §2).
 *
 * `GET /auth/config` decides the mode:
 * - `oidc`: Keycloak Authorization Code + PKCE through oidc-client-ts, automatic silent renew;
 *   on a 401 we try a silent renew once and otherwise redirect to sign-in.
 * - `dev`:  a development login page (`POST /auth/dev-login`); the token lives in
 *   sessionStorage and an expired token returns the user to that page.
 */
import { useQueryClient } from '@tanstack/react-query';
import type { User, UserManager } from 'oidc-client-ts';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { devLogin as apiDevLogin, getAuthConfig } from '@/api/auth';
import { setAuthBridge } from '@/api/client';
import type { AuthConfig } from '@/api/types';
import { logger } from '@/lib/logger';
import { readStorage, STORAGE_KEYS, writeStorage } from '@/lib/storage';
import { OIDC_CALLBACK_PATH } from './oidcPaths';

/** Logs an auth step that failed and returns `fallback`, so failures that are handled are still visible. */
function logAuthFailure<T>(event: string, fallback: T): (error: unknown) => T {
  return (error: unknown) => {
    logger.warn(event, { error });
    return fallback;
  };
}

export type AuthStatus = 'loading' | 'config_error' | 'dev_login' | 'redirecting' | 'callback_error' | 'authenticated';

interface AuthContextValue {
  status: AuthStatus;
  mode: AuthConfig['mode'] | null;
  error: unknown;
  /** Dev mode: the previous session expired (shown on the login page). */
  sessionExpired: boolean;
  devLogin: (email: string) => Promise<void>;
  login: () => void;
  logout: () => Promise<void>;
  retry: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

let currentToken: string | null = null;

// Module-level caches so React StrictMode's double effects never create two UserManagers
// (two silent-renew timers) or consume the one-time OIDC callback state twice.
let cachedManager: { key: string; um: UserManager } | null = null;
let callbackPromise: Promise<User> | null = null;

/** Loads oidc-client-ts on demand (dev mode never downloads it). */
async function getUserManager(config: AuthConfig): Promise<UserManager> {
  const key = `${config.issuer ?? ''}|${config.client_id ?? ''}`;
  if (!cachedManager || cachedManager.key !== key) {
    const { createUserManager } = await import('./oidc');
    cachedManager = { key, um: createUserManager(config) };
  }
  return cachedManager.um;
}

function handleCallbackOnce(um: UserManager): Promise<User> {
  if (!callbackPromise) callbackPromise = um.signinRedirectCallback();
  return callbackPromise;
}

function readDevToken(): string | null {
  const token = readStorage(STORAGE_KEYS.devToken, 'session');
  const exp = Number(readStorage(STORAGE_KEYS.devTokenExpiresAt, 'session') ?? '0');
  if (!token) return null;
  if (exp && Date.now() > exp - 5_000) {
    writeStorage(STORAGE_KEYS.devToken, null, 'session');
    writeStorage(STORAGE_KEYS.devTokenExpiresAt, null, 'session');
    return null;
  }
  return token;
}

function returnPath(): string {
  const { pathname, search, hash } = window.location;
  return pathname.startsWith('/auth/') ? '/' : `${pathname}${search}${hash}`;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [mode, setMode] = useState<AuthConfig['mode'] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const umRef = useRef<UserManager | null>(null);
  const modeRef = useRef<AuthConfig['mode'] | null>(null);
  const renewRef = useRef<Promise<string | null> | null>(null);
  const redirectingRef = useRef(false);
  // useNavigate() changes identity on every location change in a non-data router; keep it in a
  // ref so navigation never re-runs the bootstrap effect.
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;

  const applyUser = useCallback((user: User | null) => {
    currentToken = user && !user.expired ? user.access_token : null;
  }, []);

  const redirectToLogin = useCallback(() => {
    const um = umRef.current;
    if (!um || redirectingRef.current) return;
    redirectingRef.current = true;
    setStatus('redirecting');
    void um.signinRedirect({ state: { returnTo: returnPath() } }).catch((e: unknown) => {
      logger.error('auth_redirect_failed', { error: e });
      redirectingRef.current = false;
      setError(e);
      setStatus('config_error');
    });
  }, []);

  const endDevSession = useCallback(
    (expired: boolean) => {
      currentToken = null;
      writeStorage(STORAGE_KEYS.devToken, null, 'session');
      writeStorage(STORAGE_KEYS.devTokenExpiresAt, null, 'session');
      qc.clear();
      setSessionExpired(expired);
      setStatus('dev_login');
    },
    [qc],
  );

  // Bridge used by the HTTP client and the WebSockets.
  useEffect(() => {
    setAuthBridge({
      getAccessToken: () => currentToken,
      refresh: async () => {
        if (modeRef.current !== 'oidc' || !umRef.current) return null;
        if (!renewRef.current) {
          renewRef.current = umRef.current
            .signinSilent()
            .then((user) => {
              applyUser(user);
              return currentToken;
            })
            .catch(logAuthFailure('auth_silent_renew_failed', null))
            .finally(() => {
              renewRef.current = null;
            });
        }
        return renewRef.current;
      },
      onUnauthorized: () => {
        if (modeRef.current === 'oidc') redirectToLogin();
        else if (modeRef.current === 'dev') endDevSession(true);
      },
    });
    return () => setAuthBridge(null);
  }, [applyUser, redirectToLogin, endDevSession]);

  // Bootstrap.
  useEffect(() => {
    let cancelled = false;
    let removeListeners: (() => void) | null = null;
    setStatus('loading');
    setError(null);

    (async () => {
      let config: AuthConfig;
      try {
        config = await getAuthConfig();
      } catch (e) {
        if (!cancelled) {
          setError(e);
          setStatus('config_error');
        }
        return;
      }
      if (cancelled) return;
      modeRef.current = config.mode;
      setMode(config.mode);

      if (config.mode === 'dev') {
        const token = readDevToken();
        currentToken = token;
        setStatus(token ? 'authenticated' : 'dev_login');
        return;
      }

      let um: UserManager;
      try {
        um = await getUserManager(config);
      } catch (e) {
        logger.error('auth_oidc_setup_failed', { error: e });
        if (!cancelled) {
          setError(e);
          setStatus('config_error');
        }
        return;
      }
      if (cancelled) return;
      umRef.current = um;
      const onLoaded = (user: User) => applyUser(user);
      const onUnloaded = () => applyUser(null);
      const onExpired = () => {
        void um.signinSilent().then(applyUser).catch((e: unknown) => {
          logger.warn('auth_silent_renew_failed', { error: e });
          applyUser(null);
        });
      };
      um.events.addUserLoaded(onLoaded);
      um.events.addUserUnloaded(onUnloaded);
      um.events.addAccessTokenExpired(onExpired);
      removeListeners = () => {
        um.events.removeUserLoaded(onLoaded);
        um.events.removeUserUnloaded(onUnloaded);
        um.events.removeAccessTokenExpired(onExpired);
      };

      if (window.location.pathname === OIDC_CALLBACK_PATH) {
        try {
          const user = await handleCallbackOnce(um);
          if (cancelled) return;
          applyUser(user);
          const state = user.state as { returnTo?: string } | undefined;
          const target = state?.returnTo && state.returnTo.startsWith('/') ? state.returnTo : '/';
          setStatus('authenticated');
          navigateRef.current(target, { replace: true });
        } catch (e) {
          logger.warn('auth_callback_failed', { error: e });
          if (!cancelled) {
            setError(e);
            setStatus('callback_error');
          }
        }
        return;
      }

      const user = await um.getUser().catch(logAuthFailure('auth_user_load_failed', null));
      if (cancelled) return;
      if (user && !user.expired) {
        applyUser(user);
        setStatus('authenticated');
        return;
      }
      if (user?.refresh_token) {
        const renewed = await um.signinSilent().catch(logAuthFailure('auth_silent_renew_failed', null));
        if (cancelled) return;
        if (renewed && !renewed.expired) {
          applyUser(renewed);
          setStatus('authenticated');
          return;
        }
      }
      redirectToLogin();
    })();

    return () => {
      cancelled = true;
      removeListeners?.();
    };
    // `attempt` re-runs the bootstrap after a configuration error.
  }, [attempt, applyUser, redirectToLogin]);

  const devLogin = useCallback(async (email: string) => {
    const res = await apiDevLogin(email.trim());
    currentToken = res.access_token;
    writeStorage(STORAGE_KEYS.devToken, res.access_token, 'session');
    writeStorage(STORAGE_KEYS.devTokenExpiresAt, String(Date.now() + res.expires_in * 1000), 'session');
    setSessionExpired(false);
    setStatus('authenticated');
  }, []);

  const logout = useCallback(async () => {
    if (modeRef.current === 'oidc' && umRef.current) {
      setStatus('redirecting');
      currentToken = null;
      qc.clear();
      try {
        await umRef.current.signoutRedirect();
      } catch (e) {
        logger.warn('auth_signout_redirect_failed', { error: e });
        await umRef.current.removeUser().catch(logAuthFailure('auth_user_remove_failed', undefined));
        window.location.assign('/');
      }
      return;
    }
    endDevSession(false);
  }, [qc, endDevSession]);

  const login = useCallback(() => {
    redirectingRef.current = false;
    redirectToLogin();
  }, [redirectToLogin]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  const value = useMemo<AuthContextValue>(
    () => ({ status, mode, error, sessionExpired, devLogin, login, logout, retry }),
    [status, mode, error, sessionExpired, devLogin, login, logout, retry],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}
