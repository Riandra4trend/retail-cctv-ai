/**
 * Status badges. Every status uses colour AND an icon/text label (never colour alone).
 */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { CameraHealthFlag, CameraStatus, EventStatus, MediaStatus, Severity } from '@/contracts';
import type { DeliveryStatus, EdgeStatus } from '@/api/types';
import { Icon } from './ui/Icon';

type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'serious' | 'critical';

export function Badge({
  tone = 'neutral',
  icon,
  children,
  size,
  title,
  className,
}: {
  tone?: Tone | 'outline' | 'accent';
  icon?: string;
  children: ReactNode;
  size?: 'sm';
  title?: string;
  className?: string;
}) {
  return (
    <span className={['badge', tone !== 'neutral' && `badge--${tone}`, size === 'sm' && 'badge--sm', className].filter(Boolean).join(' ')} title={title}>
      {icon ? <Icon name={icon} size={12} /> : null}
      {children}
    </span>
  );
}

const SEVERITY: Record<Severity, { tone: Tone; icon: string }> = {
  critical: { tone: 'critical', icon: 'alertCircle' },
  high: { tone: 'serious', icon: 'alert' },
  medium: { tone: 'warning', icon: 'alert' },
  low: { tone: 'info', icon: 'info' },
};

export function SeverityBadge({ severity, size }: { severity: Severity | string; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = SEVERITY[severity as Severity] ?? { tone: 'neutral' as Tone, icon: 'info' };
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.severity.${severity}`, { defaultValue: severity })}
    </Badge>
  );
}

const EVENT_STATUS: Record<EventStatus, { tone: Tone | 'outline'; icon: string }> = {
  new: { tone: 'info', icon: 'bell' },
  acknowledged: { tone: 'warning', icon: 'eye' },
  resolved: { tone: 'success', icon: 'checkCircle' },
  false_positive: { tone: 'outline', icon: 'xCircle' },
};

export function EventStatusBadge({ status, size }: { status: EventStatus; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = EVENT_STATUS[status] ?? { tone: 'neutral' as Tone, icon: 'info' };
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.eventStatus.${status}`)}
    </Badge>
  );
}

const CAMERA_STATUS: Record<CameraStatus, { tone: Tone; icon: string }> = {
  online: { tone: 'success', icon: 'checkCircle' },
  degraded: { tone: 'warning', icon: 'alert' },
  offline: { tone: 'critical', icon: 'wifiOff' },
  disabled: { tone: 'neutral', icon: 'minus' },
  unknown: { tone: 'neutral', icon: 'help' },
};

export function CameraStatusBadge({ status, size }: { status: CameraStatus | string; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = CAMERA_STATUS[status as CameraStatus] ?? CAMERA_STATUS.unknown;
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.cameraStatus.${status}`, { defaultValue: status })}
    </Badge>
  );
}

const EDGE_STATUS: Record<EdgeStatus, { tone: Tone; icon: string }> = {
  online: { tone: 'success', icon: 'server' },
  offline: { tone: 'critical', icon: 'wifiOff' },
  never: { tone: 'neutral', icon: 'minus' },
};

export function EdgeStatusBadge({ status, size }: { status: EdgeStatus; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = EDGE_STATUS[status] ?? EDGE_STATUS.never;
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.edgeStatus.${status}`)}
    </Badge>
  );
}

const HEALTH_ICON: Record<CameraHealthFlag, string> = {
  blocked: 'eyeOff',
  moved: 'move',
  low_light: 'moon',
  low_fps: 'activity',
};

export function HealthFlagBadges({ flags, size = 'sm' }: { flags: readonly string[]; size?: 'sm' }) {
  const { t } = useTranslation();
  if (flags.length === 0) return null;
  return (
    <span className="row-wrap gap-1">
      {flags.map((f) => (
        <Badge key={f} tone="warning" icon={HEALTH_ICON[f as CameraHealthFlag] ?? 'alert'} size={size}>
          {t(`enums.healthFlag.${f}`, { defaultValue: f })}
        </Badge>
      ))}
    </span>
  );
}

const MEDIA_STATUS: Record<MediaStatus, { tone: Tone; icon: string }> = {
  none: { tone: 'neutral', icon: 'minus' },
  pending: { tone: 'info', icon: 'clock' },
  ready: { tone: 'success', icon: 'checkCircle' },
  failed: { tone: 'critical', icon: 'xCircle' },
};

export function MediaStatusBadge({ status, size }: { status: MediaStatus; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = MEDIA_STATUS[status] ?? MEDIA_STATUS.none;
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.mediaStatus.${status}`)}
    </Badge>
  );
}

const DELIVERY_STATUS: Record<DeliveryStatus, { tone: Tone; icon: string }> = {
  pending: { tone: 'neutral', icon: 'clock' },
  sent: { tone: 'success', icon: 'checkCircle' },
  failed: { tone: 'critical', icon: 'xCircle' },
  retrying: { tone: 'warning', icon: 'refresh' },
  skipped: { tone: 'neutral', icon: 'minus' },
};

export function DeliveryStatusBadge({ status, size }: { status: DeliveryStatus; size?: 'sm' }) {
  const { t } = useTranslation();
  const s = DELIVERY_STATUS[status] ?? DELIVERY_STATUS.pending;
  return (
    <Badge tone={s.tone} icon={s.icon} size={size}>
      {t(`enums.deliveryStatus.${status}`)}
    </Badge>
  );
}

/** Small badge for AI-generated content: Gemini / fallback / template. */
export function AiSourceBadge({ source, model }: { source: 'gemini' | 'fallback' | 'template'; model?: string | null }) {
  const { t } = useTranslation();
  return (
    <Badge tone={source === 'gemini' ? 'accent' : 'outline'} icon={source === 'gemini' ? 'sparkles' : 'info'} title={model ?? undefined} size="sm">
      {t(`enums.aiSource.${source}`)}
      {model ? <span className="faint">· {model}</span> : null}
    </Badge>
  );
}
