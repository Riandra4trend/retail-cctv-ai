/** localStorage / sessionStorage access that never throws (private mode, disabled storage). */

export const STORAGE_KEYS = {
  theme: 'cctv.theme',
  lang: 'cctv.lang',
  storeId: 'cctv.storeId',
  devToken: 'cctv.devToken',
  devTokenExpiresAt: 'cctv.devTokenExpiresAt',
  sidebarCollapsed: 'cctv.sidebarCollapsed',
  liveLayout: 'cctv.liveLayout',
  liveOverlays: 'cctv.liveOverlays',
  oidcReturnTo: 'cctv.oidcReturnTo',
  /** Prefix: `cctv.chat.<storeId>` (session storage). */
  chatPrefix: 'cctv.chat',
} as const;

function getStorage(kind: 'local' | 'session'): Storage | null {
  try {
    return kind === 'local' ? window.localStorage : window.sessionStorage;
  } catch {
    return null;
  }
}

export function readStorage(key: string, kind: 'local' | 'session' = 'local'): string | null {
  try {
    return getStorage(kind)?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

export function writeStorage(key: string, value: string | null, kind: 'local' | 'session' = 'local'): void {
  try {
    const s = getStorage(kind);
    if (!s) return;
    if (value === null) s.removeItem(key);
    else s.setItem(key, value);
  } catch {
    /* quota exceeded or storage disabled */
  }
}

export function readJson<T>(key: string, fallback: T, kind: 'local' | 'session' = 'local'): T {
  const raw = readStorage(key, kind);
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeJson(key: string, value: unknown, kind: 'local' | 'session' = 'local'): void {
  writeStorage(key, JSON.stringify(value), kind);
}
