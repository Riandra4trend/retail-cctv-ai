/**
 * "Add camera" dialog (CV-FR-01), a guided flow:
 *
 * 1. choose the source: CCTV / IP camera (brand presets incl. NVR/DVR channels, ONVIF discovery
 *    through the store's edge box, or a typed URL), a phone camera (HTTP camera app on the Wi-Fi,
 *    or pushing to the store's MediaMTX), a video file on the edge box, or any custom URL;
 * 2. fill in the few fields of that source; the stream URL is built from them;
 * 3. optionally test the stream (resolution / fps / codec / snapshot) and create the camera.
 *    Creating without a successful test is allowed after a warning.
 *
 * Credentials are URL-encoded into the stream URL and only ever shown masked. They are never logged.
 */
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useCreateCamera, useDiscoverCameras } from '@/api/cameras';
import { useFloors } from '@/api/org';
import type { DiscoverRequest, UUID } from '@/api/types';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, EmptyState, InlineError } from '@/components/ui/Feedback';
import { Field, Input } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { ANALYSIS_FPS, DISCOVER_TIMEOUT, type DiscoveredCamera } from '@/contracts';
import { suggestedDeviceName } from './cameraFormat';
import { CameraNameField, CameraSettingsFields, ProbeResultView, RequestErrorBanner } from './CameraFormParts';
import {
  buildCctvUrl,
  buildFileUrl,
  buildPhoneAppUrl,
  CCTV_PRESETS,
  cctvPreset,
  MEDIA_SERVER,
  mediaPathFromName,
  mediaServerUrls,
  PHONE_APPS,
} from './cameraPresets';
import { DEFAULT_CAMERA_SETTINGS, parseFps, settingsErrors, streamUrlError, type CameraSettings } from './cameraSettings';
import {
  BrandSelect,
  CctvPresetFields,
  FileFields,
  isCctvBrand,
  PhoneAppFieldsView,
  PhoneMethodPicker,
  PhoneTips,
  PushFieldsView,
  SourceBar,
  SourcePicker,
  UrlPreview,
  type CameraSource,
  type CctvChoice,
  type CctvFields,
  type PhoneAppFields,
  type PhoneMethod,
  type PushFields,
} from './CameraSourceForms';
import { useStreamProbe, type ProbeStatus } from './hooks';
import { injectCredentials, maskStreamUrl } from './streamUrl';

export function AddCameraModal({ open, storeId, onClose }: { open: boolean; storeId: UUID; onClose: () => void }) {
  // Mounted only while open so every opening starts from a clean form.
  return open ? <AddCameraDialog storeId={storeId} onClose={onClose} /> : null;
}

function parseTimeout(value: string): number | null {
  const n = Number(value.trim().replace(',', '.'));
  return value.trim() !== '' && Number.isFinite(n) && n >= DISCOVER_TIMEOUT.min && n <= DISCOVER_TIMEOUT.max ? n : null;
}

const DEFAULT_BRAND = CCTV_PRESETS[0]!;
const BRAND_USERNAMES = new Set(CCTV_PRESETS.map((p) => p.defaultUsername).filter(Boolean));
const APP_PORTS = new Set(Object.values(PHONE_APPS).map((a) => String(a.defaultPort)));

function AddCameraDialog({ storeId, onClose }: { storeId: UUID; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const navigate = useNavigate();
  const formId = useId();
  const floorsQ = useFloors(storeId);
  const create = useCreateCamera();
  const discover = useDiscoverCameras();
  const probe = useStreamProbe(storeId);

  const [source, setSource] = useState<CameraSource | null>(null);
  const [settings, setSettings] = useState<CameraSettings>(DEFAULT_CAMERA_SETTINGS);
  const [submitted, setSubmitted] = useState(false);
  // CCTV brand presets
  const [cctvChoice, setCctvChoice] = useState<CctvChoice>(DEFAULT_BRAND.id);
  const [cctv, setCctv] = useState<CctvFields>({
    host: '',
    port: String(DEFAULT_BRAND.defaultPort),
    username: DEFAULT_BRAND.defaultUsername,
    password: '',
    channel: '1',
    stream: 'sub',
  });
  // Phone
  const [phoneMethod, setPhoneMethod] = useState<PhoneMethod>('ipwebcam');
  const [phoneApp, setPhoneApp] = useState<PhoneAppFields>({ host: '', port: String(PHONE_APPS.ipwebcam.defaultPort), username: '', password: '' });
  const [push, setPush] = useState<PushFields>(() => ({
    path: '',
    pathTouched: false,
    // The phone must reach this computer by its Wi-Fi address; `localhost` is flagged in the form.
    publishHost: window.location.hostname,
    edgeHost: MEDIA_SERVER.edgeHost,
  }));
  // Video file and custom URL
  const [fileName, setFileName] = useState('');
  const [manualUrl, setManualUrl] = useState('');
  // ONVIF discovery
  const [timeoutText, setTimeoutText] = useState(String(DISCOVER_TIMEOUT.default));
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [deviceAddress, setDeviceAddress] = useState<string | null>(null);
  const [profileUrl, setProfileUrl] = useState<string | null>(null);
  const [autoName, setAutoName] = useState<string | null>(null);

  // Moving between the source picker and the form: focus the new step's heading.
  const pickerHeading = useRef<HTMLHeadingElement>(null);
  const sourceHeading = useRef<HTMLHeadingElement>(null);
  const stepChanged = useRef(false);
  useEffect(() => {
    if (!stepChanged.current) return;
    stepChanged.current = false;
    (source ? sourceHeading : pickerHeading).current?.focus();
  }, [source]);
  const goTo = (next: CameraSource | null) => {
    stepChanged.current = true;
    setSource(next);
  };

  const devices = discover.data ?? [];
  const device = devices.find((d) => d.address === deviceAddress) ?? null;
  const usesManual = source === 'custom' || (source === 'cctv' && cctvChoice === 'custom');
  const usesOnvif = source === 'cctv' && cctvChoice === 'onvif';
  const pushPath = push.pathTouched ? push.path : mediaPathFromName(settings.name);
  const pushUrls = mediaServerUrls({ publishHost: push.publishHost, edgeHost: push.edgeHost, path: pushPath });

  let streamUrl = '';
  if (usesManual) streamUrl = manualUrl.trim();
  else if (usesOnvif) streamUrl = profileUrl ? injectCredentials(profileUrl, username, password) : '';
  else if (source === 'cctv' && isCctvBrand(cctvChoice)) streamUrl = buildCctvUrl({ ...cctv, brand: cctvChoice });
  else if (source === 'phone') streamUrl = phoneMethod === 'push' ? (pushUrls?.edgeUrl ?? '') : buildPhoneAppUrl({ ...phoneApp, app: phoneMethod });
  else if (source === 'file') streamUrl = buildFileUrl(fileName);
  const probeStatus = probe.statusFor(streamUrl);

  const errors = settingsErrors(settings, t);
  let urlIssue: string | undefined;
  if (!source) urlIssue = t('cameraSources.errors.pickSource');
  else if (usesManual) urlIssue = streamUrlError(manualUrl, t);
  else if (usesOnvif)
    urlIssue = !device ? t('cameras.discovery.pickDeviceError') : !profileUrl ? t('cameras.discovery.pickProfileError') : streamUrlError(streamUrl, t);
  // Built URLs: the fields show what is missing.
  else urlIssue = streamUrl ? streamUrlError(streamUrl, t) : t('cameraSources.errors.incomplete');
  const valid = !errors.name && !errors.analysisFps && !urlIssue;
  const timeoutValue = parseTimeout(timeoutText);
  const showManualUrlError = submitted || (manualUrl.trim() !== '' && streamUrlError(manualUrl, t) !== undefined);

  const changeBrand = (next: CctvChoice) => {
    if (isCctvBrand(next)) {
      const preset = cctvPreset(next);
      setCctv((c) => ({
        ...c,
        // Keep what the user typed; replace values that only came from the previous brand.
        port: c.port.trim() === '' || CCTV_PRESETS.some((p) => String(p.defaultPort) === c.port.trim()) ? String(preset.defaultPort) : c.port,
        username: c.username.trim() === '' || BRAND_USERNAMES.has(c.username.trim()) ? preset.defaultUsername : c.username,
      }));
    }
    setCctvChoice(next);
  };

  const changePhoneMethod = (next: PhoneMethod) => {
    if (next !== 'push') {
      setPhoneApp((p) => ({ ...p, port: p.port.trim() === '' || APP_PORTS.has(p.port.trim()) ? String(PHONE_APPS[next].defaultPort) : p.port }));
    }
    setPhoneMethod(next);
  };

  const runDiscovery = () => {
    if (timeoutValue === null || discover.isPending) return;
    const body: DiscoverRequest = { timeout_seconds: timeoutValue };
    if (username.trim()) {
      body.username = username.trim();
      if (password) body.password = password;
    }
    discover.mutate(
      { storeId, body },
      {
        onSuccess: (list) => {
          const keep = list.find((d) => d.address === deviceAddress);
          if (keep) return;
          const only = list.length === 1 ? list[0] : undefined;
          if (only) selectDevice(only);
          else {
            setDeviceAddress(null);
            setProfileUrl(null);
          }
        },
      },
    );
  };

  function selectDevice(d: DiscoveredCamera) {
    setDeviceAddress(d.address);
    setProfileUrl(d.stream_urls[0] ?? null);
    const suggestion = suggestedDeviceName(d);
    setSettings((s) => (s.name.trim() === '' || s.name === autoName ? { ...s, name: suggestion } : s));
    setAutoName(suggestion);
  }

  const onDiscoveryKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      runDiscovery();
    }
  };

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (!source) return;
    setSubmitted(true);
    if (!valid || create.isPending) return;
    create.mutate(
      {
        store_id: storeId,
        name: settings.name.trim(),
        stream_url: streamUrl,
        floor_id: settings.floorId || null,
        enabled: settings.enabled,
        analysis_fps: parseFps(settings.analysisFps) ?? ANALYSIS_FPS.default,
        ptz: settings.ptz,
        ...(usesOnvif && device ? { onvif_xaddr: device.xaddr } : {}),
      },
      {
        onSuccess: (camera) => {
          toast.show({
            tone: 'success',
            title: t('cameras.add.success', { name: camera.name }),
            action: { label: t('cameras.add.openCamera'), onClick: () => navigate(`/cameras/${camera.id}`) },
          });
          onClose();
        },
      },
    );
  };

  const testButton = (
    <Button icon="play" onClick={() => probe.run(streamUrl)} disabled={Boolean(urlIssue)} loading={probeStatus === 'testing'}>
      {t('cameras.probe.test')}
    </Button>
  );
  const builtUrlPreview = streamUrl ? (
    <UrlPreview label={t('cameraSources.url')} url={streamUrl}>
      {testButton}
    </UrlPreview>
  ) : null;

  let sourceFields: ReactNode = null;
  if (usesManual) {
    sourceFields = (
      <div className="stack-sm">
        <Field
          label={t('cameras.form.streamUrl')}
          required
          hint={t('cameras.form.streamUrlHint')}
          error={showManualUrlError ? urlIssue : undefined}
        >
          <Input
            value={manualUrl}
            inputMode="url"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="rtsp://192.168.1.20:554/stream1"
            onChange={(e) => setManualUrl(e.target.value)}
          />
        </Field>
        <span className="text-xs muted">{t('cameraSources.custom.examples')}</span>
        <div className="row-wrap">{testButton}</div>
      </div>
    );
  } else if (usesOnvif) {
    sourceFields = (
      <OnvifSection
        timeoutText={timeoutText}
        onTimeoutChange={setTimeoutText}
        timeoutValid={timeoutValue !== null}
        username={username}
        onUsernameChange={setUsername}
        password={password}
        onPasswordChange={setPassword}
        onKeyDown={onDiscoveryKeyDown}
        onSearch={runDiscovery}
        searching={discover.isPending}
        searched={discover.isSuccess}
        error={discover.isError ? discover.error : null}
        devices={devices}
        device={device}
        onSelectDevice={selectDevice}
        profileUrl={profileUrl}
        onSelectProfile={setProfileUrl}
        finalUrl={streamUrl}
        onUseManual={() => setCctvChoice('custom')}
        submitted={submitted}
        urlIssue={urlIssue}
        testButton={device && profileUrl ? testButton : null}
      />
    );
  } else if (source === 'cctv' && isCctvBrand(cctvChoice)) {
    sourceFields = (
      <>
        <CctvPresetFields brand={cctvChoice} value={cctv} onChange={setCctv} showErrors={submitted} />
        {builtUrlPreview}
      </>
    );
  } else if (source === 'phone') {
    sourceFields = (
      <>
        {phoneMethod === 'push' ? (
          <PushFieldsView
            value={push}
            path={pushPath}
            onChange={setPush}
            urls={pushUrls}
            showErrors={submitted}
            testButton={testButton}
          />
        ) : (
          <>
            <PhoneAppFieldsView app={phoneMethod} value={phoneApp} onChange={setPhoneApp} showErrors={submitted} />
            {builtUrlPreview}
          </>
        )}
        <PhoneTips />
      </>
    );
  } else if (source === 'file') {
    sourceFields = (
      <>
        <FileFields value={fileName} onChange={setFileName} showErrors={submitted} />
        {builtUrlPreview}
      </>
    );
  }

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={t('cameras.add.title')}
      description={t('cameras.add.description')}
      footer={
        <>
          <Button onClick={onClose} disabled={create.isPending}>
            {t('common.cancel')}
          </Button>
          {source ? (
            <Button variant="primary" type="submit" form={formId} icon="plus" loading={create.isPending}>
              {t('cameras.add.submit')}
            </Button>
          ) : null}
        </>
      }
    >
      <form id={formId} className="stack cameras-add" onSubmit={submit} noValidate>
        {source === null ? (
          <SourcePicker onPick={goTo} headingRef={pickerHeading} />
        ) : (
          <>
            <SourceBar source={source} onChange={() => goTo(null)} headingRef={sourceHeading} />
            <CameraNameField
              value={settings.name}
              onChange={(name) => setSettings((s) => ({ ...s, name }))}
              error={submitted ? errors.name : undefined}
            />
            {source === 'cctv' ? <BrandSelect value={cctvChoice} onChange={changeBrand} /> : null}
            {source === 'phone' ? <PhoneMethodPicker value={phoneMethod} onChange={changePhoneMethod} /> : null}
            {sourceFields}

            <ProbeResultView status={probeStatus} result={probe.result} error={probe.error} onRetry={() => probe.run(streamUrl)} />

            <CameraSettingsFields
              value={settings}
              onChange={setSettings}
              floors={floorsQ.data ?? []}
              floorsLoading={floorsQ.isLoading}
              errors={submitted ? errors : {}}
              showName={false}
            />

            {!urlIssue ? <UntestedWarning status={probeStatus} /> : null}
            <InlineError error={create.error} />
          </>
        )}
      </form>
    </Modal>
  );
}

function UntestedWarning({ status }: { status: ProbeStatus }) {
  const { t } = useTranslation();
  if (status === 'ok' || status === 'testing') return null;
  return (
    <Banner tone="warning" title={status === 'untested' ? t('cameras.add.untestedTitle') : t('cameras.add.failedTitle')}>
      {status === 'untested' ? t('cameras.add.untestedBody') : t('cameras.add.failedBody')}
    </Banner>
  );
}

interface OnvifSectionProps {
  timeoutText: string;
  onTimeoutChange: (v: string) => void;
  timeoutValid: boolean;
  username: string;
  onUsernameChange: (v: string) => void;
  password: string;
  onPasswordChange: (v: string) => void;
  onKeyDown: (e: KeyboardEvent<HTMLInputElement>) => void;
  onSearch: () => void;
  searching: boolean;
  searched: boolean;
  error: unknown;
  devices: DiscoveredCamera[];
  device: DiscoveredCamera | null;
  onSelectDevice: (d: DiscoveredCamera) => void;
  profileUrl: string | null;
  onSelectProfile: (url: string) => void;
  finalUrl: string;
  onUseManual: () => void;
  submitted: boolean;
  urlIssue: string | undefined;
  testButton: ReactNode;
}

function OnvifSection(props: OnvifSectionProps) {
  const { t } = useTranslation();
  const groupId = useId();
  const { device, devices, searched, searching, error } = props;
  const timeoutSeconds = Number(props.timeoutText) || DISCOVER_TIMEOUT.default;

  return (
    <div className="stack">
      <div className="form-grid">
        <Field
          label={t('cameras.discovery.timeout')}
          hint={t('cameras.discovery.timeoutHint', { min: DISCOVER_TIMEOUT.min, max: DISCOVER_TIMEOUT.max })}
          error={props.timeoutValid ? undefined : t('cameras.discovery.timeoutError', { min: DISCOVER_TIMEOUT.min, max: DISCOVER_TIMEOUT.max })}
        >
          <Input
            type="number"
            inputMode="numeric"
            min={DISCOVER_TIMEOUT.min}
            max={DISCOVER_TIMEOUT.max}
            step={1}
            value={props.timeoutText}
            onChange={(e) => props.onTimeoutChange(e.target.value)}
            onKeyDown={props.onKeyDown}
          />
        </Field>
        <div className="span-2 text-xs muted">{t('cameras.discovery.credentialsHint')}</div>
        <Field label={t('cameras.discovery.username')} hint={t('common.optional')}>
          <Input
            value={props.username}
            autoComplete="off"
            spellCheck={false}
            onChange={(e) => props.onUsernameChange(e.target.value)}
            onKeyDown={props.onKeyDown}
          />
        </Field>
        <Field label={t('cameras.discovery.password')} hint={t('common.optional')}>
          <Input
            type="password"
            value={props.password}
            autoComplete="new-password"
            onChange={(e) => props.onPasswordChange(e.target.value)}
            onKeyDown={props.onKeyDown}
          />
        </Field>
      </div>
      <div className="row-wrap">
        <Button icon="search" onClick={props.onSearch} loading={searching} disabled={!props.timeoutValid}>
          {searched || error ? t('cameras.discovery.searchAgain') : t('cameras.discovery.search')}
        </Button>
        {searching ? (
          <span className="text-sm muted" role="status">
            {t('cameras.discovery.searching', { seconds: timeoutSeconds })}
          </span>
        ) : null}
      </div>

      {error ? <RequestErrorBanner error={error} onRetry={props.onSearch} /> : null}

      {searched && !searching && devices.length === 0 ? (
        <EmptyState
          compact
          icon="search"
          title={t('cameras.discovery.noneTitle')}
          description={t('cameras.discovery.noneBody')}
          action={
            <Button size="sm" icon="link" onClick={props.onUseManual}>
              {t('cameras.discovery.useManual')}
            </Button>
          }
        />
      ) : null}

      {devices.length > 0 ? (
        <fieldset className="fieldset">
          <legend>{t('cameras.discovery.devicesLegend', { count: devices.length })}</legend>
          <ul className="cameras-options">
            {devices.map((d) => {
              const selected = device?.address === d.address;
              const makeModel = [d.manufacturer, d.model].filter(Boolean).join(' · ');
              return (
                <li key={d.address}>
                  <label className={['cameras-option', selected && 'is-selected'].filter(Boolean).join(' ')}>
                    <input type="radio" name={`${groupId}-device`} checked={selected} onChange={() => props.onSelectDevice(d)} />
                    <span className="cameras-option__body">
                      <span className="row-wrap gap-1">
                        <span className="strong">{suggestedDeviceName(d)}</span>
                        {d.requires_auth ? (
                          <Badge tone="warning" icon="lock" size="sm">
                            {t('cameras.discovery.requiresAuth')}
                          </Badge>
                        ) : null}
                      </span>
                      <span className="text-xs muted">{makeModel || t('cameras.discovery.unknownModel')}</span>
                      <span className="text-xs mono">{d.address}</span>
                    </span>
                    <span className="text-xs muted shrink-0">{t('cameras.discovery.profileCount', { count: d.stream_urls.length })}</span>
                  </label>
                </li>
              );
            })}
          </ul>
        </fieldset>
      ) : null}

      {device ? (
        <fieldset className="fieldset">
          <legend>{t('cameras.discovery.profilesLegend', { name: suggestedDeviceName(device) })}</legend>
          {device.stream_urls.length === 0 ? (
            <p className="text-sm muted">{t('cameras.discovery.noProfiles')}</p>
          ) : (
            <ul className="cameras-options">
              {device.stream_urls.map((url, i) => (
                <li key={url}>
                  <label className={['cameras-option', props.profileUrl === url && 'is-selected'].filter(Boolean).join(' ')}>
                    <input type="radio" name={`${groupId}-profile`} checked={props.profileUrl === url} onChange={() => props.onSelectProfile(url)} />
                    <span className="cameras-option__body">
                      <span className="strong">{t('cameras.discovery.profile', { index: i + 1 })}</span>
                      <span className="text-xs mono break-all">{maskStreamUrl(url)}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          )}
          {device.requires_auth && !props.username.trim() ? (
            <div className="mt-3">
              <Banner tone="info">{t('cameras.discovery.needsLogin')}</Banner>
            </div>
          ) : null}
          {props.finalUrl ? (
            <div className="stack-sm mt-3">
              <span className="field__label">{t('cameras.discovery.finalUrl')}</span>
              <code className="code-block break-all">{maskStreamUrl(props.finalUrl)}</code>
              {props.testButton ? <div className="row-wrap">{props.testButton}</div> : null}
            </div>
          ) : null}
        </fieldset>
      ) : null}

      {props.submitted && props.urlIssue ? (
        <p className="field__error" role="alert">
          <Icon name="alertCircle" size={13} />
          <span>{props.urlIssue}</span>
        </p>
      ) : null}
    </div>
  );
}
