/** Notification channels (notifications.manage): Telegram, WhatsApp, e-mail and webhook recipients. */
import { useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useChannels, useCreateChannel, useDeleteChannel, useTestChannel, useUpdateChannel } from '@/api/admin';
import type { ChannelKind, NotificationChannel } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { DateTime } from '@/components/DateTime';
import { Badge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input, Select, Switch } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog, Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { errorMessage } from '@/lib/errors';
import { buildChannelCreate, buildChannelUpdate, CHANNEL_ICON, CHANNEL_KINDS, CHANNEL_NAME_MAX, channelQueryStore, filterChannels, validateChannelDraft, type ChannelDraft, type ChannelFilter } from './utils/channels';
import './admin.css';

export default function ChannelsPage() {
  const { t } = useTranslation();
  const toast = useToast();
  const { stores } = useStoreContext();
  const { can } = useMe();
  const [filter, setFilter] = useState<ChannelFilter>('all');
  const query = useChannels(channelQueryStore(filter));
  const update = useUpdateChannel();
  const remove = useDeleteChannel();
  const test = useTestChannel();
  const [editing, setEditing] = useState<NotificationChannel | 'new' | null>(null);
  const [deleting, setDeleting] = useState<NotificationChannel | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const manageable = stores.filter((s) => can('notifications.manage', s.id));
  const storeName = (id: string | null) => (id ? (stores.find((s) => s.id === id)?.name ?? t('common.unknown')) : t('common.orgWide'));
  const rows = useMemo(() => filterChannels(query.data ?? [], filter), [query.data, filter]);

  const runTest = (c: NotificationChannel) => {
    setTestingId(c.id);
    test.mutate(c.id, {
      onSuccess: (res) => (res.ok ? toast.success(t('admin.channels.testOk', { name: c.name })) : toast.error(t('admin.channels.testFailed', { name: c.name }), res.error ?? undefined)),
      onError: (err) => toast.error(t('admin.channels.testFailed', { name: c.name }), errorMessage(err, t)),
      onSettled: () => setTestingId(null),
    });
  };

  return (
    <>
      <PageHeader
        title={t('nav.channels')}
        description={t('admin.channels.description')}
        actions={
          <Button variant="primary" icon="plus" onClick={() => setEditing('new')}>
            {t('admin.channels.add')}
          </Button>
        }
      />
      <Card flush>
        <div className="toolbar" style={{ padding: '16px 20px 0' }}>
          <Field label={t('admin.channels.scopeFilter')}>
            <Select value={filter} onChange={(e) => setFilter(e.target.value as ChannelFilter)}>
              <option value="all">{t('common.all')}</option>
              <option value="org">{t('common.orgWide')}</option>
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {query.isLoading ? (
          <SkeletonTable rows={4} columns={5} />
        ) : !query.data ? (
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        ) : rows.length === 0 ? (
          <EmptyState icon="send" title={t('admin.channels.empty')} description={t('admin.channels.emptyBody')} />
        ) : (
          <div className="table-wrap mt-3">
            <table className="table admin-table">
              <thead>
                <tr>
                  <th>{t('common.name')}</th>
                  <th>{t('admin.channels.channel')}</th>
                  <th>{t('admin.channels.target')}</th>
                  <th>{t('admin.channels.scope')}</th>
                  <th>{t('common.enabled')}</th>
                  <th>{t('admin.common.created')}</th>
                  <th className="sr-only">{t('common.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.id}>
                    <td className="strong">{c.name}</td>
                    <td>
                      <span className="row gap-1">
                        <Icon name={CHANNEL_ICON[c.channel]} size={15} />
                        {t(`enums.channel.${c.channel}`)}
                      </span>
                    </td>
                    <td className="mono text-sm">{c.target_masked}</td>
                    <td>{c.store_id ? storeName(c.store_id) : <Badge tone="outline">{t('common.orgWide')}</Badge>}</td>
                    <td>
                      <Switch
                        label={t('admin.channels.toggle', { name: c.name })}
                        hideLabel
                        checked={c.enabled}
                        disabled={update.isPending}
                        onChange={(enabled) => update.mutate({ id: c.id, body: { enabled } }, { onError: (err) => toast.error(t('admin.channels.saveFailed'), errorMessage(err, t)) })}
                      />
                    </td>
                    <td className="nowrap text-sm">
                      <DateTime value={c.created_at} storeId={c.store_id} format="date" />
                    </td>
                    <td className="admin-cell-actions">
                      <Button size="sm" variant="ghost" icon="send" loading={testingId === c.id} onClick={() => runTest(c)}>
                        {t('admin.channels.test')}
                      </Button>
                      <IconButton size="sm" icon="edit" label={t('admin.channels.editNamed', { name: c.name })} onClick={() => setEditing(c)} />
                      <IconButton size="sm" icon="trash" label={t('admin.channels.deleteNamed', { name: c.name })} onClick={() => setDeleting(c)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing ? <ChannelModal channel={editing === 'new' ? null : editing} stores={manageable} canOrgWide={can('notifications.manage') && manageable.length === stores.length} onClose={() => setEditing(null)} /> : null}
      <ConfirmDialog
        open={deleting !== null}
        title={t('admin.channels.deleteTitle', { name: deleting?.name ?? '' })}
        message={t('admin.channels.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          deleting &&
          remove.mutate(deleting.id, {
            onSuccess: () => {
              toast.success(t('admin.channels.deleted', { name: deleting.name }));
              setDeleting(null);
            },
          })
        }
        onCancel={() => setDeleting(null)}
      />
    </>
  );
}

function ChannelModal({ channel, stores, canOrgWide, onClose }: { channel: NotificationChannel | null; stores: { id: string; name: string }[]; canOrgWide: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const create = useCreateChannel();
  const update = useUpdateChannel();
  const mode = channel ? 'edit' : 'create';
  const [draft, setDraft] = useState<ChannelDraft>(() =>
    channel
      ? { storeId: channel.store_id, channel: channel.channel, name: channel.name, target: '', enabled: channel.enabled }
      : { storeId: stores[0]?.id ?? null, channel: 'telegram', name: '', target: '', enabled: true },
  );
  const [submitted, setSubmitted] = useState(false);
  const issues = validateChannelDraft(draft, mode);
  const set = <K extends keyof ChannelDraft>(key: K, value: ChannelDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const mutation = channel ? update : create;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (issues.name || issues.target) return;
    const done = () => {
      toast.success(channel ? t('admin.channels.updated', { name: draft.name.trim() }) : t('admin.channels.created', { name: draft.name.trim() }));
      onClose();
    };
    if (channel) {
      const body = buildChannelUpdate(channel, draft);
      if (!body) return onClose();
      update.mutate({ id: channel.id, body }, { onSuccess: done });
    } else {
      create.mutate(buildChannelCreate(draft), { onSuccess: done });
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={channel ? t('admin.channels.editTitle') : t('admin.channels.createTitle')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="channel-form" variant="primary" loading={mutation.isPending}>
            {channel ? t('common.saveChanges') : t('common.create')}
          </Button>
        </>
      }
    >
      <form id="channel-form" className="stack" onSubmit={submit} noValidate>
        <Field label={t('admin.channels.scope')}>
          <Select value={draft.storeId ?? ''} disabled={Boolean(channel)} onChange={(e) => set('storeId', e.target.value || null)}>
            {canOrgWide ? <option value="">{t('common.orgWide')}</option> : null}
            {stores.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('admin.channels.channel')}>
          <Select value={draft.channel} disabled={Boolean(channel)} onChange={(e) => set('channel', e.target.value as ChannelKind)}>
            {CHANNEL_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`enums.channel.${k}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('common.name')} required error={submitted && issues.name ? t(`admin.channels.issues.name_${issues.name}`, { max: CHANNEL_NAME_MAX }) : undefined}>
          <Input value={draft.name} maxLength={CHANNEL_NAME_MAX} onChange={(e) => set('name', e.target.value)} placeholder={t('admin.channels.namePlaceholder')} />
        </Field>
        <Field
          label={t('admin.channels.target')}
          required={!channel}
          hint={channel ? t('admin.channels.targetKeep', { current: channel.target_masked }) : t(`rules.actions.help.${draft.channel}`)}
          error={submitted && issues.target ? t(`admin.channels.issues.target_${issues.target}`) : undefined}
        >
          <Input value={draft.target} onChange={(e) => set('target', e.target.value)} placeholder={t(`rules.actions.placeholder.${draft.channel}`)} autoComplete="off" />
        </Field>
        <Switch label={t('common.enabled')} checked={draft.enabled} onChange={(v) => set('enabled', v)} />
        <InlineError error={mutation.error} />
      </form>
    </Modal>
  );
}
