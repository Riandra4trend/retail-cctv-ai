/**
 * Shifts (CV-FR-12): weekly timeline per store (overnight shifts split across midnight, breaks
 * shown as gaps) plus the table that is the primary data view, with create/edit/delete.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useDeleteShift, useShifts, useZones } from '@/api/zones';
import type { Shift } from '@/api/types';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useStaffRoles } from '@/app/useStaffRoles';
import { useMe } from '@/auth/MeProvider';
import { TimezoneNote } from '@/components/misc';
import { Badge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, SkeletonTable } from '@/components/ui/Feedback';
import { Card, Legend, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { normalizeLocalTime } from '@/contracts';
import { formatDuration, NOT_SET, weekdayName } from '@/lib/format';
import { SERIES } from '@/lib/palette';
import { ShiftFormModal } from './ShiftFormModal';
import { DAY_MINUTES, isOvernight, shiftBars, shiftWorkMinutes } from './shiftTimeline';
import './shifts.css';

const DAYS = [0, 1, 2, 3, 4, 5, 6];
const HOURS = [0, 3, 6, 9, 12, 15, 18, 21, 24];

export default function ShiftsPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const toast = useToast();
  const { can } = useMe();
  const { storeId, timezone } = useStoreContext();
  const shiftsQuery = useShifts(storeId);
  const zonesQuery = useZones({ store_id: storeId ?? undefined });
  const { roles } = useStaffRoles(storeId);
  const remove = useDeleteShift();
  const canManage = can('shifts.manage', storeId);
  const [editing, setEditing] = useState<Shift | null | 'new'>(null);
  const [deleting, setDeleting] = useState<Shift | null>(null);

  const shifts = useMemo(() => [...(shiftsQuery.data ?? [])].sort((a, b) => a.start.localeCompare(b.start) || a.name.localeCompare(b.name)), [shiftsQuery.data]);
  const zoneNames = useMemo(() => new Map((zonesQuery.data ?? []).map((z) => [z.id, z.name])), [zonesQuery.data]);
  // Colour by role (few distinct roles, fixed order); bars always carry a text label too.
  const roleColor = useMemo(() => {
    const list = [...new Set(shifts.map((s) => s.role))].sort();
    return new Map(list.map((r, i) => [r, SERIES[i % SERIES.length]!]));
  }, [shifts]);
  const bars = useMemo(() => shifts.flatMap((s) => shiftBars(s).map((bar) => ({ bar, shift: s }))), [shifts]);

  const header = (
    <PageHeader
      title={t('nav.shifts')}
      description={t('shifts.description')}
      actions={
        canManage && storeId ? (
          <Button variant="primary" icon="plus" onClick={() => setEditing('new')}>
            {t('shifts.add')}
          </Button>
        ) : null
      }
    />
  );

  if (!storeId) {
    return (
      <>
        {header}
        <Card>
          <EmptyState icon="store" title={t('shifts.noStore')} />
        </Card>
      </>
    );
  }

  const fmtTime = (v: string) => normalizeLocalTime(v);
  const daysLabel = (days: number[]) =>
    days.length === 7 ? t('shifts.everyDay') : [...days].sort((a, b) => a - b).map((d) => weekdayName(d, lang, 'short')).join(', ');

  return (
    <>
      {header}
      <div className="stack">
        <Card
          title={t('shifts.timeline.title')}
          subtitle={<TimezoneNote timeZone={timezone} />}
          actions={roleColor.size > 0 ? <Legend items={[...roleColor].map(([role, color]) => ({ label: role, color }))} /> : null}
        >
          {shiftsQuery.isLoading ? (
            <SkeletonTable rows={7} columns={1} />
          ) : (
            <div className="shift-timeline" role="img" aria-label={t('shifts.timeline.summary', { count: shifts.length })}>
              <div className="shift-timeline__row shift-timeline__axis" aria-hidden="true">
                <span />
                <div className="shift-timeline__track">
                  {HOURS.map((h) => (
                    <span key={h} className="shift-timeline__tick" style={{ left: `${(h / 24) * 100}%` }}>
                      {String(h).padStart(2, '0')}
                    </span>
                  ))}
                </div>
              </div>
              {DAYS.map((day) => {
                const dayBars = bars.filter((b) => b.bar.day === day);
                return (
                  <div key={day} className="shift-timeline__row">
                    <span className="shift-timeline__day">{weekdayName(day, lang, 'short')}</span>
                    <div className="shift-timeline__track">
                      {HOURS.slice(1, -1).map((h) => (
                        <span key={h} className="shift-timeline__grid" style={{ left: `${(h / 24) * 100}%` }} aria-hidden="true" />
                      ))}
                      {dayBars.map(({ bar, shift }, i) => {
                        const lanes = Math.max(1, dayBars.length);
                        const color = roleColor.get(shift.role) ?? SERIES[0];
                        return (
                          <div
                            key={`${shift.id}-${i}`}
                            className={['shift-timeline__bar', !shift.active && 'is-inactive', bar.continuesFromPrev && 'from-prev', bar.continuesToNext && 'to-next']
                              .filter(Boolean)
                              .join(' ')}
                            style={{
                              left: `${(bar.start / DAY_MINUTES) * 100}%`,
                              width: `${((bar.end - bar.start) / DAY_MINUTES) * 100}%`,
                              top: `${(i / lanes) * 100}%`,
                              height: `${100 / lanes}%`,
                              ['--bar-color' as string]: color,
                            }}
                            title={`${shift.name} · ${shift.role} · ${fmtTime(shift.start)}–${fmtTime(shift.end)} · ${t('shifts.requiredShort', { count: shift.required_staff })}`}
                          >
                            {bar.breaks.map((b, j) => (
                              <span
                                key={j}
                                className="shift-timeline__break"
                                style={{ left: `${((b.start - bar.start) / (bar.end - bar.start)) * 100}%`, width: `${((b.end - b.start) / (bar.end - bar.start)) * 100}%` }}
                              />
                            ))}
                            <span className="shift-timeline__label truncate">{shift.name}</span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>

        <Card title={t('shifts.table.title')} flush>
          {shiftsQuery.isLoading ? (
            <SkeletonTable rows={4} columns={6} />
          ) : shiftsQuery.isError && !shiftsQuery.data ? (
            <ErrorState error={shiftsQuery.error} onRetry={() => void shiftsQuery.refetch()} />
          ) : shifts.length === 0 ? (
            <EmptyState
              icon="shifts"
              title={t('shifts.empty.title')}
              description={t('shifts.empty.body')}
              action={
                canManage ? (
                  <Button variant="primary" icon="plus" onClick={() => setEditing('new')}>
                    {t('shifts.add')}
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('common.name')}</th>
                    <th>{t('shifts.form.role')}</th>
                    <th>{t('common.zones')}</th>
                    <th>{t('shifts.form.days')}</th>
                    <th>{t('shifts.table.time')}</th>
                    <th>{t('shifts.form.breaks')}</th>
                    <th className="num">{t('shifts.form.requiredStaff')}</th>
                    <th>{t('common.status')}</th>
                    {canManage ? <th className="sr-only">{t('common.actions')}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {shifts.map((s) => (
                    <tr key={s.id}>
                      <td className="strong">{s.name}</td>
                      <td>{s.role}</td>
                      <td>{s.zone_ids.map((id) => zoneNames.get(id) ?? t('common.unknown')).join(', ')}</td>
                      <td>{daysLabel(s.days)}</td>
                      <td className="nowrap">
                        {fmtTime(s.start)}–{fmtTime(s.end)}{' '}
                        {isOvernight(s.start, s.end) ? (
                          <Badge tone="info" size="sm" icon="moon">
                            {t('shifts.overnight')}
                          </Badge>
                        ) : null}
                        <div className="text-xs muted">{t('shifts.table.worked', { duration: formatDuration(shiftWorkMinutes(s) * 60, lang) })}</div>
                      </td>
                      <td className="text-sm">{s.breaks.length ? s.breaks.map((b) => `${fmtTime(b.start)}–${fmtTime(b.end)}`).join(', ') : NOT_SET}</td>
                      <td className="num">{s.required_staff}</td>
                      <td>{s.active ? <Badge tone="success">{t('common.enabled')}</Badge> : <Badge tone="outline">{t('common.disabled')}</Badge>}</td>
                      {canManage ? (
                        <td className="nowrap">
                          <IconButton icon="edit" size="sm" label={t('shifts.editNamed', { name: s.name })} onClick={() => setEditing(s)} />
                          <IconButton icon="trash" size="sm" label={t('shifts.deleteNamed', { name: s.name })} onClick={() => setDeleting(s)} />
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <ShiftFormModal
        open={editing !== null}
        shift={editing === 'new' ? null : editing}
        storeId={storeId}
        zones={zonesQuery.data ?? []}
        roles={roles}
        onClose={() => setEditing(null)}
      />
      <ConfirmDialog
        open={deleting !== null}
        title={t('shifts.deleteTitle', { name: deleting?.name ?? '' })}
        message={t('shifts.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          deleting &&
          remove.mutate(
            { id: deleting.id, storeId },
            {
              onSuccess: () => {
                toast.success(t('shifts.toast.deleted', { name: deleting.name }));
                setDeleting(null);
              },
            },
          )
        }
        onCancel={() => setDeleting(null)}
      />
    </>
  );
}
