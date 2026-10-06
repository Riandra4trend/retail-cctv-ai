/** Version history of a zone (CV-FR-14) with an on-frame preview of older geometry. */
import { useTranslation } from 'react-i18next';
import { useZoneVersions } from '@/api/zones';
import type { UUID } from '@/api/types';
import { DateTime } from '@/components/DateTime';
import { Badge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { ErrorState, SkeletonBlock } from '@/components/ui/Feedback';
import { Card } from '@/components/ui/Layout';
import type { VersionPreview } from './editorState';

export function ZoneVersions({
  zoneId,
  currentVersion,
  storeId,
  preview,
  onPreview,
}: {
  zoneId: UUID;
  currentVersion: number;
  storeId: UUID;
  preview: VersionPreview | null;
  onPreview: (preview: VersionPreview | null) => void;
}) {
  const { t } = useTranslation();
  const versions = useZoneVersions(zoneId);
  return (
    <Card title={t('zones.versions.title')} subtitle={t('zones.versions.subtitle')} flush>
      {versions.isLoading ? (
        <div style={{ padding: 16 }}>
          <SkeletonBlock lines={3} />
        </div>
      ) : versions.isError && !versions.data ? (
        <ErrorState error={versions.error} onRetry={() => void versions.refetch()} compact />
      ) : (versions.data ?? []).length === 0 ? (
        <p className="muted text-sm" style={{ padding: '4px 20px 16px' }}>
          {t('zones.versions.empty')}
        </p>
      ) : (
        <ul className="list">
          {(versions.data ?? []).map((v) => {
            const active = preview?.zoneId === zoneId && preview.version === v.version;
            const isCurrent = v.version === currentVersion && v.valid_to === null;
            return (
              <li key={v.version} className="list__item" style={{ alignItems: 'flex-start' }}>
                <div className="grow" style={{ minWidth: 0 }}>
                  <div className="row gap-1">
                    <strong>{t('zones.list.version', { version: v.version })}</strong>
                    {isCurrent ? (
                      <Badge tone="success" size="sm">
                        {t('zones.versions.current')}
                      </Badge>
                    ) : null}
                  </div>
                  <div className="text-xs muted">
                    <DateTime value={v.valid_from} storeId={storeId} /> – {v.valid_to ? <DateTime value={v.valid_to} storeId={storeId} /> : t('zones.versions.now')}
                  </div>
                  {v.created_by ? <div className="text-xs faint">{t('zones.versions.by', { name: v.created_by })}</div> : null}
                </div>
                {!isCurrent ? (
                  <Button
                    size="sm"
                    variant={active ? 'primary' : 'secondary'}
                    icon="eye"
                    aria-pressed={active}
                    onClick={() => onPreview(active ? null : { zoneId, version: v.version, points: v.points })}
                  >
                    {active ? t('zones.versions.hide') : t('zones.versions.show')}
                  </Button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
