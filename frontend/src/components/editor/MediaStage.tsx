/**
 * Fixed-aspect stage that shows an image (camera snapshot, floor plan) stretched to the box so
 * normalized coordinates map 1:1 onto the picture. Overlays (SVG/canvas) go in `children`.
 */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { errorMessage, errorTitle } from '@/lib/errors';
import { Button } from '../ui/Button';
import { Icon } from '../ui/Icon';

export interface MediaStageProps {
  src?: string | null;
  /** width / height of the media (defaults to 16:9 until known). */
  aspectRatio?: number;
  alt: string;
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  /** Shown when there is no image and no error (e.g. no floor plan uploaded). */
  placeholder?: ReactNode;
  children?: ReactNode;
  className?: string;
  /** Max height of the stage in CSS units (the width shrinks to keep the aspect ratio). */
  maxHeight?: string;
}

export function MediaStage({ src, aspectRatio, alt, loading, error, onRetry, placeholder, children, className, maxHeight }: MediaStageProps) {
  const { t } = useTranslation();
  const ratio = aspectRatio && Number.isFinite(aspectRatio) && aspectRatio > 0 ? aspectRatio : 16 / 9;
  return (
    <div className={['media-stage-wrap', className].filter(Boolean).join(' ')} style={maxHeight ? { maxWidth: `calc(${maxHeight} * ${ratio})` } : undefined}>
      <div className="media-stage" style={{ aspectRatio: String(ratio) }}>
        {src ? <img className="media-stage__img" src={src} alt={alt} draggable={false} /> : null}
        {!src && loading ? (
          <div className="media-stage__state">
            <span className="spinner spinner--lg" aria-hidden="true" />
            <span className="sr-only" role="status">
              {t('common.loading')}
            </span>
          </div>
        ) : null}
        {!src && !loading && error ? (
          <div className="media-stage__state" role="alert">
            <Icon name="alertCircle" size={22} />
            <strong>{errorTitle(error, t)}</strong>
            <span className="text-sm">{errorMessage(error, t)}</span>
            {onRetry ? (
              <Button size="sm" icon="refresh" onClick={onRetry}>
                {t('common.retry')}
              </Button>
            ) : null}
          </div>
        ) : null}
        {!src && !loading && !error && placeholder ? <div className="media-stage__state">{placeholder}</div> : null}
        {children}
      </div>
    </div>
  );
}
