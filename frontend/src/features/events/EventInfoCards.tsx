/** Event metadata (CV-FR-83) and alert delivery log for the event detail page. */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useRuleCatalog } from '@/api/rules';
import type { EventDetail, ISODate } from '@/api/types';
import { useLanguage } from '@/app/language';
import { DateTime } from '@/components/DateTime';
import { DeliveryStatusBadge } from '@/components/status';
import { EmptyState } from '@/components/ui/Feedback';
import { Card, DescriptionList } from '@/components/ui/Layout';
import { EMPTY, formatDuration, formatLatency, formatNumber, formatRatio } from '@/lib/format';
import { findMetric } from '@/lib/ruleBuilder';
import { eventTypeLabel, formatEventValue, formatMetricNumber, humanizeKey, isFalsePositiveReason, type ValueLabels } from './eventFormat';

function useValueLabels(): ValueLabels {
  const { t } = useTranslation();
  return {
    yes: t('common.yes'),
    no: t('common.no'),
    unit: (unit) => {
      if (unit === 'people') return t('common.people');
      if (unit === 'people/m2') return t('events.detail.unitPeoplePerM2');
      return unit;
    },
    enumValue: (value) => t(`enums.activityState.${value}`, { defaultValue: humanizeKey(value) }),
  };
}

function Actor({ name, at, storeId }: { name: string | null; at: ISODate | null; storeId: string }) {
  const { t } = useTranslation();
  if (!at) return <>{EMPTY}</>;
  return (
    <span>
      {name ?? t('events.detail.unknownUser')}
      <span className="muted"> · </span>
      <DateTime value={at} storeId={storeId} format="datetime-seconds" />
    </span>
  );
}

export function EventMetadataCard({ event }: { event: EventDetail }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const catalog = useRuleCatalog();
  const labels = useValueLabels();
  const metrics = catalog.data?.metrics;
  const unit = findMetric(metrics ?? [], event.type)?.unit ?? null;
  const at = (value: ISODate | null): ReactNode => (value ? <DateTime value={value} storeId={event.store_id} format="datetime-seconds" /> : EMPTY);

  const subject = t(`enums.subject.${event.subject}`, { defaultValue: humanizeKey(event.subject) });
  const role = event.subject_role ? t(`enums.personRole.${event.subject_role}`) : null;
  const reason = event.false_positive_reason;
  const technical = {
    ...(event.bbox ? { bbox: event.bbox } : {}),
    ...event.attributes,
  };
  const hasTechnical = Object.keys(technical).length > 0;

  const items: { label: ReactNode; value: ReactNode; hidden?: boolean }[] = [
    { label: t('common.store'), value: event.store_name },
    { label: t('common.camera'), value: event.camera_name ?? EMPTY },
    {
      label: t('common.zone'),
      value: event.zone_name
        ? event.zone_version !== null
          ? t('events.detail.zoneWithVersion', { name: event.zone_name, version: event.zone_version })
          : event.zone_name
        : EMPTY,
    },
    {
      label: t('events.detail.rule'),
      value: event.rule_id && event.rule_name ? <Link to={`/rules/${encodeURIComponent(event.rule_id)}`}>{event.rule_name}</Link> : (event.rule_name ?? EMPTY),
    },
    { label: t('common.type'), value: eventTypeLabel(event.type, metrics, lang) },
    { label: t('events.detail.subject'), value: role ? `${subject} · ${role}` : subject },
    { label: t('events.detail.trackId'), value: event.track_id ? <span className="mono">{event.track_id}</span> : EMPTY },
    { label: t('events.detail.personId'), value: <span className="mono">{event.person_id}</span>, hidden: !event.person_id },
    { label: t('events.detail.startedAt'), value: at(event.started_at) },
    { label: t('events.detail.triggeredAt'), value: at(event.triggered_at) },
    { label: t('events.detail.endedAt'), value: at(event.ended_at) },
    { label: t('common.duration'), value: formatDuration(event.duration_seconds, lang) },
    { label: t('events.detail.confidence'), value: formatRatio(event.confidence, lang) },
    { label: t('events.detail.value'), value: formatEventValue(event.value, unit, lang, labels) },
    { label: t('events.detail.threshold'), value: formatEventValue(event.threshold, unit, lang, labels) },
    { label: t('events.detail.peakValue'), value: formatMetricNumber(event.peak_value, unit, lang, labels), hidden: event.peak_value === null },
    { label: t('events.detail.receivedAt'), value: at(event.received_at) },
    { label: t('events.detail.acknowledged'), value: <Actor name={event.acknowledged_by} at={event.acknowledged_at} storeId={event.store_id} /> },
    { label: t('events.detail.resolved'), value: <Actor name={event.resolved_by} at={event.resolved_at} storeId={event.store_id} /> },
    {
      label: t('events.detail.falsePositiveReason'),
      value: isFalsePositiveReason(reason) ? t(`events.fpReasons.${reason}`) : (reason ?? EMPTY),
      hidden: !reason,
    },
  ];

  return (
    <Card title={t('events.detail.metadataTitle')}>
      <DescriptionList items={items} />
      {hasTechnical ? (
        <details className="events-technical mt-4">
          <summary>{t('events.detail.technical')}</summary>
          <pre className="code-block mt-2">{JSON.stringify(technical, null, 2)}</pre>
        </details>
      ) : null}
    </Card>
  );
}

export function AlertDeliveriesCard({ event }: { event: EventDetail }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const alerts = [...event.alerts].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));

  return (
    <Card title={t('events.deliveries.title')} subtitle={t('events.deliveries.subtitle')} flush>
      {alerts.length === 0 ? (
        <EmptyState compact icon="send" title={t('events.deliveries.empty')} />
      ) : (
        <div className="table-wrap">
          <table className="table table--compact">
            <thead>
              <tr>
                <th scope="col">{t('events.deliveries.kind')}</th>
                <th scope="col">{t('events.deliveries.channel')}</th>
                <th scope="col">{t('events.deliveries.target')}</th>
                <th scope="col">{t('common.status')}</th>
                <th scope="col" className="num">
                  {t('events.deliveries.attempts')}
                </th>
                <th scope="col" className="num">
                  {t('events.deliveries.latency')}
                </th>
                <th scope="col">{t('events.deliveries.sentAt')}</th>
                <th scope="col">{t('events.deliveries.lastError')}</th>
              </tr>
            </thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.id}>
                  <td className="nowrap">{t(`events.deliveries.kinds.${a.kind}`)}</td>
                  <td className="nowrap">{t(`enums.channel.${a.channel}`)}</td>
                  <td className="mono text-xs">{a.target_masked ?? EMPTY}</td>
                  <td>
                    <DeliveryStatusBadge status={a.status} size="sm" />
                  </td>
                  <td className="num">{formatNumber(a.attempts, lang)}</td>
                  <td className="num">{formatLatency(a.latency_ms, lang)}</td>
                  <td className="nowrap">
                    <DateTime value={a.sent_at} storeId={event.store_id} format="datetime-seconds" />
                  </td>
                  <td className="events-error-cell">{a.last_error ? <span title={a.last_error}>{a.last_error}</span> : EMPTY}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
