/**
 * "Add camera" dialog (CV-FR-01): either a stream URL typed by hand, or ONVIF discovery through
 * the store's edge box. Both paths can test the stream (resolution / fps / codec / snapshot)
 * before creating; creating without a successful test is allowed after a warning.
 *
 * Credentials typed for ONVIF devices are URL-encoded into the RTSP URL and only ever shown
 * masked. They are never logged.
 */
import { useId, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useCreateCamera, useDiscoverCameras } from '@/api/cameras';
import { useFloors } from '@/api/org';
import type { DiscoverRequest, UUID } from '@/api/types';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, EmptyState, InlineError } from '@/components/ui/Feedback';
import { Field, Input, SegmentedControl } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { ANALYSIS_FPS, DISCOVER_TIMEOUT, type DiscoveredCamera } from '@/contracts';
import { suggestedDeviceName } from './cameraFormat';
import { CameraSettingsFields, ProbeResultView, RequestErrorBanner } from './CameraFormParts';
import { DEFAULT_CAMERA_SETTINGS, parseFps, settingsErrors, streamUrlError, type CameraSettings } from './cameraSettings';
import { useStreamProbe, type ProbeStatus } from './hooks';
import { injectCredentials, maskStreamUrl } from './streamUrl';

type Method = 'manual' | 'onvif';

export function AddCameraModal({ open, storeId, onClose }: { open: boolean; storeId: UUID; onClose: () => void }) {
  // Mounted only while open so every opening starts from a clean form.
  return open ? <AddCameraDialog storeId={storeId} onClose={onClose} /> : null;
}

function parseTimeout(value: string): number | null {
  const n = Number(value.trim().replace(',', '.'));
  return value.trim() !== '' && Number.isFinite(n) && n >= DISCOVER_TIMEOUT.min && n <= DISCOVER_TIMEOUT.max ? n : null;
}

function AddCameraDialog({ storeId, onClose }: { storeId: UUID; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const navigate = useNavigate();
  const formId = useId();
  const floorsQ = useFloors(storeId);
  const create = useCreateCamera();
  const discover = useDiscoverCameras();
  const probe = useStreamProbe(storeId);

  const [method, setMethod] = useState<Method>('manual');
  const [settings, setSettings] = useState<CameraSettings>(DEFAULT_CAMERA_SETTINGS);
  const [manualUrl, setManualUrl] = useState('');
  const [timeoutText, setTimeoutText] = useState(String(DISCOVER_TIMEOUT.default));
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [deviceAddress, setDeviceAddress] = useState<string | null>(null);
  const [profileUrl, setProfileUrl] = useState<string | null>(null);
  const [autoName, setAutoName] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState(false);

  const devices = discover.data ?? [];
  const device = devices.find((d) => d.address === deviceAddress) ?? null;
  const streamUrl = method === 'manual' ? manualUrl.trim() : profileUrl ? injectCredentials(profileUrl, username, password) : '';
  const probeStatus = probe.statusFor(streamUrl);

  const errors = settingsErrors(settings, t);
  const urlIssue =
    method === 'manual'
      ? streamUrlError(manualUrl, t)
      : !device
        ? t('cameras.discovery.pickDeviceError')
        : !profileUrl
          ? t('cameras.discovery.pickProfileError')
          : streamUrlError(streamUrl, t);
  const valid = !errors.name && !errors.analysisFps && !urlIssue;
  const timeoutValue = parseTimeout(timeoutText);
  const showManualUrlError = submitted || (manualUrl.trim() !== '' && streamUrlError(manualUrl, t) !== undefined);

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
        ...(method === 'onvif' && device ? { onvif_xaddr: device.xaddr } : {}),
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
          <Button variant="primary" type="submit" form={formId} icon="plus" loading={create.isPending}>
            {t('cameras.add.submit')}
          </Button>
        </>
      }
    >
      <form id={formId} className="stack" onSubmit={submit} noValidate>
        <SegmentedControl<Method>
          label={t('cameras.add.methodLabel')}
          value={method}
          onChange={setMethod}
          options={[
            { value: 'manual', label: t('cameras.add.methodManual'), icon: <Icon name="link" size={15} /> },
            { value: 'onvif', label: t('cameras.add.methodOnvif'), icon: <Icon name="search" size={15} /> },
          ]}
        />

        {method === 'manual' ? (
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
                spellCheck={false}
                placeholder="rtsp://192.168.1.20:554/stream1"
                onChange={(e) => setManualUrl(e.target.value)}
              />
            </Field>
            <div className="row-wrap">{testButton}</div>
          </div>
        ) : (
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
            onUseManual={() => setMethod('manual')}
            submitted={submitted}
            urlIssue={urlIssue}
            testButton={device && profileUrl ? testButton : null}
          />
        )}

        <ProbeResultView status={probeStatus} result={probe.result} error={probe.error} onRetry={() => probe.run(streamUrl)} />

        <CameraSettingsFields
          value={settings}
          onChange={setSettings}
          floors={floorsQ.data ?? []}
          floorsLoading={floorsQ.isLoading}
          errors={submitted ? errors : {}}
        />

        {!urlIssue ? <UntestedWarning status={probeStatus} /> : null}
        <InlineError error={create.error} />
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
