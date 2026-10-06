/**
 * "Edit camera" dialog shared by the camera list and the camera detail page: name, enabled,
 * analysis fps, floor, PTZ, overlapping cameras and an optional new stream URL.
 */
import { useId, useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useCameras, useUpdateCamera } from '@/api/cameras';
import { useFloors } from '@/api/org';
import type { Camera } from '@/api/types';
import { MultiSelect } from '@/components/MultiSelect';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Field, Input } from '@/components/ui/Form';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { CameraSettingsFields, ProbeResultView } from './CameraFormParts';
import { settingsErrors, streamUrlError, type CameraSettings } from './cameraSettings';
import { cameraUpdateBody, floorChangeClearsCalibration } from './cameraUpdate';
import { useStreamProbe } from './hooks';

export function EditCameraModal({ camera, onClose }: { camera: Camera | null; onClose: () => void }) {
  // Mounted only while a camera is being edited so the form always starts from its values.
  return camera ? <EditCameraDialog camera={camera} onClose={onClose} /> : null;
}

function EditCameraDialog({ camera, onClose }: { camera: Camera; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const formId = useId();
  const floorsQ = useFloors(camera.store_id);
  const camerasQ = useCameras(camera.store_id);
  const update = useUpdateCamera();
  const probe = useStreamProbe(camera.store_id);

  const [settings, setSettings] = useState<CameraSettings>(() => ({
    name: camera.name,
    floorId: camera.floor_id ?? '',
    enabled: camera.enabled,
    analysisFps: String(camera.analysis_fps),
    ptz: camera.ptz,
  }));
  const [overlaps, setOverlaps] = useState<string[]>(() => camera.overlaps_with);
  const [newUrl, setNewUrl] = useState('');
  const [submitted, setSubmitted] = useState(false);

  const errors = settingsErrors(settings, t, { originalFps: camera.analysis_fps });
  const urlError = newUrl.trim() ? streamUrlError(newUrl, t) : undefined;
  const body = useMemo(() => cameraUpdateBody(camera, settings, overlaps, newUrl), [camera, settings, overlaps, newUrl]);
  const hasChanges = Object.keys(body).length > 0;
  const clearsCalibration = floorChangeClearsCalibration(camera, body);
  const probeStatus = probe.statusFor(newUrl);

  const overlapOptions = useMemo(
    () => (camerasQ.data ?? []).filter((c) => c.id !== camera.id).map((c) => ({ value: c.id, label: c.name })),
    [camerasQ.data, camera.id],
  );

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    setSubmitted(true);
    if (errors.name || errors.analysisFps || urlError || !hasChanges || update.isPending) return;
    update.mutate(
      { id: camera.id, body },
      {
        onSuccess: (saved) => {
          toast.success(t('cameras.edit.success', { name: saved.name }));
          onClose();
        },
      },
    );
  };

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={t('cameras.edit.title', { name: camera.name })}
      footer={
        <>
          <Button onClick={onClose} disabled={update.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" type="submit" form={formId} icon="save" loading={update.isPending} disabled={!hasChanges}>
            {t('common.saveChanges')}
          </Button>
        </>
      }
    >
      <form id={formId} className="stack" onSubmit={submit} noValidate>
        <CameraSettingsFields
          value={settings}
          onChange={setSettings}
          floors={floorsQ.data ?? []}
          floorsLoading={floorsQ.isLoading}
          errors={submitted ? errors : {}}
        />
        {clearsCalibration ? (
          <Banner tone="warning" title={t('cameras.edit.floorChangeTitle')}>
            {t('cameras.edit.floorChangeBody')}
          </Banner>
        ) : null}

        <div className="stack-sm">
          <MultiSelect
            label={t('cameras.form.overlaps')}
            options={overlapOptions}
            value={overlaps}
            onChange={setOverlaps}
            placeholder={overlapOptions.length === 0 ? t('cameras.form.overlapsNone') : t('cameras.form.overlapsPlaceholder')}
            disabled={overlapOptions.length === 0}
            width={320}
          />
          <span className="text-xs muted">{t('cameras.form.overlapsHint')}</span>
        </div>

        <fieldset className="fieldset stack-sm">
          <legend>{t('cameras.edit.streamLegend')}</legend>
          <div className="stack-sm">
            <span className="field__label">{t('cameras.edit.currentUrl')}</span>
            <code className="code-block break-all">{camera.stream_url_masked}</code>
          </div>
          <Field label={t('cameras.edit.newUrl')} hint={t('cameras.edit.newUrlHint')} error={urlError}>
            <Input
              value={newUrl}
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="rtsp://…"
              onChange={(e) => setNewUrl(e.target.value)}
            />
          </Field>
          {newUrl.trim() ? (
            <div className="row-wrap">
              <Button icon="play" onClick={() => probe.run(newUrl)} disabled={Boolean(urlError)} loading={probeStatus === 'testing'}>
                {t('cameras.probe.test')}
              </Button>
            </div>
          ) : null}
          <ProbeResultView status={probeStatus} result={probe.result} error={probe.error} onRetry={() => probe.run(newUrl)} />
        </fieldset>

        {submitted && !hasChanges ? <p className="text-sm muted">{t('cameras.edit.noChanges')}</p> : null}
        <InlineError error={update.error} />
      </form>
    </Modal>
  );
}
