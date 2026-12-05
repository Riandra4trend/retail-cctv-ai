/** Training dataset (CV-FR-85): false positives and label corrections; status edits and CVAT/COCO export. */
import { useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { listDatasetItems, useDatasetItems, useExportDataset, useUpdateDatasetItem } from '@/api/admin';
import type { DatasetFilters, DatasetItem, DatasetSource, DatasetStatus } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { DateTime } from '@/components/DateTime';
import { LoadMore } from '@/components/misc';
import { Badge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input, Select, Textarea } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card, PageHeader } from '@/components/ui/Layout';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { triggerDownload } from '@/lib/download';
import { errorMessage } from '@/lib/errors';
import { NOT_SET } from '@/lib/format';
import { collectDatasetIds, DATASET_EXPORT_PAGE_SIZE, DATASET_FORMATS, selectionState, setMany, toggleInSet, type DatasetFormat } from './utils/dataset';
import './admin.css';

const STATUSES: DatasetStatus[] = ['pending', 'exported', 'discarded'];
const SOURCES: DatasetSource[] = ['false_positive', 'role_correction', 'manual'];

export default function DatasetPage() {
  const { t } = useTranslation();
  const toast = useToast();
  const { stores } = useStoreContext();
  const [filters, setFilters] = useState<DatasetFilters>({ status: 'pending' });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [format, setFormat] = useState<DatasetFormat>('cvat_video');
  const [editing, setEditing] = useState<DatasetItem | null>(null);
  const [exporting, setExporting] = useState(false);
  const items = useDatasetItems(filters);
  const update = useUpdateDatasetItem();
  const exportMutation = useExportDataset();
  const list = useMemo(() => items.data?.pages.flatMap((p) => p.items) ?? [], [items.data]);
  const visibleIds = list.map((i) => i.id);
  const selection = selectionState(selected, visibleIds);
  const storeName = (id: string) => stores.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  const changeFilter = (patch: Partial<DatasetFilters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    setSelected(new Set());
  };

  const runExport = async () => {
    setExporting(true);
    try {
      let ids = [...selected];
      if (ids.length === 0) {
        const all = await collectDatasetIds((cursor) => listDatasetItems(filters, cursor, DATASET_EXPORT_PAGE_SIZE));
        ids = all.ids;
        if (all.truncated) toast.warning(t('admin.dataset.truncated', { count: ids.length }));
      }
      if (ids.length === 0) {
        toast.info(t('admin.dataset.nothingToExport'));
        return;
      }
      const res = await exportMutation.mutateAsync({ item_ids: ids, format });
      triggerDownload(res.url);
      toast.success(t('admin.dataset.exported', { count: res.count }));
      setSelected(new Set());
    } catch (err) {
      toast.error(t('admin.dataset.exportFailed'), errorMessage(err, t));
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <PageHeader title={t('nav.dataset')} description={t('admin.dataset.description')} />
      <Card flush>
        <div className="toolbar admin-filters" style={{ padding: '16px 20px 0' }}>
          <Field label={t('common.status')}>
            <Select value={filters.status ?? ''} onChange={(e) => changeFilter({ status: (e.target.value || undefined) as DatasetStatus | undefined })}>
              <option value="">{t('common.all')}</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {t(`enums.datasetStatus.${s}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('common.source')}>
            <Select value={filters.source ?? ''} onChange={(e) => changeFilter({ source: (e.target.value || undefined) as DatasetSource | undefined })}>
              <option value="">{t('common.all')}</option>
              {SOURCES.map((s) => (
                <option key={s} value={s}>
                  {t(`enums.datasetSource.${s}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('common.store')}>
            <Select value={filters.store_id ?? ''} onChange={(e) => changeFilter({ store_id: e.target.value || undefined })}>
              <option value="">{t('common.all')}</option>
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          </Field>
          <div className="admin-toolbar-end row-wrap" style={{ alignItems: 'flex-end' }}>
            <Field label={t('admin.dataset.format')}>
              <Select value={format} onChange={(e) => setFormat(e.target.value as DatasetFormat)}>
                {DATASET_FORMATS.map((f) => (
                  <option key={f} value={f}>
                    {t(`admin.dataset.formats.${f}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <Button variant="primary" icon="download" loading={exporting} onClick={() => void runExport()}>
              {selected.size > 0 ? t('admin.dataset.exportSelected', { count: selected.size }) : t('admin.dataset.exportAll')}
            </Button>
          </div>
        </div>
        {items.isLoading ? (
          <SkeletonTable rows={6} columns={6} />
        ) : !items.data ? (
          <ErrorState error={items.error} onRetry={() => void items.refetch()} />
        ) : list.length === 0 ? (
          <EmptyState icon="database" title={t('admin.dataset.empty')} description={t('admin.dataset.emptyBody')} />
        ) : (
          <>
            <div className="table-wrap mt-3">
              <table className="table table--compact admin-table">
                <thead>
                  <tr>
                    <th className="admin-cell-check">
                      <input
                        type="checkbox"
                        aria-label={t('admin.dataset.selectAll')}
                        checked={selection === 'all'}
                        ref={(el) => {
                          if (el) el.indeterminate = selection === 'some';
                        }}
                        onChange={(e) => setSelected((s) => setMany(s, visibleIds, e.target.checked))}
                      />
                    </th>
                    <th>{t('admin.common.created')}</th>
                    <th>{t('common.source')}</th>
                    <th>{t('admin.dataset.label')}</th>
                    <th>{t('admin.dataset.event')}</th>
                    <th>{t('common.store')}</th>
                    <th>{t('admin.dataset.media')}</th>
                    <th>{t('common.status')}</th>
                    <th className="sr-only">{t('common.actions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((item) => (
                    <tr key={item.id} className={selected.has(item.id) ? 'is-selected' : undefined}>
                      <td className="admin-cell-check">
                        <input type="checkbox" aria-label={t('admin.dataset.selectItem', { label: item.label })} checked={selected.has(item.id)} onChange={() => setSelected((s) => toggleInSet(s, item.id))} />
                      </td>
                      <td className="nowrap text-sm">
                        <DateTime value={item.created_at} storeId={item.store_id} />
                      </td>
                      <td>
                        <Badge tone="outline" size="sm">
                          {t(`enums.datasetSource.${item.source}`)}
                        </Badge>
                      </td>
                      <td>
                        <div className="strong">{item.label}</div>
                        {item.notes ? <div className="text-xs muted">{item.notes}</div> : null}
                      </td>
                      <td>{item.event_id ? <Link to={`/events/${item.event_id}`}>{t('admin.dataset.openEvent')}</Link> : NOT_SET}</td>
                      <td className="text-sm">{storeName(item.store_id)}</td>
                      <td className="text-xs">
                        <span className="row gap-1">
                          <Icon name={item.has_clip ? 'film' : 'minus'} size={13} /> {item.has_clip ? t('admin.dataset.clip') : t('admin.dataset.noClip')}
                        </span>
                        <span className="row gap-1">
                          <Icon name={item.has_snapshot ? 'image' : 'minus'} size={13} /> {item.has_snapshot ? t('admin.dataset.snapshot') : t('admin.dataset.noSnapshot')}
                        </span>
                      </td>
                      <td>
                        <Select
                          selectSize="sm"
                          aria-label={t('admin.dataset.statusFor', { label: item.label })}
                          value={item.status}
                          disabled={update.isPending}
                          onChange={(e) => update.mutate({ id: item.id, body: { status: e.target.value as DatasetStatus } }, { onError: (err) => toast.error(t('admin.dataset.saveFailed'), errorMessage(err, t)) })}
                        >
                          {STATUSES.map((s) => (
                            <option key={s} value={s}>
                              {t(`enums.datasetStatus.${s}`)}
                            </option>
                          ))}
                        </Select>
                      </td>
                      <td>
                        <IconButton size="sm" icon="edit" label={t('admin.dataset.editNamed', { label: item.label })} onClick={() => setEditing(item)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <LoadMore hasMore={Boolean(items.hasNextPage)} loading={items.isFetchingNextPage} onLoadMore={() => void items.fetchNextPage()} count={list.length} />
          </>
        )}
      </Card>
      {editing ? <DatasetItemModal item={editing} onClose={() => setEditing(null)} /> : null}
    </>
  );
}

function DatasetItemModal({ item, onClose }: { item: DatasetItem; onClose: () => void }) {
  const { t } = useTranslation();
  const update = useUpdateDatasetItem();
  const [label, setLabel] = useState(item.label);
  const [notes, setNotes] = useState(item.notes ?? '');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!label.trim()) return;
    update.mutate({ id: item.id, body: { label: label.trim(), notes: notes.trim() || null } }, { onSuccess: onClose });
  };
  return (
    <Modal
      open
      onClose={onClose}
      title={t('admin.dataset.editTitle')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="dataset-form" variant="primary" loading={update.isPending} disabled={!label.trim()}>
            {t('common.saveChanges')}
          </Button>
        </>
      }
    >
      <form id="dataset-form" className="stack" onSubmit={submit}>
        <Field label={t('admin.dataset.label')} required hint={t('admin.dataset.labelHint')}>
          <Input value={label} maxLength={200} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Field label={t('admin.dataset.notes')}>
          <Textarea rows={3} value={notes} maxLength={2000} onChange={(e) => setNotes(e.target.value)} />
        </Field>
        <InlineError error={update.error} />
      </form>
    </Modal>
  );
}
