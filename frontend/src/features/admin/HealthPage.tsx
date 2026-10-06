/** System health (health.view): edge boxes, outboxes, cameras and alert latency per store. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useHealthCameras, useHealthOverview } from '@/api/admin';
import { useLanguage } from '@/app/language';
import { useMe } from '@/auth/MeProvider';
import { RelativeTime } from '@/components/DateTime';
import { Badge, CameraStatusBadge, EdgeStatusBadge, HealthFlagBadges } from '@/components/status';
import { EmptyState, ErrorState, SkeletonBlock, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Select } from '@/components/ui/Form';
import { Card, DescriptionList, KpiCard, PageHeader } from '@/components/ui/Layout';
import { EMPTY, formatDuration, formatLatency, formatNumber, formatRatio } from '@/lib/format';
import { cameraNeedsAttention, healthTotals, isOutboxStale, latencyWithinGoal, sortCameraHealth } from './utils/health';
import './admin.css';

export default function HealthPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { me, storesWith } = useMe();
  const allowed = useMemo(() => storesWith('health.view'), [storesWith]);
  const [filter, setFilter] = useState('');
  const storeIds = filter ? [filter] : allowed;
  const overview = useHealthOverview(storeIds, { enabled: storeIds.length > 0 });
  const cameras = useHealthCameras(storeIds, { enabled: storeIds.length > 0 });
  const totals = overview.data ? healthTotals(overview.data.stores) : null;
  const latencyOk = latencyWithinGoal(overview.data?.alert_latency_p95_ms);
  const cameraRows = useMemo(() => sortCameraHealth(cameras.data ?? []), [cameras.data]);

  return (
    <>
      <PageHeader
        title={t('nav.health')}
        description={t('admin.health.description')}
        actions={
          overview.dataUpdatedAt ? (
            <span className="text-xs muted">
              {t('admin.health.updated')} <RelativeTime value={new Date(overview.dataUpdatedAt).toISOString()} />
            </span>
          ) : null
        }
      />
      <div className="stack">
        <div className="toolbar">
          <Field label={t('common.store')}>
            <Select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="">{t('admin.health.allStores')}</option>
              {me.stores
                .filter((s) => allowed.includes(s.id))
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
            </Select>
          </Field>
        </div>
        {storeIds.length === 0 ? (
          <EmptyState icon="store" title={t('admin.health.noStores')} />
        ) : overview.isLoading ? (
          <Card>
            <SkeletonBlock lines={4} />
          </Card>
        ) : !overview.data || !totals ? (
          <Card>
            <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />
          </Card>
        ) : (
          <>
            <div className="grid-4">
              <KpiCard icon="server" label={t('admin.health.edgesOnline')} value={`${totals.edgesOnline} / ${totals.stores}`} live />
              <KpiCard
                icon="cctv"
                label={t('admin.health.camerasOnline')}
                value={`${totals.cameras.online} / ${totals.cameras.total}`}
                meta={t('admin.health.cameraBreakdown', { degraded: totals.cameras.degraded, offline: totals.cameras.offline })}
                live
              />
              <KpiCard
                icon="zap"
                label={t('admin.health.latency')}
                value={formatLatency(overview.data.alert_latency_p95_ms, lang)}
                meta={latencyOk === null ? t('admin.health.noLatency') : latencyOk ? t('admin.health.latencyOk') : t('admin.health.latencyBad')}
              />
              <KpiCard icon="clock" label={t('admin.health.ingestLag')} value={overview.data.ingest_lag_seconds === null ? EMPTY : formatDuration(overview.data.ingest_lag_seconds, lang)} meta={t('admin.health.staleOutboxes', { count: totals.staleOutboxes })} />
            </div>
            <div className="admin-health-grid">
              {overview.data.stores.map((s) => (
                <Card key={s.store_id} title={s.store_name} actions={<EdgeStatusBadge status={s.edge?.status ?? 'never'} />}>
                  <DescriptionList
                    items={[
                      { label: t('admin.health.lastSeen'), value: <RelativeTime value={s.last_seen_at} storeId={s.store_id} /> },
                      {
                        label: t('admin.health.outbox'),
                        value: (
                          <span className="row gap-1">
                            {s.outbox_depth === null ? EMPTY : formatNumber(s.outbox_depth, lang)}
                            {s.outbox_oldest_age_seconds ? <span className="text-xs muted">· {formatDuration(s.outbox_oldest_age_seconds, lang)}</span> : null}
                            {isOutboxStale(s.outbox_oldest_age_seconds) ? (
                              <Badge tone="warning" size="sm" icon="alert">
                                {t('admin.health.stale')}
                              </Badge>
                            ) : null}
                          </span>
                        ),
                      },
                      { label: t('admin.health.cameras'), value: t('admin.health.cameraCounts', { online: s.cameras.online, degraded: s.cameras.degraded, offline: s.cameras.offline }) },
                      { label: t('admin.health.version'), value: s.edge?.version ?? EMPTY },
                      { label: t('admin.health.pipelineFps'), value: s.edge?.health?.pipeline_fps === null || s.edge?.health?.pipeline_fps === undefined ? EMPTY : formatNumber(s.edge.health.pipeline_fps, lang, { maximumFractionDigits: 1 }) },
                      { label: t('admin.health.configError'), value: s.edge?.health?.config_error ?? '', hidden: !s.edge?.health?.config_error },
                    ]}
                  />
                </Card>
              ))}
            </div>
          </>
        )}
        <Card title={t('admin.health.cameraTable')} flush>
          {cameras.isLoading ? (
            <SkeletonTable rows={5} columns={8} />
          ) : !cameras.data ? (
            <ErrorState error={cameras.error} onRetry={() => void cameras.refetch()} compact />
          ) : cameraRows.length === 0 ? (
            <EmptyState compact icon="camera" title={t('admin.health.noCameras')} />
          ) : (
            <div className="table-wrap">
              <table className="table table--compact admin-table">
                <thead>
                  <tr>
                    <th>{t('common.camera')}</th>
                    <th>{t('common.store')}</th>
                    <th>{t('common.status')}</th>
                    <th className="num">{t('admin.health.fps')}</th>
                    <th>{t('cameras.fields.resolution')}</th>
                    <th>{t('cameras.fields.lastFrame')}</th>
                    <th>{t('cameras.health.flags')}</th>
                    <th className="num">{t('cameras.health.brightness')}</th>
                    <th className="num">{t('cameras.health.sharpness')}</th>
                    <th className="num">{t('cameras.health.drift')}</th>
                    <th className="num">{t('cameras.health.reconnects')}</th>
                    <th>{t('cameras.health.error')}</th>
                  </tr>
                </thead>
                <tbody>
                  {cameraRows.map((r) => (
                    <tr key={r.camera_id} className={cameraNeedsAttention(r) ? 'is-highlight' : undefined}>
                      <td>
                        <Link to={`/cameras/${r.camera_id}?tab=health`}>{r.camera_name}</Link>
                      </td>
                      <td className="text-sm">{r.store_name}</td>
                      <td>
                        <CameraStatusBadge status={r.status} size="sm" />
                      </td>
                      <td className="num">
                        {r.input_fps === null ? EMPTY : formatNumber(r.input_fps, lang, { maximumFractionDigits: 1 })} / {r.analysis_fps === null ? EMPTY : formatNumber(r.analysis_fps, lang, { maximumFractionDigits: 1 })}
                      </td>
                      <td className="nowrap">{r.width && r.height ? `${r.width}×${r.height}` : EMPTY}</td>
                      <td className="nowrap">
                        <RelativeTime value={r.last_frame_at} storeId={r.store_id} />
                      </td>
                      <td>{r.flags.length ? <HealthFlagBadges flags={r.flags} /> : EMPTY}</td>
                      <td className="num">{r.brightness === null ? EMPTY : formatNumber(r.brightness, lang)}</td>
                      <td className="num">{r.sharpness === null ? EMPTY : formatNumber(r.sharpness, lang)}</td>
                      <td className="num">{r.drift_score === null ? EMPTY : formatRatio(r.drift_score, lang)}</td>
                      <td className="num">{formatNumber(r.reconnects, lang)}</td>
                      <td className="text-xs admin-cell-error">{r.error ?? ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
