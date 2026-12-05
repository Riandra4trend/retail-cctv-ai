/** Form pieces shared by the add-camera and edit-camera dialogs (CV-FR-01). */
import { useTranslation } from 'react-i18next';
import { isApiError } from '@/api/client';
import type { Floor, ProbeResult } from '@/api/types';
import { useLanguage } from '@/app/language';
import { MediaStage } from '@/components/editor/MediaStage';
import { Button } from '@/components/ui/Button';
import { Banner } from '@/components/ui/Feedback';
import { Field, Input, Select, Switch } from '@/components/ui/Form';
import { DescriptionList } from '@/components/ui/Layout';
import { ANALYSIS_FPS } from '@/contracts';
import { errorMessage, errorTitle } from '@/lib/errors';
import { EMPTY } from '@/lib/format';
import { aspectOf, formatFps, formatResolution } from './cameraFormat';
import { NAME_MAX_LENGTH, type CameraSettings, type SettingsErrors } from './cameraSettings';
import type { ProbeStatus } from './hooks';

export function CameraNameField({
  value,
  onChange,
  error,
  disabled,
  hint,
  className,
}: {
  value: string;
  onChange: (name: string) => void;
  error?: string;
  disabled?: boolean;
  hint?: string;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <Field label={t('cameras.form.name')} required error={error} hint={hint} className={className}>
      <Input
        value={value}
        maxLength={NAME_MAX_LENGTH + 20}
        autoComplete="off"
        placeholder={t('cameras.form.namePlaceholder')}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}

export function CameraSettingsFields({
  value,
  onChange,
  floors,
  floorsLoading,
  errors,
  disabled,
  floorHint,
  showName = true,
}: {
  value: CameraSettings;
  onChange: (next: CameraSettings) => void;
  floors: readonly Floor[];
  floorsLoading?: boolean;
  errors: SettingsErrors;
  disabled?: boolean;
  floorHint?: string;
  /** False when the dialog renders `CameraNameField` elsewhere. */
  showName?: boolean;
}) {
  const { t } = useTranslation();
  const set = <K extends keyof CameraSettings>(key: K, v: CameraSettings[K]) => onChange({ ...value, [key]: v });
  return (
    <div className="form-grid">
      {showName ? (
        <CameraNameField value={value.name} onChange={(name) => set('name', name)} error={errors.name} disabled={disabled} className="span-2" />
      ) : null}
      <Field label={t('cameras.form.floor')} hint={floorHint ?? (floors.length === 0 && !floorsLoading ? t('cameras.form.noFloorsHint') : undefined)}>
        <Select value={value.floorId} disabled={disabled || floorsLoading} onChange={(e) => set('floorId', e.target.value)}>
          <option value="">{t('cameras.form.noFloor')}</option>
          {floors.map((f) => (
            <option key={f.id} value={f.id}>
              {f.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label={t('cameras.form.analysisFps')}
        hint={t('cameras.form.analysisFpsHint', { min: ANALYSIS_FPS.min, max: ANALYSIS_FPS.max })}
        error={errors.analysisFps}
      >
        <Input
          type="number"
          inputMode="decimal"
          min={ANALYSIS_FPS.min}
          max={ANALYSIS_FPS.max}
          step={1}
          value={value.analysisFps}
          disabled={disabled}
          onChange={(e) => set('analysisFps', e.target.value)}
        />
      </Field>
      <div className="span-2 stack-sm">
        <Switch label={t('cameras.form.enabled')} checked={value.enabled} disabled={disabled} onChange={(v) => set('enabled', v)} />
        <span className="text-xs muted">{t('cameras.form.enabledHint')}</span>
      </div>
      <div className="span-2 stack-sm">
        <Switch label={t('cameras.form.ptz')} checked={value.ptz} disabled={disabled} onChange={(v) => set('ptz', v)} />
        <span className="text-xs muted">{t('cameras.form.ptzHint')}</span>
      </div>
    </div>
  );
}

/**
 * Error of a request that goes through the store's edge box (discovery, stream test): explains
 * 503 `edge_unavailable` / 504 `edge_timeout` specifically and offers a retry.
 */
export function RequestErrorBanner({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t } = useTranslation();
  const code = isApiError(error) ? error.code : null;
  const body =
    code === 'edge_unavailable' ? t('cameras.edge.unavailable') : code === 'edge_timeout' ? t('cameras.edge.timeout') : errorMessage(error, t);
  return (
    <Banner
      tone="critical"
      role="alert"
      title={errorTitle(error, t)}
      action={
        onRetry ? (
          <Button size="sm" icon="refresh" onClick={onRetry}>
            {t('common.retry')}
          </Button>
        ) : undefined
      }
    >
      {body}
    </Banner>
  );
}

/** Outcome of a stream test: resolution / fps / codec plus the snapshot, or the problem. */
export function ProbeResultView({
  status,
  result,
  error,
  onRetry,
}: {
  status: ProbeStatus;
  result: ProbeResult | null;
  error: unknown;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  let content = null;
  if (status === 'testing') {
    content = (
      <div className="row text-sm muted">
        <span className="spinner" aria-hidden="true" />
        {t('cameras.probe.testing')}
      </div>
    );
  } else if (status === 'error') {
    content = <RequestErrorBanner error={error} onRetry={onRetry} />;
  } else if (status === 'failed' && result) {
    content = (
      <Banner tone="critical" title={t('cameras.probe.failedTitle')}>
        {result.error || t('cameras.probe.failedBody')}
      </Banner>
    );
  } else if (status === 'ok' && result) {
    content = (
      <div className="cameras-probe">
        <div className="stack-sm">
          <Banner tone="success" title={t('cameras.probe.okTitle')} />
          <DescriptionList
            items={[
              { label: t('cameras.fields.resolution'), value: <span className="nums">{formatResolution(result.width, result.height)}</span> },
              { label: t('cameras.fields.inputFps'), value: <span className="nums">{formatFps(result.fps, lang)}</span> },
              { label: t('cameras.fields.codec'), value: result.codec ?? EMPTY },
            ]}
          />
        </div>
        {result.snapshot_jpeg_b64 ? (
          <div className="cameras-probe__preview">
            <MediaStage
              src={`data:image/jpeg;base64,${result.snapshot_jpeg_b64}`}
              aspectRatio={aspectOf([result.width, result.height])}
              alt={t('cameras.probe.snapshotAlt')}
            />
          </div>
        ) : (
          <p className="text-sm muted">{t('cameras.probe.noSnapshot')}</p>
        )}
      </div>
    );
  }
  return <div aria-live="polite">{content}</div>;
}
