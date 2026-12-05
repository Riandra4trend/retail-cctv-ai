/**
 * Source-specific parts of the "Add camera" dialog (CV-FR-01): the source picker, CCTV brand
 * presets (RTSP, NVR/DVR channels), phone cameras (HTTP apps or pushing to MediaMTX), video
 * files and the read-only URL previews. They only build the stream URL; the dialog owns the
 * state, the stream test and the request.
 *
 * Credentials are passed to `injectCredentials` by the builders and only ever shown masked.
 */
import { useId, type ReactNode, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { CopyButton } from '@/components/misc';
import { Button } from '@/components/ui/Button';
import { Banner } from '@/components/ui/Feedback';
import { Field, Input, SegmentedControl, Select } from '@/components/ui/Form';
import { Icon, type IconName } from '@/components/ui/Icon';
import {
  CCTV_PRESETS,
  CHANNEL_RANGE,
  cctvPreset,
  EDGE_MEDIA_DIR,
  fileNameIssue,
  hostIssue,
  isLoopbackHost,
  MEDIA_PATH_MAX,
  MEDIA_SERVER,
  mediaPathIssue,
  parseChannel,
  parsePort,
  PHONE_APPS,
  PORT_RANGE,
  type CctvBrand,
  type CctvForm,
  type MediaServerUrls,
  type PhoneApp,
  type PhoneAppForm,
  type StreamQuality,
} from './cameraPresets';
import { maskStreamUrl } from './streamUrl';

export type CameraSource = 'cctv' | 'phone' | 'file' | 'custom';
export type CctvChoice = CctvBrand | 'onvif' | 'custom';
export type PhoneMethod = PhoneApp | 'push';

export const CAMERA_SOURCES: readonly CameraSource[] = ['cctv', 'phone', 'file', 'custom'];
const SOURCE_ICONS: Record<CameraSource, IconName> = { cctv: 'cctv', phone: 'phone', file: 'film', custom: 'link' };
const PHONE_METHODS: readonly PhoneMethod[] = ['ipwebcam', 'droidcam', 'push'];

export function isCctvBrand(choice: CctvChoice): choice is CctvBrand {
  return choice !== 'onvif' && choice !== 'custom';
}

export type CctvFields = Omit<CctvForm, 'brand'>;
export type PhoneAppFields = Omit<PhoneAppForm, 'app'>;

export interface PushFields {
  /** Stream name typed by the user; '' = derived from the camera name. */
  path: string;
  pathTouched: boolean;
  /** Address the phone publishes to (this computer / the edge box on the Wi-Fi). */
  publishHost: string;
  /** Address the edge agent reads MediaMTX at. */
  edgeHost: string;
}

/** Errors are shown once the form was submitted, or as soon as a typed value is wrong. */
function visible(issue: string | undefined, value: string, show: boolean): string | undefined {
  return issue && (show || value.trim() !== '') ? issue : undefined;
}

function useFieldErrors() {
  const { t } = useTranslation();
  return {
    host: (value: string, show: boolean) => {
      const issue = hostIssue(value);
      const msg = issue === 'required' ? t('cameraSources.errors.hostRequired') : issue ? t('cameraSources.errors.hostInvalid') : undefined;
      return visible(msg, value, show);
    },
    port: (value: string, show: boolean) =>
      visible(parsePort(value) === null ? t('cameraSources.errors.port', PORT_RANGE) : undefined, value, show),
    channel: (value: string, show: boolean) =>
      visible(parseChannel(value) === null ? t('cameraSources.errors.channel', CHANNEL_RANGE) : undefined, value, show),
  };
}

// ----------------------------------------------------------------------------- source picker
export function SourcePicker({ onPick, headingRef }: { onPick: (source: CameraSource) => void; headingRef?: Ref<HTMLHeadingElement> }) {
  const { t } = useTranslation();
  const headingId = useId();
  return (
    <section className="stack-sm" aria-labelledby={headingId}>
      <h3 id={headingId} ref={headingRef} tabIndex={-1} className="cameras-step-title">
        {t('cameraSources.pickTitle')}
      </h3>
      <p className="text-sm muted">{t('cameraSources.pickHint')}</p>
      <ul className="cameras-sources">
        {CAMERA_SOURCES.map((s) => (
          <li key={s}>
            <button type="button" className="cameras-source" onClick={() => onPick(s)}>
              <span className="cameras-source__icon" aria-hidden="true">
                <Icon name={SOURCE_ICONS[s]} size={20} />
              </span>
              <span className="cameras-source__text">
                <span className="cameras-source__title">{t(`cameraSources.types.${s}.title`)}</span>
                <span className="cameras-source__desc">{t(`cameraSources.types.${s}.desc`)}</span>
              </span>
              <Icon name="chevronRight" size={16} className="cameras-source__chevron" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The chosen source with a way back to the picker. */
export function SourceBar({ source, onChange, headingRef }: { source: CameraSource; onChange: () => void; headingRef?: Ref<HTMLHeadingElement> }) {
  const { t } = useTranslation();
  return (
    <div className="cameras-source-bar">
      <span className="cameras-source__icon" aria-hidden="true">
        <Icon name={SOURCE_ICONS[source]} size={18} />
      </span>
      <div className="grow" style={{ minWidth: 0 }}>
        <div className="text-xs muted">{t('cameraSources.sourceLabel')}</div>
        <h3 ref={headingRef} tabIndex={-1} className="cameras-source-bar__title">
          {t(`cameraSources.types.${source}.title`)}
        </h3>
      </div>
      <Button variant="ghost" icon="chevronLeft" onClick={onChange}>
        {t('cameraSources.change')}
      </Button>
    </div>
  );
}

// ------------------------------------------------------------------------------- URL preview
/** Read-only URL (masked) with an optional copy button and actions (stream test). */
export function UrlPreview({ label, url, copy, hint, children }: { label: string; url: string; copy?: boolean; hint?: ReactNode; children?: ReactNode }) {
  return (
    <div className="stack-sm">
      <span className="field__label">{label}</span>
      <div className="cameras-url-preview">
        <code className="code-block">{maskStreamUrl(url)}</code>
        {copy ? <CopyButton text={url} size="md" /> : null}
      </div>
      {hint ? <span className="text-xs muted">{hint}</span> : null}
      {children ? <div className="row-wrap">{children}</div> : null}
    </div>
  );
}

function Steps({ prefix, count }: { prefix: string; count: number }) {
  const { t } = useTranslation();
  return (
    <ol className="cameras-steps">
      {Array.from({ length: count }, (_, i) => (
        <li key={i}>{t(`${prefix}.step${i + 1}`)}</li>
      ))}
    </ol>
  );
}

// ------------------------------------------------------------------------------------- CCTV
export function BrandSelect({ value, onChange }: { value: CctvChoice; onChange: (choice: CctvChoice) => void }) {
  const { t } = useTranslation();
  return (
    <Field label={t('cameraSources.cctv.brand')} hint={isCctvBrand(value) ? t('cameraSources.cctv.brandHint') : undefined}>
      <Select value={value} onChange={(e) => onChange(e.target.value as CctvChoice)}>
        {CCTV_PRESETS.map((p) => (
          <option key={p.id} value={p.id}>
            {p.label}
          </option>
        ))}
        <option value="onvif">{t('cameraSources.cctv.onvif')}</option>
        <option value="custom">{t('cameraSources.cctv.custom')}</option>
      </Select>
    </Field>
  );
}

export function CctvPresetFields({
  brand,
  value,
  onChange,
  showErrors,
}: {
  brand: CctvBrand;
  value: CctvFields;
  onChange: (next: CctvFields) => void;
  showErrors: boolean;
}) {
  const { t } = useTranslation();
  const errors = useFieldErrors();
  const preset = cctvPreset(brand);
  const set = <K extends keyof CctvFields>(key: K, v: CctvFields[K]) => onChange({ ...value, [key]: v });
  return (
    <div className="stack">
      <Banner tone="info" icon="info">
        {t(`cameraSources.cctv.notes.${brand}`)}
      </Banner>
      <div className="form-grid">
        <Field label={t('cameraSources.cctv.host')} required hint={t('cameraSources.cctv.hostHint')} error={errors.host(value.host, showErrors)}>
          <Input
            value={value.host}
            inputMode="url"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="192.168.1.64"
            onChange={(e) => set('host', e.target.value)}
          />
        </Field>
        <Field label={t('cameraSources.cctv.port')} required error={errors.port(value.port, showErrors)}>
          <Input
            value={value.port}
            inputMode="numeric"
            autoComplete="off"
            placeholder={String(preset.defaultPort)}
            onChange={(e) => set('port', e.target.value)}
          />
        </Field>
        <Field label={t('cameraSources.cctv.username')} hint={preset.defaultUsername ? t('cameraSources.cctv.usernameHint', { user: preset.defaultUsername }) : undefined}>
          <Input value={value.username} autoComplete="off" autoCapitalize="off" spellCheck={false} onChange={(e) => set('username', e.target.value)} />
        </Field>
        <Field label={t('cameraSources.cctv.password')} hint={t('cameraSources.cctv.passwordHint')}>
          <Input type="password" value={value.password} autoComplete="new-password" onChange={(e) => set('password', e.target.value)} />
        </Field>
        {preset.hasChannel ? (
          <Field label={t('cameraSources.cctv.channel')} required hint={t('cameraSources.cctv.channelHint')} error={errors.channel(value.channel, showErrors)}>
            <Input value={value.channel} inputMode="numeric" autoComplete="off" onChange={(e) => set('channel', e.target.value)} />
          </Field>
        ) : null}
        <div className={['stack-sm', preset.hasChannel ? '' : 'span-2'].filter(Boolean).join(' ')}>
          <span className="field__label" aria-hidden="true">
            {t('cameraSources.cctv.stream')}
          </span>
          <SegmentedControl<StreamQuality>
            label={t('cameraSources.cctv.stream')}
            className="cameras-segmented"
            value={value.stream}
            onChange={(v) => set('stream', v)}
            options={[
              { value: 'sub', label: t('cameraSources.cctv.streamSub') },
              { value: 'main', label: t('cameraSources.cctv.streamMain') },
            ]}
          />
          <span className="field__hint">{t('cameraSources.cctv.streamHint')}</span>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------ phone
export function PhoneMethodPicker({ value, onChange }: { value: PhoneMethod; onChange: (method: PhoneMethod) => void }) {
  const { t } = useTranslation();
  const name = useId();
  return (
    <fieldset className="fieldset">
      <legend>{t('cameraSources.phone.methodLabel')}</legend>
      <ul className="cameras-options cameras-options--cols">
        {PHONE_METHODS.map((m) => (
          <li key={m}>
            <label className={['cameras-option', value === m && 'is-selected'].filter(Boolean).join(' ')}>
              <input type="radio" name={name} checked={value === m} onChange={() => onChange(m)} />
              <span className="cameras-option__body">
                <span className="strong">{t(`cameraSources.phone.methods.${m}.title`)}</span>
                <span className="text-xs muted">{t(`cameraSources.phone.methods.${m}.desc`)}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
    </fieldset>
  );
}

export function PhoneTips() {
  const { t } = useTranslation();
  return (
    <details className="cameras-details">
      <summary>
        <Icon name="chevronRight" size={15} />
        {t('cameraSources.phone.tipsTitle')}
      </summary>
      <ul className="cameras-steps cameras-steps--bullets">
        {[1, 2, 3, 4].map((i) => (
          <li key={i}>{t(`cameraSources.phone.tip${i}`)}</li>
        ))}
      </ul>
    </details>
  );
}

export function PhoneAppFieldsView({
  app,
  value,
  onChange,
  showErrors,
}: {
  app: PhoneApp;
  value: PhoneAppFields;
  onChange: (next: PhoneAppFields) => void;
  showErrors: boolean;
}) {
  const { t } = useTranslation();
  const errors = useFieldErrors();
  const preset = PHONE_APPS[app];
  const set = <K extends keyof PhoneAppFields>(key: K, v: PhoneAppFields[K]) => onChange({ ...value, [key]: v });
  return (
    <div className="stack">
      <div className="stack-sm">
        <span className="field__label">{t('cameraSources.phone.stepsTitle')}</span>
        <Steps prefix={`cameraSources.phone.${app}`} count={4} />
      </div>
      <div className="form-grid">
        <Field label={t('cameraSources.phone.phoneIp')} required hint={t('cameraSources.phone.phoneIpHint')} error={errors.host(value.host, showErrors)}>
          <Input
            value={value.host}
            inputMode="url"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="192.168.1.23"
            onChange={(e) => set('host', e.target.value)}
          />
        </Field>
        <Field label={t('cameraSources.phone.port')} required hint={t('cameraSources.phone.portHint', { port: preset.defaultPort })} error={errors.port(value.port, showErrors)}>
          <Input value={value.port} inputMode="numeric" autoComplete="off" onChange={(e) => set('port', e.target.value)} />
        </Field>
        {preset.supportsLogin ? (
          <>
            <div className="span-2 text-xs muted">{t('cameraSources.phone.loginHint')}</div>
            <Field label={t('cameraSources.cctv.username')} hint={t('common.optional')}>
              <Input value={value.username} autoComplete="off" autoCapitalize="off" spellCheck={false} onChange={(e) => set('username', e.target.value)} />
            </Field>
            <Field label={t('cameraSources.cctv.password')} hint={t('common.optional')}>
              <Input type="password" value={value.password} autoComplete="new-password" onChange={(e) => set('password', e.target.value)} />
            </Field>
          </>
        ) : null}
      </div>
    </div>
  );
}

export function PushFieldsView({
  value,
  path,
  onChange,
  urls,
  showErrors,
  testButton,
}: {
  value: PushFields;
  /** Effective stream name (typed, or derived from the camera name). */
  path: string;
  onChange: (next: PushFields) => void;
  urls: MediaServerUrls | null;
  showErrors: boolean;
  testButton: ReactNode;
}) {
  const { t } = useTranslation();
  const errors = useFieldErrors();
  const set = <K extends keyof PushFields>(key: K, v: PushFields[K]) => onChange({ ...value, [key]: v });
  const pathIssue = mediaPathIssue(path);
  const pathError = pathIssue === 'required' ? t('cameraSources.errors.pathRequired') : pathIssue ? t('cameraSources.errors.pathInvalid', { max: MEDIA_PATH_MAX }) : undefined;
  return (
    <div className="stack">
      <div className="stack-sm">
        <span className="field__label">{t('cameraSources.phone.stepsTitle')}</span>
        <Steps prefix="cameraSources.phone.push" count={4} />
      </div>
      <div className="form-grid">
        <Field label={t('cameraSources.phone.path')} required hint={t('cameraSources.phone.pathHint')} error={visible(pathError, path, showErrors)}>
          <Input
            value={path}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            maxLength={MEDIA_PATH_MAX + 10}
            onChange={(e) => onChange({ ...value, path: e.target.value, pathTouched: true })}
          />
        </Field>
        <Field label={t('cameraSources.phone.publishHost')} required hint={t('cameraSources.phone.publishHostHint')} error={errors.host(value.publishHost, showErrors)}>
          <Input
            value={value.publishHost}
            inputMode="url"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="192.168.1.10"
            onChange={(e) => set('publishHost', e.target.value)}
          />
        </Field>
      </div>
      {isLoopbackHost(value.publishHost) ? (
        <Banner tone="warning" title={t('cameraSources.phone.loopbackTitle')}>
          {t('cameraSources.phone.loopbackBody')}
        </Banner>
      ) : null}
      {urls ? (
        <div className="cameras-publish stack">
          <UrlPreview label={t('cameraSources.phone.publishRtsp')} url={urls.rtspPublish} copy />
          <UrlPreview
            label={t('cameraSources.phone.publishRtmp')}
            url={urls.rtmpPublish}
            copy
            hint={t('cameraSources.phone.rtmpSplit', { server: urls.rtmpServer, key: urls.streamKey })}
          />
        </div>
      ) : null}
      <details className="cameras-details">
        <summary>
          <Icon name="chevronRight" size={15} />
          {t('cameraSources.phone.advanced')}
        </summary>
        <div className="mt-3">
          <Field label={t('cameraSources.phone.edgeHost')} required hint={t('cameraSources.phone.edgeHostHint', { host: MEDIA_SERVER.edgeHost })} error={errors.host(value.edgeHost, showErrors)}>
            <Input value={value.edgeHost} autoComplete="off" autoCapitalize="off" spellCheck={false} onChange={(e) => set('edgeHost', e.target.value)} />
          </Field>
        </div>
      </details>
      {urls ? (
        <UrlPreview label={t('cameraSources.edgeUrl')} url={urls.edgeUrl} hint={t('cameraSources.phone.testHint')}>
          {testButton}
        </UrlPreview>
      ) : null}
    </div>
  );
}

// ------------------------------------------------------------------------------------- file
export function FileFields({ value, onChange, showErrors }: { value: string; onChange: (name: string) => void; showErrors: boolean }) {
  const { t } = useTranslation();
  const issue = fileNameIssue(value);
  const error = issue === 'required' ? t('cameraSources.errors.fileRequired') : issue ? t('cameraSources.errors.fileInvalid') : undefined;
  return (
    <div className="stack-sm">
      <Field label={t('cameraSources.file.name')} required hint={t('cameraSources.file.nameHint', { dir: EDGE_MEDIA_DIR })} error={visible(error, value, showErrors)}>
        <Input value={value} autoComplete="off" autoCapitalize="off" spellCheck={false} placeholder="sample.mp4" onChange={(e) => onChange(e.target.value)} />
      </Field>
      <span className="text-xs muted">{t('cameraSources.file.formats')}</span>
    </div>
  );
}
