/** One live camera tile: its own WebSocket, a canvas with zone/person overlays and a status bar. */
import { useCallback, useEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useZones } from '@/api/zones';
import type { Camera } from '@/api/types';
import { useLanguage } from '@/app/language';
import { DateTime } from '@/components/DateTime';
import { IconButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { ACTIVITY_STATES, PERSON_ROLES, type ActivityState, type PersonRole } from '@/contracts';
import { formatNumber, NOT_SET } from '@/lib/format';
import { useElementSize, useNow } from '@/lib/hooks';
import { toIntlLocale } from '@/lib/time';
import { LiveCanvasRenderer, type OverlayText } from './draw';
import type { LiveFrame } from './LiveStreamController';
import type { LiveStreamSnapshot, OverlayToggles, StreamProfile } from './liveStream';
import { useLiveStream } from './useLiveStream';

type Tone = 'live' | 'warn' | 'bad' | 'idle';

function phaseView(status: LiveStreamSnapshot, now: number, t: (k: string, o?: Record<string, unknown>) => string): { label: string; tone: Tone; icon: string } {
  switch (status.phase) {
    case 'live':
      return { label: t('live.status.live'), tone: 'live', icon: 'live' };
    case 'stalled':
      return { label: t('live.status.stalled'), tone: 'warn', icon: 'pause' };
    case 'connecting':
      return { label: t('live.status.connecting'), tone: 'idle', icon: 'refresh' };
    case 'paused':
      return { label: t('live.status.paused'), tone: 'idle', icon: 'pause' };
    case 'edge_offline':
      return { label: t('live.status.edgeOffline'), tone: 'bad', icon: 'wifiOff' };
    case 'camera_offline':
      return { label: t('live.status.cameraOffline'), tone: 'bad', icon: 'camera' };
    case 'error':
      return { label: t('live.status.error'), tone: 'bad', icon: 'alertCircle' };
    case 'reconnecting': {
      const seconds = status.retryAt ? Math.max(0, Math.ceil((status.retryAt - now) / 1000)) : 0;
      return { label: t('live.status.reconnecting', { seconds }), tone: 'warn', icon: 'refresh' };
    }
    case 'failed':
      return {
        label: status.failure === 'forbidden' ? t('live.status.forbidden') : status.failure === 'not_found' ? t('live.status.notFound') : t('live.status.signedOut'),
        tone: 'bad',
        icon: 'lock',
      };
    default:
      return { label: t('live.status.disabled'), tone: 'idle', icon: 'minus' };
  }
}

export function LiveTile({
  camera,
  profile,
  toggles,
  paused,
  focused,
  onFocus,
}: {
  camera: Camera;
  profile: StreamProfile;
  toggles: OverlayToggles;
  paused: boolean;
  focused: boolean;
  onFocus: (cameraId: string | null) => void;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const [boxRef, size] = useElementSize<HTMLDivElement>();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<LiveCanvasRenderer | null>(null);
  const zones = useZones({ camera_id: camera.id });
  const now = useNow(1000);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const renderer = new LiveCanvasRenderer(canvas);
    rendererRef.current = renderer;
    return () => {
      renderer.dispose();
      rendererRef.current = null;
    };
  }, []);

  const onFrame = useCallback((frame: LiveFrame) => {
    const renderer = rendererRef.current;
    if (renderer) renderer.setFrame(frame.image, frame.meta);
    else frame.image.close();
  }, []);

  const { status, stats, retry } = useLiveStream(camera.enabled ? camera.id : null, { paused, fps: profile.fps, width: profile.width, onFrame });

  const text = useMemo<OverlayText>(
    () => ({
      role: Object.fromEntries(PERSON_ROLES.map((r) => [r, t(`enums.personRoleShort.${r}`)])) as Record<PersonRole, string>,
      state: Object.fromEntries(ACTIVITY_STATES.map((s) => [s, t(`enums.activityState.${s}`)])) as Record<ActivityState, string>,
      outside: t('live.outsideZone'),
      inSide: t('editor.inSide'),
      locale: toIntlLocale(lang),
      formatCount: (n: number) => formatNumber(n, lang),
    }),
    [t, lang],
  );

  useEffect(() => {
    rendererRef.current?.setOverlay(zones.data ?? [], toggles, text);
  }, [zones.data, toggles, text]);

  useEffect(() => {
    if (size.width > 0 && size.height > 0) rendererRef.current?.resize(size.width, size.height, window.devicePixelRatio || 1);
  }, [size.width, size.height]);

  const view = phaseView(status, now, t);
  const showState = status.phase !== 'live' && status.phase !== 'stalled';
  const people = stats.people;

  const toggleFullscreen = () => {
    const el = boxRef.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    else if (el.requestFullscreen) void el.requestFullscreen().catch(() => undefined);
  };

  return (
    <div ref={boxRef} className="live-tile" role="group" aria-label={t('live.tileLabel', { camera: camera.name })}>
      <canvas ref={canvasRef} aria-hidden="true" />
      {showState ? (
        <div className="live-tile__state">
          <Icon name={view.icon} size={26} />
          <strong>{view.label}</strong>
          {status.message ? <span className="text-sm">{status.message}</span> : null}
          {status.phase === 'failed' || status.phase === 'reconnecting' || status.phase === 'error' ? (
            <button type="button" className="btn btn--sm" onClick={retry}>
              {t('live.retryNow')}
            </button>
          ) : null}
        </div>
      ) : null}
      <div className="live-tile__bar live-tile__bar--top">
        <span className={`live-badge live-badge--${view.tone}`}>
          <Icon name={view.icon} size={12} />
          {view.label}
        </span>
        <span className="strong truncate grow">{camera.name}</span>
        <IconButton
          icon={focused ? 'minimize' : 'maximize'}
          size="sm"
          className="live-tile__btn"
          label={focused ? t('live.backToGrid') : t('live.focus', { camera: camera.name })}
          onClick={() => onFocus(focused ? null : camera.id)}
        />
        {typeof document !== 'undefined' && document.fullscreenEnabled ? (
          <IconButton icon="grid1" size="sm" className="live-tile__btn" label={t('live.fullscreen')} onClick={toggleFullscreen} />
        ) : null}
      </div>
      <div className="live-tile__bar live-tile__bar--bottom text-xs">
        {stats.lastFrameTs ? <DateTime value={stats.lastFrameTs} storeId={camera.store_id} format="time-seconds" /> : <span>{NOT_SET}</span>}
        {stats.fps !== null ? <span>{t('live.fps', { fps: formatNumber(stats.fps, lang, { maximumFractionDigits: 1 }) })}</span> : null}
        <span className="grow" />
        {people ? (
          <span>
            {t('live.people', {
              staff: formatNumber(people.employee, lang),
              customers: formatNumber(people.customer, lang),
              unknown: formatNumber(people.unknown, lang),
            })}
          </span>
        ) : null}
      </div>
      <span className="sr-only" role="status" aria-live="polite">
        {t('live.statusAnnouncement', { camera: camera.name, status: status.phase === 'reconnecting' ? t('live.status.reconnectingShort') : view.label })}
      </span>
    </div>
  );
}
