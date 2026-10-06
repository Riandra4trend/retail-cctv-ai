/** Create / edit a shift (CV-FR-12). */
import { useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useCreateShift, useUpdateShift } from '@/api/zones';
import type { Shift, UUID, Zone } from '@/api/types';
import { useLanguage } from '@/app/language';
import { MultiSelect } from '@/components/MultiSelect';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Button, IconButton } from '@/components/ui/Button';
import { Checkbox, Field, Input, Select, Switch } from '@/components/ui/Form';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { weekdayName } from '@/lib/format';
import { buildShiftPayload, EMPTY_SHIFT_FORM, formFromShift, isOvernight, validateShiftForm, type ShiftForm } from './shiftTimeline';

const DAYS = [0, 1, 2, 3, 4, 5, 6];

export function ShiftFormModal({
  open,
  shift,
  storeId,
  zones,
  roles,
  onClose,
}: {
  open: boolean;
  shift: Shift | null;
  storeId: UUID;
  zones: Zone[];
  roles: string[];
  onClose: () => void;
}) {
  return open ? <ShiftFormDialog shift={shift} storeId={storeId} zones={zones} roles={roles} onClose={onClose} /> : null;
}

function ShiftFormDialog({ shift, storeId, zones, roles, onClose }: { shift: Shift | null; storeId: UUID; zones: Zone[]; roles: string[]; onClose: () => void }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const create = useCreateShift();
  const update = useUpdateShift();
  const [form, setForm] = useState<ShiftForm>(() => (shift ? formFromShift(shift) : EMPTY_SHIFT_FORM));
  const [submitted, setSubmitted] = useState(false);
  const issues = validateShiftForm(form);
  const show = (key: keyof ShiftForm) => (submitted && issues[key] ? t(`shifts.issues.${issues[key]}`) : undefined);
  const set = <K extends keyof ShiftForm>(key: K, value: ShiftForm[K]) => setForm((f) => ({ ...f, [key]: value }));
  const mutation = shift ? update : create;

  // Only work and counter zones can be staffed by a shift (the backend enforces this too).
  const workZones = useMemo(() => zones.filter((z) => z.type === 'work' || z.type === 'counter'), [zones]);
  const roleOptions = form.role && !roles.includes(form.role) ? [form.role, ...roles] : roles;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(issues).length > 0) return;
    const body = buildShiftPayload(form, storeId);
    const onSuccess = () => {
      toast.success(shift ? t('shifts.toast.updated', { name: body.name }) : t('shifts.toast.created', { name: body.name }));
      onClose();
    };
    if (shift) update.mutate({ id: shift.id, body }, { onSuccess });
    else create.mutate(body, { onSuccess });
  };

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={shift ? t('shifts.form.editTitle') : t('shifts.form.createTitle')}
      description={t('shifts.form.description')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button variant="primary" type="submit" form="shift-form" loading={mutation.isPending}>
            {shift ? t('common.saveChanges') : t('shifts.form.create')}
          </Button>
        </>
      }
    >
      <form id="shift-form" className="stack" onSubmit={submit} noValidate>
        <div className="form-grid">
          <Field label={t('common.name')} required error={show('name')}>
            <Input value={form.name} maxLength={120} onChange={(e) => set('name', e.target.value)} placeholder={t('shifts.form.namePlaceholder')} />
          </Field>
          <Field label={t('shifts.form.role')} required error={show('role')} hint={roles.length === 0 ? t('shifts.form.roleHint') : undefined}>
            {roleOptions.length > 0 ? (
              <Select value={form.role} onChange={(e) => set('role', e.target.value)}>
                <option value="">{t('common.select')}</option>
                {roleOptions.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </Select>
            ) : (
              <Input value={form.role} onChange={(e) => set('role', e.target.value)} placeholder="barista" />
            )}
          </Field>
        </div>

        <div>
          <MultiSelect
            label={`${t('shifts.form.zones')} *`}
            options={workZones.map((z) => ({ value: z.id, label: `${z.name} · ${t(`enums.zoneType.${z.type}`)}`, searchText: z.name }))}
            value={form.zoneIds}
            onChange={(v) => set('zoneIds', v)}
            placeholder={workZones.length === 0 ? t('shifts.form.noWorkZones') : t('common.select')}
            disabled={workZones.length === 0}
            width={320}
          />
          {show('zoneIds') ? (
            <div className="field__error mt-1" role="alert">
              {show('zoneIds')}
            </div>
          ) : (
            <div className="field__hint mt-1">{t('shifts.form.zonesHint')}</div>
          )}
        </div>

        <fieldset className="fieldset">
          <legend>{t('shifts.form.days')}</legend>
          <div className="row-wrap" style={{ gap: 14 }}>
            {DAYS.map((d) => (
              <Checkbox
                key={d}
                label={weekdayName(d, lang, 'short')}
                checked={form.days.includes(d)}
                onChange={(e) => set('days', e.target.checked ? [...form.days, d].sort((a, b) => a - b) : form.days.filter((x) => x !== d))}
              />
            ))}
          </div>
          {show('days') ? (
            <div className="field__error mt-2" role="alert">
              {show('days')}
            </div>
          ) : null}
        </fieldset>

        <div className="form-grid">
          <Field label={t('common.start')} required error={show('start')}>
            <Input type="time" value={form.start} onChange={(e) => set('start', e.target.value)} />
          </Field>
          <Field label={t('common.end')} required>
            <Input type="time" value={form.end} onChange={(e) => set('end', e.target.value)} />
          </Field>
        </div>
        {isOvernight(form.start, form.end) ? (
          <Banner tone="info" icon="moon">
            {t('shifts.form.overnight', { start: form.start, end: form.end })}
          </Banner>
        ) : null}

        <fieldset className="fieldset">
          <legend>{t('shifts.form.breaks')}</legend>
          <div className="stack-sm">
            {form.breaks.length === 0 ? <span className="muted text-sm">{t('shifts.form.noBreaks')}</span> : null}
            {form.breaks.map((b, i) => (
              <div key={i} className="row-wrap" style={{ alignItems: 'flex-end' }}>
                <Field label={t('shifts.form.breakStart', { index: i + 1 })}>
                  <Input type="time" value={b.start} onChange={(e) => set('breaks', form.breaks.map((x, j) => (j === i ? { ...x, start: e.target.value } : x)))} />
                </Field>
                <Field label={t('shifts.form.breakEnd', { index: i + 1 })}>
                  <Input type="time" value={b.end} onChange={(e) => set('breaks', form.breaks.map((x, j) => (j === i ? { ...x, end: e.target.value } : x)))} />
                </Field>
                <IconButton icon="trash" label={t('shifts.form.removeBreak', { index: i + 1 })} onClick={() => set('breaks', form.breaks.filter((_, j) => j !== i))} />
              </div>
            ))}
            {show('breaks') ? (
              <div className="field__error" role="alert">
                {show('breaks')}
              </div>
            ) : null}
            <div>
              <Button size="sm" icon="plus" onClick={() => set('breaks', [...form.breaks, { start: '12:00', end: '12:30' }])}>
                {t('shifts.form.addBreak')}
              </Button>
            </div>
          </div>
        </fieldset>

        <div className="form-grid">
          <Field label={t('shifts.form.requiredStaff')} hint={t('shifts.form.requiredStaffHint')} error={show('requiredStaff')}>
            <Input type="number" inputMode="numeric" min={0} max={100} value={form.requiredStaff} onChange={(e) => set('requiredStaff', e.target.value)} />
          </Field>
          <div className="field" style={{ justifyContent: 'flex-end' }}>
            <Switch label={t('shifts.form.active')} checked={form.active} onChange={(v) => set('active', v)} />
          </div>
        </div>
        <InlineError error={mutation.error} />
      </form>
    </Modal>
  );
}
