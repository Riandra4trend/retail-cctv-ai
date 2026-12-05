/** Audit log (CV-FR-101): every clip view, export, live view and configuration change. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useAuditLogs, useUsers } from '@/api/admin';
import type { AuditLog } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { DateRangePicker } from '@/components/DateRangePicker';
import { DateTime } from '@/components/DateTime';
import { LoadMore } from '@/components/misc';
import { MultiSelect } from '@/components/MultiSelect';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input, Select } from '@/components/ui/Form';
import { Card, DescriptionList, PageHeader } from '@/components/ui/Layout';
import { Drawer } from '@/components/ui/Modal';
import { presetRange, type DateRange } from '@/lib/dateRange';
import { NOT_SET } from '@/lib/format';
import { JsonViewer } from './components/JsonViewer';
import { useOrgPermission } from './components/useOrgPermission';
import { AUDIT_ACTIONS, AUDIT_RESOURCE_TYPES, auditActionKey, auditResourcePath, buildAuditFilters, isKnownAuditAction, isUuid, type AuditFilterForm } from './utils/audit';
import './admin.css';

export default function AuditLogPage() {
  const { t } = useTranslation();
  const { stores, timezone, timezoneOf } = useStoreContext();
  const canListUsers = useOrgPermission()('users.manage');
  const users = useUsers('', { enabled: canListUsers });
  const [range, setRange] = useState<DateRange>(() => presetRange('last_7d', timezone));
  const [form, setForm] = useState<AuditFilterForm>({ userId: '', actions: [], otherActions: '', resourceType: '', storeId: '', from: range.from, to: range.to });
  const [selected, setSelected] = useState<AuditLog | null>(null);
  const filters = useMemo(() => buildAuditFilters({ ...form, from: range.from, to: range.to }), [form, range]);
  const logs = useAuditLogs(filters);
  const items = logs.data?.pages.flatMap((p) => p.items) ?? [];
  const set = <K extends keyof AuditFilterForm>(key: K, value: AuditFilterForm[K]) => setForm((f) => ({ ...f, [key]: value }));
  const actionLabel = (action: string) => (isKnownAuditAction(action) ? t(`admin.audit.actions.${auditActionKey(action)}`) : action);
  const userIdInvalid = !canListUsers && form.userId.trim() !== '' && !isUuid(form.userId.trim());

  return (
    <>
      <PageHeader title={t('nav.audit')} description={t('admin.audit.description')} />
      <Card flush>
        <div className="toolbar admin-filters" style={{ padding: '16px 20px 0' }}>
          {canListUsers ? (
            <Field label={t('admin.audit.user')}>
              <Select value={form.userId} onChange={(e) => set('userId', e.target.value)}>
                <option value="">{t('admin.audit.allUsers')}</option>
                {(users.data ?? []).map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.email}
                  </option>
                ))}
              </Select>
            </Field>
          ) : (
            <Field label={t('admin.audit.userId')} error={userIdInvalid ? t('admin.audit.userIdInvalid') : undefined}>
              <Input value={form.userId} onChange={(e) => set('userId', e.target.value)} placeholder="00000000-0000-…" />
            </Field>
          )}
          <MultiSelect
            label={t('admin.audit.action')}
            placeholder={t('admin.audit.allActions')}
            options={AUDIT_ACTIONS.map((a) => ({ value: a, label: actionLabel(a), searchText: `${a} ${actionLabel(a)}`, hint: a }))}
            value={[...form.actions]}
            onChange={(v) => set('actions', v)}
          />
          <Field label={t('admin.audit.otherActions')} hint={t('admin.audit.otherActionsHint')}>
            <Input value={form.otherActions} onChange={(e) => set('otherActions', e.target.value)} placeholder="rule.update, user.*" />
          </Field>
          <Field label={t('admin.audit.resourceType')}>
            <Select value={form.resourceType} onChange={(e) => set('resourceType', e.target.value)}>
              <option value="">{t('common.all')}</option>
              {AUDIT_RESOURCE_TYPES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('common.store')}>
            <Select value={form.storeId} onChange={(e) => set('storeId', e.target.value)}>
              <option value="">{t('common.all')}</option>
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          </Field>
          <DateRangePicker value={range} onChange={setRange} timeZone={timezone} />
        </div>
        {logs.isLoading ? (
          <SkeletonTable rows={8} columns={6} />
        ) : !logs.data ? (
          <ErrorState error={logs.error} onRetry={() => void logs.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon="audit" title={t('admin.audit.empty')} />
        ) : (
          <>
            <div className="table-wrap mt-3">
              <table className="table admin-table table--compact">
                <thead>
                  <tr>
                    <th>{t('common.time')}</th>
                    <th>{t('admin.audit.user')}</th>
                    <th>{t('admin.audit.action')}</th>
                    <th>{t('admin.audit.resource')}</th>
                    <th>{t('common.store')}</th>
                    <th>{t('admin.audit.ip')}</th>
                    <th className="sr-only">{t('common.details')}</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((log) => (
                    <tr key={log.id}>
                      <td className="nowrap">
                        <DateTime value={log.at} timeZone={timezoneOf(log.store_id)} format="datetime-seconds" />
                      </td>
                      <td>{log.user_email ?? t('admin.audit.system')}</td>
                      <td>
                        <Badge tone="outline" className="mono">
                          {actionLabel(log.action)}
                        </Badge>
                      </td>
                      <td className="text-sm">
                        {log.resource_type}
                        {log.resource_id ? <span className="mono faint"> · {log.resource_id.slice(0, 8)}</span> : null}
                      </td>
                      <td className="text-sm">{log.store_id ? (stores.find((s) => s.id === log.store_id)?.name ?? log.store_id.slice(0, 8)) : NOT_SET}</td>
                      <td className="mono text-xs">{log.ip ?? NOT_SET}</td>
                      <td>
                        <Button size="sm" variant="ghost" onClick={() => setSelected(log)}>
                          {t('common.details')}
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <LoadMore hasMore={Boolean(logs.hasNextPage)} loading={logs.isFetchingNextPage} onLoadMore={() => void logs.fetchNextPage()} count={items.length} />
          </>
        )}
      </Card>
      <Drawer open={selected !== null} onClose={() => setSelected(null)} title={selected ? actionLabel(selected.action) : ''}>
        {selected ? (
          <div className="stack">
            <DescriptionList
              items={[
                { label: t('common.time'), value: <DateTime value={selected.at} timeZone={timezoneOf(selected.store_id)} format="datetime-seconds" /> },
                { label: t('admin.audit.user'), value: selected.user_email ?? t('admin.audit.system') },
                { label: t('admin.audit.action'), value: <span className="mono">{selected.action}</span> },
                {
                  label: t('admin.audit.resource'),
                  value: (() => {
                    const path = auditResourcePath(selected.resource_type, selected.resource_id);
                    const text = `${selected.resource_type}${selected.resource_id ? ` · ${selected.resource_id}` : ''}`;
                    return path ? <Link to={path}>{text}</Link> : <span className="break-all">{text}</span>;
                  })(),
                },
                { label: t('common.store'), value: selected.store_id ? (stores.find((s) => s.id === selected.store_id)?.name ?? selected.store_id) : NOT_SET },
                { label: t('admin.audit.ip'), value: selected.ip ?? NOT_SET },
                { label: t('admin.audit.userAgent'), value: <span className="text-xs break-all">{selected.user_agent ?? NOT_SET}</span> },
              ]}
            />
            <JsonViewer value={selected.details} label={t('admin.audit.details')} />
          </div>
        ) : null}
      </Drawer>
    </>
  );
}
