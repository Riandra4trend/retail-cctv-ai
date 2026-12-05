/**
 * Camera sources offered by the "Add camera" flow (CV-FR-01) and the stream URLs they produce:
 * RTSP paths of common CCTV / NVR brands, Android/iPhone camera apps that serve video over HTTP
 * on the Wi-Fi, phones that push to the store's media server (MediaMTX) and video files on the
 * edge box. All of them end up as one stream URL that the edge agent opens with FFmpeg.
 *
 * Credentials are only added through `injectCredentials` (URL-encoded); the UI shows them with
 * `maskStreamUrl`.
 */
import { injectCredentials } from './streamUrl';

export type StreamQuality = 'main' | 'sub';

export type CctvBrand = 'hikvision' | 'dahua' | 'uniview' | 'reolink' | 'tapo' | 'ezviz';

export interface CctvPreset {
  id: CctvBrand;
  /** Brand names as printed on the devices (not translated). */
  label: string;
  defaultPort: number;
  /** User name the devices ship with ('' when there is none, e.g. a Tapo camera account). */
  defaultUsername: string;
  /** The path contains an NVR/DVR channel number. */
  hasChannel: boolean;
  /** Path (and query) for a 1-based channel and the main or sub stream. */
  path: (channel: number, stream: StreamQuality) => string;
}

const twoDigits = (n: number) => String(n).padStart(2, '0');

export const CCTV_PRESETS: readonly CctvPreset[] = [
  // Channel 1 main = 101, sub = 102; NVR channel 12 main = 1201. HiLook is Hikvision's own brand.
  {
    id: 'hikvision',
    label: 'Hikvision / HiLook',
    defaultPort: 554,
    defaultUsername: 'admin',
    hasChannel: true,
    path: (ch, s) => `/Streaming/Channels/${ch}0${s === 'main' ? 1 : 2}`,
  },
  // Also Amcrest, IMOU and other Dahua OEMs.
  {
    id: 'dahua',
    label: 'Dahua / Amcrest / IMOU',
    defaultPort: 554,
    defaultUsername: 'admin',
    hasChannel: true,
    path: (ch, s) => `/cam/realmonitor?channel=${ch}&subtype=${s === 'main' ? 0 : 1}`,
  },
  {
    id: 'uniview',
    label: 'Uniview (UNV)',
    defaultPort: 554,
    defaultUsername: 'admin',
    hasChannel: true,
    path: (ch, s) => `/unicast/c${ch}/s${s === 'main' ? 0 : 1}/live`,
  },
  // Channel as two digits: h264Preview_01_main, NVR channel 12 = h264Preview_12_sub.
  {
    id: 'reolink',
    label: 'Reolink',
    defaultPort: 554,
    defaultUsername: 'admin',
    hasChannel: true,
    path: (ch, s) => `/h264Preview_${twoDigits(ch)}_${s}`,
  },
  // Single cameras: stream1 = HD main, stream2 = SD sub.
  {
    id: 'tapo',
    label: 'TP-Link Tapo / VIGI',
    defaultPort: 554,
    defaultUsername: '',
    hasChannel: false,
    path: (_ch, s) => `/stream${s === 'main' ? 1 : 2}`,
  },
  // Hikvision-based firmware (legacy Hikvision URL form).
  {
    id: 'ezviz',
    label: 'EZVIZ',
    defaultPort: 554,
    defaultUsername: 'admin',
    hasChannel: true,
    path: (ch, s) => `/h264/ch${ch}/${s}/av_stream`,
  },
];

export function cctvPreset(id: CctvBrand): CctvPreset {
  return CCTV_PRESETS.find((p) => p.id === id) ?? CCTV_PRESETS[0]!;
}

export const PORT_RANGE = { min: 1, max: 65535 } as const;
export const CHANNEL_RANGE = { min: 1, max: 256 } as const;

const HOSTNAME_RE = /^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$/;
const IPV6_RE = /^\[[0-9A-Fa-f:.]+\]$/;

export type HostIssue = 'required' | 'invalid';

/** A bare host: IPv4, host name or bracketed IPv6, without scheme, credentials, port or path. */
export function hostIssue(host: string): HostIssue | null {
  const value = host.trim();
  if (!value) return 'required';
  return HOSTNAME_RE.test(value) || IPV6_RE.test(value) ? null : 'invalid';
}

function parseIntInRange(value: string, range: { min: number; max: number }): number | null {
  const trimmed = value.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const n = Number(trimmed);
  return n >= range.min && n <= range.max ? n : null;
}

export const parsePort = (value: string) => parseIntInRange(value, PORT_RANGE);
export const parseChannel = (value: string) => parseIntInRange(value, CHANNEL_RANGE);

export interface CctvForm {
  brand: CctvBrand;
  host: string;
  port: string;
  username: string;
  password: string;
  /** Ignored for brands without channels. */
  channel: string;
  stream: StreamQuality;
}

/** `rtsp://user:pass@host:port/<brand path>`, or '' while the host, port or channel is invalid. */
export function buildCctvUrl(form: CctvForm): string {
  const preset = cctvPreset(form.brand);
  const port = parsePort(form.port);
  const channel = preset.hasChannel ? parseChannel(form.channel) : 1;
  if (hostIssue(form.host) || port === null || channel === null) return '';
  const url = `rtsp://${form.host.trim()}:${port}${preset.path(channel, form.stream)}`;
  return injectCredentials(url, form.username, form.password);
}

// ------------------------------------------------------------------------- phone camera apps
export type PhoneApp = 'ipwebcam' | 'droidcam';

export interface PhoneAppPreset {
  id: PhoneApp;
  label: string;
  defaultPort: number;
  /** MJPEG over HTTP. */
  path: string;
  /** The app can require a login (HTTP basic auth). */
  supportsLogin: boolean;
}

export const PHONE_APPS: Record<PhoneApp, PhoneAppPreset> = {
  ipwebcam: { id: 'ipwebcam', label: 'IP Webcam', defaultPort: 8080, path: '/video', supportsLogin: true },
  droidcam: { id: 'droidcam', label: 'DroidCam', defaultPort: 4747, path: '/video', supportsLogin: false },
};

export interface PhoneAppForm {
  app: PhoneApp;
  host: string;
  port: string;
  username: string;
  password: string;
}

/** `http://[user:pass@]PHONE_IP:port/video`, or '' while the IP or port is invalid. */
export function buildPhoneAppUrl(form: PhoneAppForm): string {
  const app = PHONE_APPS[form.app];
  const port = parsePort(form.port);
  if (hostIssue(form.host) || port === null) return '';
  const url = `http://${form.host.trim()}:${port}${app.path}`;
  return app.supportsLogin ? injectCredentials(url, form.username, form.password) : url;
}

// ------------------------------------------------------------------- media server (MediaMTX)
export const MEDIA_SERVER = {
  rtspPort: 8554,
  rtmpPort: 1935,
  /** Compose service name: what the edge containers use to reach MediaMTX. */
  edgeHost: 'mediamtx',
} as const;

export const MEDIA_PATH_MAX = 64;
const MEDIA_PATH_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;
const DEFAULT_MEDIA_PATH = 'phone-cam';

/** Stream name derived from the camera name: `CAM-02 Bar & Antrean` -> `cam-02-bar-antrean`. */
export function mediaPathFromName(name: string): string {
  const slug = name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, MEDIA_PATH_MAX)
    .replace(/-+$/, '');
  return slug || DEFAULT_MEDIA_PATH;
}

export function mediaPathIssue(path: string): 'required' | 'invalid' | null {
  const value = path.trim();
  if (!value) return 'required';
  return value.length <= MEDIA_PATH_MAX && MEDIA_PATH_RE.test(value) ? null : 'invalid';
}

export function isLoopbackHost(host: string): boolean {
  const h = host.trim().toLowerCase();
  return h === 'localhost' || h.endsWith('.localhost') || /^127\./.test(h) || h === '::1' || h === '[::1]';
}

export interface MediaServerUrls {
  /** What the phone app publishes to. */
  rtspPublish: string;
  rtmpPublish: string;
  /** For apps that ask for an RTMP server and a stream key separately. */
  rtmpServer: string;
  streamKey: string;
  /** The camera's stream URL: what the edge agent reads. */
  edgeUrl: string;
}

/** Publish and read URLs of one MediaMTX path, or null while a host or the path is invalid. */
export function mediaServerUrls({ publishHost, edgeHost, path }: { publishHost: string; edgeHost: string; path: string }): MediaServerUrls | null {
  if (hostIssue(publishHost) || hostIssue(edgeHost) || mediaPathIssue(path)) return null;
  const pub = publishHost.trim();
  const key = path.trim();
  return {
    rtspPublish: `rtsp://${pub}:${MEDIA_SERVER.rtspPort}/${key}`,
    rtmpPublish: `rtmp://${pub}:${MEDIA_SERVER.rtmpPort}/${key}`,
    rtmpServer: `rtmp://${pub}:${MEDIA_SERVER.rtmpPort}`,
    streamKey: key,
    edgeUrl: `rtsp://${edgeHost.trim()}:${MEDIA_SERVER.rtspPort}/${key}`,
  };
}

// --------------------------------------------------------------------------------- video files
/** Folder of the edge container where the demo mounts the repository's `./data` folder. */
export const EDGE_MEDIA_DIR = '/media';

/** A file name in the media folder (`sample.mp4`, `tests/day1.mp4`) or an absolute path on the edge box. */
export function fileNameIssue(name: string): 'required' | 'invalid' | null {
  const value = name.trim().replace(/\\/g, '/');
  if (!value) return 'required';
  const segments = value.split('/').filter(Boolean);
  if (segments.length === 0 || segments.some((s) => s === '.' || s === '..') || value.endsWith('/')) return 'invalid';
  return null;
}

/** `file:///media/<name>` (each path segment percent-encoded), or '' while the name is invalid. */
export function buildFileUrl(name: string): string {
  if (fileNameIssue(name)) return '';
  const value = name.trim().replace(/\\/g, '/');
  const absolute = value.startsWith('/');
  const segments = value.split('/').filter(Boolean).map(encodeURIComponent);
  const path = absolute ? `/${segments.join('/')}` : `${EDGE_MEDIA_DIR}/${segments.join('/')}`;
  return `file://${path}`;
}
