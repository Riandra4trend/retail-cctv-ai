/**
 * Stream URL helpers for the add/edit camera flows (CV-FR-01).
 *
 * Credentials typed by the user only live in component state and in the request body sent to
 * the API. They are never logged, and the UI only ever shows them masked.
 */
import { hasAllowedStreamScheme, PROBE_URL_LENGTH } from '@/contracts';

const SCHEME_RE = /^([a-z][a-z0-9+.-]*:\/\/)/i;

export interface StreamUrlParts {
  /** e.g. `rtsp://` */
  scheme: string;
  /** Raw (still percent-encoded) `user:password`, or null when the URL has no credentials. */
  userinfo: string | null;
  /** `host[:port]` */
  host: string;
  /** Path, query and fragment (may be empty). */
  rest: string;
}

/** Splits `scheme://[userinfo@]host[:port][/path][?query][#fragment]`; null when there is no scheme. */
export function splitStreamUrl(url: string): StreamUrlParts | null {
  const trimmed = url.trim();
  const match = SCHEME_RE.exec(trimmed);
  if (!match || !match[1]) return null;
  const scheme = match[1];
  const afterScheme = trimmed.slice(scheme.length);
  const end = afterScheme.search(/[/?#]/);
  const authority = end === -1 ? afterScheme : afterScheme.slice(0, end);
  const rest = end === -1 ? '' : afterScheme.slice(end);
  const at = authority.lastIndexOf('@');
  return {
    scheme,
    userinfo: at === -1 ? null : authority.slice(0, at),
    host: at === -1 ? authority : authority.slice(at + 1),
    rest,
  };
}

/** Percent-encodes a user name or password for the userinfo part of a URL. */
export function encodeUserinfo(value: string): string {
  return encodeURIComponent(value);
}

/**
 * Puts `username[:password]` into a stream URL, replacing any credentials already present.
 * Both parts are URL-encoded. Without a user name the URL is returned unchanged (trimmed).
 */
export function injectCredentials(url: string, username: string, password = ''): string {
  const user = username.trim();
  const trimmed = url.trim();
  if (!user) return trimmed;
  const parts = splitStreamUrl(trimmed);
  if (!parts || !parts.host) return trimmed;
  const credentials = encodeUserinfo(user) + (password ? `:${encodeUserinfo(password)}` : '');
  return `${parts.scheme}${credentials}@${parts.host}${parts.rest}`;
}

/** True when the URL carries `user[:password]@`. */
export function hasCredentials(url: string): boolean {
  return splitStreamUrl(url)?.userinfo != null;
}

/** For display: keeps the user name but replaces the password with `***`. */
export function maskStreamUrl(url: string): string {
  const parts = splitStreamUrl(url);
  if (!parts || parts.userinfo === null) return url.trim();
  const colon = parts.userinfo.indexOf(':');
  const userinfo = colon === -1 ? parts.userinfo : `${parts.userinfo.slice(0, colon)}:***`;
  return `${parts.scheme}${userinfo}@${parts.host}${parts.rest}`;
}

export type StreamUrlIssue = 'required' | 'scheme' | 'too_short' | 'too_long';

/** Client-side check mirroring the backend (allowed schemes, 6–2048 characters). */
export function streamUrlIssue(url: string): StreamUrlIssue | null {
  const trimmed = url.trim();
  if (!trimmed) return 'required';
  if (!hasAllowedStreamScheme(trimmed)) return 'scheme';
  if (trimmed.length < PROBE_URL_LENGTH.min) return 'too_short';
  if (trimmed.length > PROBE_URL_LENGTH.max) return 'too_long';
  return null;
}
