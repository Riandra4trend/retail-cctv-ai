/** Property panel of the selected zone (name, type, colour, capacity, role, table, line options). */
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import type { UUID, ZoneType } from '@/api/types';
import { useStaffRoles } from '@/app/useStaffRoles';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Checkbox, Field, Input, SegmentedControl, Select } from '@/components/ui/Form';
import { Card } from '@/components/ui/Layout';
import { COUNTING_GROUP_MAX, SEATS, CAPACITY, isLineZoneType } from '@/contracts';
import type { ZoneItem } from './editorState';
import { POLYGON_ZONE_TYPES, ZONE_NAME_MAX, supportsRole, withZoneType, type ZoneDraft } from './zoneDraft';

export interface ZonePropertiesProps {
  item: ZoneItem;
  storeId: UUID;
  canManage: boolean;
  error: unknown;
  autoName: (type: ZoneType) => string;
  onEdit: (patch: Partial<Omit<ZoneDraft, 'id' | 'zoneId'>>) => void;
  onSave: () => void;
  onDiscard: () => void;
  onDelete: () => void;
  justDrawn: boolean;
}

export function ZoneProperties({ item, storeId, canManage, error, autoName, onEdit, onSave, onDiscard, onDelete, justDrawn }: ZonePropertiesProps) {
  const { t } = useTranslation();
  const { roles } = useStaffRoles(storeId);
  const nameRef = useRef<HTMLInputElement>(null);
  const { draft, issues, diff, pending } = item;
  const isLine = isLineZoneType(draft.type);
  const disabled = !canManage || pending !== null;

  useEffect(() => {
    if (justDrawn) nameRef.current?.focus();
  }, [justDrawn]);

  const changeType = (type: ZoneType) => {
    const next = withZoneType(draft, type, autoName);
    const { id: _id, zoneId: _zoneId, ...patch } = next;
    onEdit(patch);
  };

  const issueText = {
    name: issues.name === 'required' ? t('zones.issues.nameRequired') : issues.name === 'tooLong' ? t('zones.issues.nameTooLong', { max: ZONE_NAME_MAX }) : null,
    capacity: issues.capacity ? t('zones.issues.capacityRange', { min: CAPACITY.min, max: CAPACITY.max }) : null,
    seats: issues.seats ? t('zones.issues.seatsRange', { min: SEATS.min, max: SEATS.max }) : null,
    countingGroup: issues.countingGroup ? t('zones.issues.countingGroupTooLong', { max: COUNTING_GROUP_MAX }) : null,
    color: issues.color ? t('zones.issues.colorInvalid') : null,
  };
  const roleOptions = draft.role && !roles.includes(draft.role) ? [draft.role, ...roles] : roles;
  const canSave = canManage && item.dirty && !pending && Object.values(issueText).every((v) => v === null) && !issues.geometry;

  return (
    <Card
      title={t('zones.props.title')}
      subtitle={item.zone ? t('zones.list.version', { version: item.zone.version }) : t('zones.props.notSaved')}
      actions={pending ? <Badge tone="info">{t('common.saving')}</Badge> : null}
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (canSave) onSave();
        }}
      >
        {issues.geometry ? (
          <Banner tone="critical" title={t('zones.issues.geometryTitle')} role="alert">
            {t(`geometry.${issues.geometry.code}`)}
          </Banner>
        ) : null}
        <Field label={t('common.name')} required error={issueText.name}>
          <Input ref={nameRef} value={draft.name} maxLength={ZONE_NAME_MAX} disabled={disabled} onChange={(e) => onEdit({ name: e.target.value, autoName: false })} />
        </Field>
        <div className="form-grid">
          <Field label={t('common.type')}>
            <Select value={draft.type} disabled={disabled || isLine} onChange={(e) => changeType(e.target.value as ZoneType)}>
              {(isLine ? (['entrance_line'] as ZoneType[]) : POLYGON_ZONE_TYPES).map((type) => (
                <option key={type} value={type}>
                  {t(`enums.zoneType.${type}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('zones.props.color')} error={issueText.color}>
            <Input type="color" value={draft.color} disabled={disabled} onChange={(e) => onEdit({ color: e.target.value })} />
          </Field>
        </div>

        {!isLine ? (
          <Field label={t('zones.props.capacity')} hint={t('zones.props.capacityHint')} error={issueText.capacity}>
            <Input type="number" inputMode="numeric" min={CAPACITY.min} max={CAPACITY.max} value={draft.capacity} disabled={disabled} onChange={(e) => onEdit({ capacity: e.target.value })} />
          </Field>
        ) : null}

        {supportsRole(draft.type) ? (
          <Field label={t('zones.props.role')} hint={t('zones.props.roleHint')}>
            <Select value={draft.role} disabled={disabled} onChange={(e) => onEdit({ role: e.target.value })}>
              <option value="">{t('zones.props.noRole')}</option>
              {roleOptions.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}

        {draft.type === 'seating' ? (
          <div className="form-grid">
            <Checkbox label={t('zones.props.isTable')} checked={draft.isTable} disabled={disabled} onChange={(e) => onEdit({ isTable: e.target.checked, seats: e.target.checked ? draft.seats : '' })} />
            {draft.isTable ? (
              <Field label={t('zones.props.seats')} error={issueText.seats}>
                <Input type="number" inputMode="numeric" min={SEATS.min} max={SEATS.max} value={draft.seats} disabled={disabled} onChange={(e) => onEdit({ seats: e.target.value })} />
              </Field>
            ) : null}
          </div>
        ) : null}

        {!isLine ? (
          <Checkbox
            label={t('zones.props.phoneExempt')}
            checked={draft.type === 'break_room' ? true : draft.phoneExempt}
            disabled={disabled || draft.type === 'break_room'}
            onChange={(e) => onEdit({ phoneExempt: e.target.checked })}
          />
        ) : null}

        {isLine ? (
          <>
            <div className="field">
              <span className="field__label">{t('zones.props.inSide')}</span>
              <SegmentedControl
                label={t('zones.props.inSide')}
                value={draft.inSide}
                onChange={(side) => !disabled && onEdit({ inSide: side })}
                options={[
                  { value: 'left', label: t('zones.props.sideLeft'), disabled },
                  { value: 'right', label: t('zones.props.sideRight'), disabled },
                ]}
              />
              <span className="field__hint">{t('zones.props.inSideHint')}</span>
            </div>
            <Field label={t('zones.props.countingGroup')} hint={t('zones.props.countingGroupHint')} error={issueText.countingGroup}>
              <Input value={draft.countingGroup} maxLength={COUNTING_GROUP_MAX} disabled={disabled} onChange={(e) => onEdit({ countingGroup: e.target.value })} />
            </Field>
          </>
        ) : null}

        {diff?.createsVersion ? (
          <Banner tone="info" icon="history">
            {t('zones.props.createsVersion', { version: (item.zone?.version ?? 0) + 1 })}
          </Banner>
        ) : null}
        <InlineError error={error} />

        {canManage ? (
          <div className="form-actions">
            <Button variant="ghost" icon="trash" onClick={onDelete} disabled={pending !== null}>
              {item.isNew ? t('zones.props.discardNew') : t('common.delete')}
            </Button>
            {item.dirty && !item.isNew ? (
              <Button onClick={onDiscard} disabled={pending !== null}>
                {t('common.discardChanges')}
              </Button>
            ) : null}
            <Button type="submit" variant="primary" icon="save" disabled={!canSave} loading={pending === 'create' || pending === 'update'}>
              {item.isNew ? t('zones.props.create') : t('common.saveChanges')}
            </Button>
          </div>
        ) : null}
      </form>
    </Card>
  );
}
