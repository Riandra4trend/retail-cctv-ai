/** Stores & floors (stores.manage): stores, regions, floors with plans, and edge devices. */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { resolveMediaUrl } from '@/api/client';
import {
  useCreateEdgeDevice,
  useCreateFloor,
  useCreateRegion,
  useCreateStore,
  useDeleteEdgeDevice,
  useDeleteFloor,
  useDeleteRegion,
  useDeleteStore,
  useEdgeDevices,
  useFloors,
  useRegions,
  useRotateEdgeToken,
  useStores,
  useUpdateFloor,
  useUpdateRegion,
  useUpdateStore,
  useUploadFloorPlan,
} from '@/api/org';
import type { EdgeDevice, EdgeDeviceWithToken, Floor, OccupancyMode, Region, Store } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { RelativeTime } from '@/components/DateTime';
import { EdgeStatusBadge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, EmptyState, ErrorState, InlineError, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input, Select, Textarea } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog, Drawer, Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { OCCUPANCY_MODES } from '@/contracts';
import { EMPTY, formatBytes, formatDuration, formatNumber } from '@/lib/format';
import { RoleChipsEditor } from './components/RoleChipsEditor';
import { TimeWindowsEditor } from './components/TimeWindowsEditor';
import { TimezoneField } from './components/TimezoneField';
import { TokenRevealModal } from './components/TokenRevealModal';
import { ASPECT_TOLERANCE, aspectMismatch, buildFloorCreate, buildFloorUpdate, floorToDraft, newFloorDraft, PLAN_ACCEPT, PLAN_MAX_BYTES, planFileIssue, validateFloorDraft, type FloorDraft } from './utils/floors';
import { buildStoreCreate, buildStoreUpdate, newStoreDraft, STORE_LIMITS, storeIssuesEmpty, storeToDraft, validateStoreDraft, type StoreDraft } from './utils/stores';
import './admin.css';

export default function StoresPage() {
  const { t } = useTranslation();
  const { me } = useMe();
  const stores = useStores();
  const regions = useRegions();
  const remove = useDeleteStore();
  const toast = useToast();
  const [editing, setEditing] = useState<Store | 'new' | null>(null);
  const [deleting, setDeleting] = useState<Store | null>(null);
  const [openStore, setOpenStore] = useState<Store | null>(null);
  const regionName = (id: string | null) => (id ? (regions.data?.find((r) => r.id === id)?.name ?? EMPTY) : EMPTY);
  const list = [...(stores.data ?? [])].sort((a, b) => a.name.localeCompare(b.name));

  return (
    <>
      <PageHeader
        title={t('nav.storesFloors')}
        description={t('admin.stores.description')}
        actions={
          <Button variant="primary" icon="plus" onClick={() => setEditing('new')}>
            {t('admin.stores.add')}
          </Button>
        }
      />
      <div className="stack">
        <Card flush>
          {stores.isLoading ? (
            <SkeletonTable rows={4} columns={6} />
          ) : !stores.data ? (
            <ErrorState error={stores.error} onRetry={() => void stores.refetch()} />
          ) : list.length === 0 ? (
            <EmptyState icon="store" title={t('admin.stores.empty')} />
          ) : (
            <div className="table-wrap">
              <table className="table admin-table">
                <thead>
                  <tr>
                    <th>{t('common.name')}</th>
                    <th>{t('admin.stores.code')}</th>
                    <th>{t('common.region')}</th>
                    <th>{t('admin.stores.timezone')}</th>
                    <th className="num">{t('admin.stores.capacity')}</th>
                    <th>{t('admin.stores.edge')}</th>
                    <th className="num">{t('common.cameras')}</th>
                    <th className="sr-only">{t('common.actions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <button type="button" className="admin-name-button" onClick={() => setOpenStore(s)}>
                          {s.name}
                        </button>
                        {s.address ? <div className="text-xs muted">{s.address}</div> : null}
                      </td>
                      <td className="mono text-sm">{s.code}</td>
                      <td>{regionName(s.region_id)}</td>
                      <td className="text-sm">{s.timezone}</td>
                      <td className="num">{s.capacity ?? EMPTY}</td>
                      <td>
                        <EdgeStatusBadge status={s.edge_status} size="sm" />
                      </td>
                      <td className="num">{s.camera_count}</td>
                      <td className="admin-cell-actions">
                        <Button size="sm" variant="ghost" icon="layers" onClick={() => setOpenStore(s)}>
                          {t('admin.stores.floorsAndEdge')}
                        </Button>
                        <IconButton size="sm" icon="edit" label={t('admin.stores.editNamed', { name: s.name })} onClick={() => setEditing(s)} />
                        <IconButton size="sm" icon="trash" label={t('admin.stores.deleteNamed', { name: s.name })} onClick={() => setDeleting(s)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
        <RegionsCard regions={regions.data ?? []} loading={regions.isLoading} error={regions.isError && !regions.data ? regions.error : null} onRetry={() => void regions.refetch()} />
      </div>
      {editing ? <StoreModal store={editing === 'new' ? null : editing} regions={regions.data ?? []} defaultTz={me.org.settings.default_timezone} onClose={() => setEditing(null)} /> : null}
      <Drawer open={openStore !== null} onClose={() => setOpenStore(null)} title={openStore?.name ?? ''} width={640}>
        {openStore ? <StoreDetail store={openStore} /> : null}
      </Drawer>
      <ConfirmDialog
        open={deleting !== null}
        title={t('admin.stores.deleteTitle', { name: deleting?.name ?? '' })}
        message={t('admin.stores.deleteBody')}
        confirmLabel={t('common.delete')}
        requireText={{ label: t('admin.stores.deleteConfirmLabel', { code: deleting?.code ?? '' }), required: true }}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={(text) => {
          if (!deleting || text !== deleting.code) {
            toast.error(t('admin.stores.deleteCodeMismatch'));
            return;
          }
          remove.mutate(deleting.id, {
            onSuccess: () => {
              toast.success(t('admin.stores.deleted', { name: deleting.name }));
              setDeleting(null);
            },
          });
        }}
        onCancel={() => setDeleting(null)}
      />
    </>
  );
}

function StoreModal({ store, regions, defaultTz, onClose }: { store: Store | null; regions: Region[]; defaultTz: string; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const create = useCreateStore();
  const update = useUpdateStore();
  const [draft, setDraft] = useState<StoreDraft>(() => (store ? storeToDraft(store) : newStoreDraft(defaultTz)));
  const [submitted, setSubmitted] = useState(false);
  const issues = validateStoreDraft(draft);
  const set = <K extends keyof StoreDraft>(key: K, value: StoreDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const issue = (key: 'name' | 'code' | 'address' | 'timezone' | 'capacity' | 'day_reset_time') =>
    submitted && issues[key] ? t(`admin.stores.issues.${key}_${String(issues[key])}`, { max: key === 'address' ? STORE_LIMITS.addressMax : key === 'code' ? STORE_LIMITS.codeMax : STORE_LIMITS.nameMax, min: STORE_LIMITS.capacityMin, capacityMax: STORE_LIMITS.capacityMax }) : undefined;
  const mutation = store ? update : create;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (!storeIssuesEmpty(issues)) return;
    const done = () => {
      toast.success(store ? t('admin.stores.updated', { name: draft.name.trim() }) : t('admin.stores.created', { name: draft.name.trim() }));
      onClose();
    };
    if (store) {
      const body = buildStoreUpdate(store, draft);
      if (!body) return onClose();
      update.mutate({ id: store.id, body }, { onSuccess: done });
    } else create.mutate(buildStoreCreate(draft), { onSuccess: done });
  };

  return (
    <Modal
      open
      size="lg"
      onClose={onClose}
      title={store ? t('admin.stores.editTitle') : t('admin.stores.createTitle')}
      description={store ? undefined : t('admin.stores.createHint')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="store-form" variant="primary" loading={mutation.isPending}>
            {store ? t('common.saveChanges') : t('common.create')}
          </Button>
        </>
      }
    >
      <form id="store-form" className="stack" onSubmit={submit} noValidate>
        <div className="form-grid">
          <Field label={t('common.name')} required error={issue('name')}>
            <Input value={draft.name} maxLength={STORE_LIMITS.nameMax} onChange={(e) => set('name', e.target.value)} />
          </Field>
          <Field label={t('admin.stores.code')} required hint={t('admin.stores.codeHint')} error={issue('code')}>
            <Input value={draft.code} maxLength={STORE_LIMITS.codeMax} onChange={(e) => set('code', e.target.value)} className="mono" />
          </Field>
          <Field label={t('common.region')}>
            <Select value={draft.region_id} onChange={(e) => set('region_id', e.target.value)}>
              <option value="">{t('admin.stores.noRegion')}</option>
              {regions.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </Select>
          </Field>
          <TimezoneField label={t('admin.stores.timezone')} value={draft.timezone} onChange={(tz) => set('timezone', tz)} error={issue('timezone')} required />
          <Field label={t('admin.stores.address')} error={issue('address')} className="span-2">
            <Textarea rows={2} value={draft.address} maxLength={STORE_LIMITS.addressMax} onChange={(e) => set('address', e.target.value)} />
          </Field>
          <Field label={t('admin.stores.capacity')} hint={t('admin.stores.capacityHint')} error={issue('capacity')}>
            <Input type="number" inputMode="numeric" min={STORE_LIMITS.capacityMin} max={STORE_LIMITS.capacityMax} value={draft.capacity} onChange={(e) => set('capacity', e.target.value)} />
          </Field>
          <Field label={t('admin.stores.occupancyMode')} hint={t('admin.stores.occupancyModeHint')}>
            <Select value={draft.occupancy_mode} onChange={(e) => set('occupancy_mode', e.target.value as OccupancyMode)}>
              {OCCUPANCY_MODES.map((m) => (
                <option key={m} value={m}>
                  {t(`enums.occupancyMode.${m}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('admin.stores.dayReset')} hint={t('admin.stores.dayResetHint')} error={issue('day_reset_time')}>
            <Input type="time" value={draft.day_reset_time} onChange={(e) => set('day_reset_time', e.target.value)} />
          </Field>
        </div>
        <RoleChipsEditor label={t('admin.stores.staffRoles')} roles={draft.staff_roles} onChange={(roles) => set('staff_roles', roles)} hint={t('admin.stores.staffRolesHint')} emptyText={t('admin.stores.inheritRoles')} />
        <TimeWindowsEditor label={t('admin.stores.openingHours')} windows={draft.opening_hours} onChange={(w) => set('opening_hours', w)} hint={t('admin.stores.openingHoursHint')} emptyText={t('admin.stores.alwaysOpen')} />
        {submitted && (issues.opening_hours_too_many || issues.opening_hours?.some((r) => r.length > 0)) ? (
          <Banner tone="critical" role="alert">
            {t('admin.stores.openingHoursInvalid')}
          </Banner>
        ) : null}
        <InlineError error={mutation.error} />
      </form>
    </Modal>
  );
}

function RegionsCard({ regions, loading, error, onRetry }: { regions: Region[]; loading: boolean; error: unknown; onRetry: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const create = useCreateRegion();
  const rename = useUpdateRegion();
  const remove = useDeleteRegion();
  const [name, setName] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [deleting, setDeleting] = useState<Region | null>(null);

  const add = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    create.mutate({ name: name.trim() }, { onSuccess: () => setName('') });
  };

  return (
    <Card title={t('admin.regions.title')} subtitle={t('admin.regions.subtitle')}>
      {loading ? (
        <SkeletonTable rows={3} columns={2} />
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} compact />
      ) : (
        <div className="stack">
          {regions.length === 0 ? <p className="text-sm muted">{t('admin.regions.empty')}</p> : null}
          <ul className="list">
            {regions.map((r) => (
              <li key={r.id} className="list__item" style={{ padding: '8px 0' }}>
                {editingId === r.id ? (
                  <form
                    className="row grow"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (editName.trim()) rename.mutate({ id: r.id, name: editName.trim() }, { onSuccess: () => setEditingId(null) });
                    }}
                  >
                    <Input inputSize="sm" value={editName} onChange={(e) => setEditName(e.target.value)} aria-label={t('admin.regions.renameLabel', { name: r.name })} />
                    <Button size="sm" type="submit" loading={rename.isPending}>
                      {t('common.save')}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setEditingId(null)}>
                      {t('common.cancel')}
                    </Button>
                  </form>
                ) : (
                  <>
                    <span className="grow strong">{r.name}</span>
                    <span className="text-xs muted">{t('admin.regions.storeCount', { count: r.store_count })}</span>
                    <IconButton
                      size="sm"
                      icon="edit"
                      label={t('admin.regions.renameLabel', { name: r.name })}
                      onClick={() => {
                        setEditingId(r.id);
                        setEditName(r.name);
                      }}
                    />
                    <IconButton size="sm" icon="trash" label={t('admin.regions.deleteLabel', { name: r.name })} onClick={() => setDeleting(r)} />
                  </>
                )}
              </li>
            ))}
          </ul>
          <form className="row-wrap admin-inline-add" onSubmit={add}>
            <Input inputSize="sm" value={name} onChange={(e) => setName(e.target.value)} placeholder={t('admin.regions.newPlaceholder')} aria-label={t('admin.regions.newLabel')} style={{ maxWidth: 260 }} />
            <Button size="sm" type="submit" icon="plus" loading={create.isPending} disabled={!name.trim()}>
              {t('admin.regions.add')}
            </Button>
          </form>
          <InlineError error={create.error ?? rename.error} />
        </div>
      )}
      <ConfirmDialog
        open={deleting !== null}
        title={t('admin.regions.deleteTitle', { name: deleting?.name ?? '' })}
        message={deleting && deleting.store_count > 0 ? t('admin.regions.deleteBlocked', { count: deleting.store_count }) : t('admin.regions.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          deleting &&
          remove.mutate(deleting.id, {
            onSuccess: () => {
              toast.success(t('admin.regions.deleted', { name: deleting.name }));
              setDeleting(null);
            },
          })
        }
        onCancel={() => setDeleting(null)}
      />
    </Card>
  );
}

function StoreDetail({ store }: { store: Store }) {
  return (
    <div className="stack">
      <FloorsSection store={store} />
      <EdgeDevicesSection store={store} />
    </div>
  );
}

function FloorsSection({ store }: { store: Store }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const floors = useFloors(store.id);
  const remove = useDeleteFloor();
  const upload = useUploadFloorPlan();
  const [editing, setEditing] = useState<Floor | 'new' | null>(null);
  const [deleting, setDeleting] = useState<Floor | null>(null);

  const onFile = (floor: Floor, file: File | undefined) => {
    if (!file) return;
    const issue = planFileIssue(file);
    if (issue) {
      toast.error(t(`admin.floors.planIssues.${issue}`, { max: formatBytes(PLAN_MAX_BYTES, lang) }));
      return;
    }
    upload.mutate(
      { id: floor.id, file },
      {
        onSuccess: (updated) => {
          const mismatch = aspectMismatch(updated.plan_width_px, updated.plan_height_px, updated.width_m, updated.height_m);
          if (mismatch !== null && mismatch > ASPECT_TOLERANCE) toast.warning(t('admin.floors.aspectWarning'));
          else toast.success(t('admin.floors.planUploaded', { name: updated.name }));
        },
        onError: () => undefined,
      },
    );
  };

  return (
    <Card
      title={t('admin.floors.title')}
      actions={
        <Button size="sm" icon="plus" onClick={() => setEditing('new')}>
          {t('admin.floors.add')}
        </Button>
      }
    >
      {floors.isLoading ? (
        <SkeletonTable rows={2} columns={3} />
      ) : !floors.data ? (
        <ErrorState error={floors.error} onRetry={() => void floors.refetch()} compact />
      ) : floors.data.length === 0 ? (
        <p className="text-sm muted">{t('admin.floors.empty')}</p>
      ) : (
        <ul className="list">
          {floors.data.map((f) => (
            <li key={f.id} className="list__item admin-floor" style={{ padding: '10px 0', alignItems: 'flex-start' }}>
              {f.plan_url ? <img className="admin-plan-thumb" src={resolveMediaUrl(f.plan_url)} alt={t('admin.floors.planAlt', { name: f.name })} /> : null}
              <div className="grow" style={{ minWidth: 0 }}>
                <div className="strong">{f.name}</div>
                <div className="text-xs muted">
                  {t('admin.floors.summary', { level: f.level, width: formatNumber(f.width_m, lang, { maximumFractionDigits: 2 }), height: formatNumber(f.height_m, lang, { maximumFractionDigits: 2 }) })}
                  {f.plan_width_px ? ` · ${f.plan_width_px}×${f.plan_height_px} px` : ` · ${t('admin.floors.noPlan')}`}
                </div>
                <label className="btn btn--sm btn--ghost mt-1" style={{ cursor: 'pointer' }}>
                  {upload.isPending && upload.variables?.id === f.id ? t('admin.floors.uploading') : f.plan_url ? t('admin.floors.replacePlan') : t('admin.floors.uploadPlan')}
                  <input type="file" accept={PLAN_ACCEPT} className="sr-only" onChange={(e) => onFile(f, e.target.files?.[0])} disabled={upload.isPending} />
                </label>
              </div>
              <IconButton size="sm" icon="edit" label={t('admin.floors.editNamed', { name: f.name })} onClick={() => setEditing(f)} />
              <IconButton size="sm" icon="trash" label={t('admin.floors.deleteNamed', { name: f.name })} onClick={() => setDeleting(f)} />
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs muted mt-2">{t('admin.floors.planHint', { max: formatBytes(PLAN_MAX_BYTES, lang) })}</p>
      <InlineError error={upload.error} />
      {editing ? <FloorModal storeId={store.id} floor={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
      <ConfirmDialog
        open={deleting !== null}
        title={t('admin.floors.deleteTitle', { name: deleting?.name ?? '' })}
        message={t('admin.floors.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() => deleting && remove.mutate({ id: deleting.id, storeId: store.id }, { onSuccess: () => setDeleting(null) })}
        onCancel={() => setDeleting(null)}
      />
    </Card>
  );
}

function FloorModal({ storeId, floor, onClose }: { storeId: string; floor: Floor | null; onClose: () => void }) {
  const { t } = useTranslation();
  const create = useCreateFloor();
  const update = useUpdateFloor();
  const [draft, setDraft] = useState<FloorDraft>(() => (floor ? floorToDraft(floor) : newFloorDraft()));
  const [submitted, setSubmitted] = useState(false);
  const issues = validateFloorDraft(draft);
  const mutation = floor ? update : create;
  const err = (key: keyof FloorDraft) => (submitted && issues[key] ? t(`admin.floors.issues.${key}_${String(issues[key])}`) : undefined);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(issues).length > 0) return;
    if (floor) {
      const body = buildFloorUpdate(floor, draft);
      if (!body) return onClose();
      update.mutate({ id: floor.id, body }, { onSuccess: onClose });
    } else create.mutate({ storeId, body: buildFloorCreate(draft) }, { onSuccess: onClose });
  };
  return (
    <Modal
      open
      onClose={onClose}
      title={floor ? t('admin.floors.editTitle') : t('admin.floors.createTitle')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="floor-form" variant="primary" loading={mutation.isPending}>
            {floor ? t('common.saveChanges') : t('common.create')}
          </Button>
        </>
      }
    >
      <form id="floor-form" className="form-grid" onSubmit={submit} noValidate>
        <Field label={t('common.name')} required error={err('name')}>
          <Input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} />
        </Field>
        <Field label={t('admin.floors.level')} error={err('level')}>
          <Input type="number" value={draft.level} onChange={(e) => setDraft((d) => ({ ...d, level: e.target.value }))} />
        </Field>
        <Field label={t('admin.floors.width')} required error={err('width_m')}>
          <Input type="number" step="0.01" min={0} value={draft.width_m} onChange={(e) => setDraft((d) => ({ ...d, width_m: e.target.value }))} />
        </Field>
        <Field label={t('admin.floors.height')} required error={err('height_m')}>
          <Input type="number" step="0.01" min={0} value={draft.height_m} onChange={(e) => setDraft((d) => ({ ...d, height_m: e.target.value }))} />
        </Field>
        <div className="span-2">
          <InlineError error={mutation.error} />
        </div>
      </form>
    </Modal>
  );
}

function EdgeDevicesSection({ store }: { store: Store }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const devices = useEdgeDevices(store.id);
  const create = useCreateEdgeDevice();
  const rotate = useRotateEdgeToken();
  const remove = useDeleteEdgeDevice();
  const [name, setName] = useState('');
  const [reveal, setReveal] = useState<{ device: EdgeDeviceWithToken; kind: 'created' | 'rotated' } | null>(null);
  const [rotating, setRotating] = useState<EdgeDevice | null>(null);
  const [deleting, setDeleting] = useState<EdgeDevice | null>(null);

  const add = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    create.mutate(
      { storeId: store.id, name: name.trim() },
      {
        onSuccess: (device) => {
          setName('');
          setReveal({ device, kind: 'created' });
        },
      },
    );
  };

  return (
    <Card title={t('admin.edge.title')} subtitle={t('admin.edge.subtitle')}>
      <div className="stack">
        {devices.isLoading ? (
          <SkeletonTable rows={2} columns={3} />
        ) : !devices.data ? (
          <ErrorState error={devices.error} onRetry={() => void devices.refetch()} compact />
        ) : devices.data.length === 0 ? (
          <p className="text-sm muted">{t('admin.edge.empty')}</p>
        ) : (
          <ul className="list">
            {devices.data.map((d) => (
              <li key={d.id} className="list__item admin-device" style={{ padding: '10px 0', alignItems: 'flex-start' }}>
                <div className="grow" style={{ minWidth: 0 }}>
                  <div className="row-wrap">
                    <strong>{d.name}</strong>
                    <EdgeStatusBadge status={d.status} size="sm" />
                  </div>
                  <div className="text-xs muted mono">{d.device_id}</div>
                  <div className="text-xs muted">
                    {t('admin.edge.lastSeen')} <RelativeTime value={d.last_seen_at} storeId={store.id} /> · {t('admin.edge.version', { version: d.version ?? EMPTY })}
                  </div>
                  {d.health ? (
                    <div className="text-xs muted">
                      {t('admin.edge.healthLine', {
                        outbox: formatNumber(d.health.outbox_depth, lang),
                        age: formatDuration(d.health.outbox_oldest_age_seconds, lang),
                        fps: d.health.pipeline_fps === null ? EMPTY : formatNumber(d.health.pipeline_fps, lang, { maximumFractionDigits: 1 }),
                      })}
                    </div>
                  ) : null}
                </div>
                <Button size="sm" variant="ghost" icon="refresh" onClick={() => setRotating(d)}>
                  {t('admin.edge.rotate')}
                </Button>
                <IconButton size="sm" icon="trash" label={t('admin.edge.deleteNamed', { name: d.name })} onClick={() => setDeleting(d)} />
              </li>
            ))}
          </ul>
        )}
        <form className="row-wrap admin-inline-add" onSubmit={add}>
          <Input inputSize="sm" value={name} onChange={(e) => setName(e.target.value)} placeholder={t('admin.edge.namePlaceholder')} aria-label={t('admin.edge.nameLabel')} style={{ maxWidth: 260 }} />
          <Button size="sm" type="submit" icon="plus" loading={create.isPending} disabled={!name.trim()}>
            {t('admin.edge.add')}
          </Button>
        </form>
        <InlineError error={create.error} />
      </div>
      <TokenRevealModal device={reveal?.device ?? null} kind={reveal?.kind ?? 'created'} onClose={() => setReveal(null)} />
      <ConfirmDialog
        open={rotating !== null}
        variant="danger"
        title={t('admin.edge.rotateTitle', { name: rotating?.name ?? '' })}
        message={t('admin.edge.rotateBody')}
        confirmLabel={t('admin.edge.rotate')}
        loading={rotate.isPending}
        error={rotate.error}
        onConfirm={() =>
          rotating &&
          rotate.mutate(rotating.id, {
            onSuccess: (device) => {
              setRotating(null);
              setReveal({ device, kind: 'rotated' });
            },
          })
        }
        onCancel={() => setRotating(null)}
      />
      <ConfirmDialog
        open={deleting !== null}
        title={t('admin.edge.deleteTitle', { name: deleting?.name ?? '' })}
        message={t('admin.edge.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          deleting &&
          remove.mutate(
            { id: deleting.id, storeId: store.id },
            {
              onSuccess: () => {
                toast.success(t('admin.edge.deleted', { name: deleting.name }));
                setDeleting(null);
              },
            },
          )
        }
        onCancel={() => setDeleting(null)}
      />
    </Card>
  );
}
