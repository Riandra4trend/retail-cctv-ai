/** One narrative summary: headline, period, highlights / concerns / recommendations, source. */
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Summary } from '@/api/types';
import { useLanguage } from '@/app/language';
import { DateTime } from '@/components/DateTime';
import { AiSourceBadge, Badge } from '@/components/status';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';
import { formatMetrics, formatPeriodRange } from './summariesUtils';

type SectionKind = 'highlights' | 'concerns' | 'recommendations';

const SECTION_ICONS: Record<SectionKind, { title: string; item: string }> = {
  highlights: { title: 'checkCircle', item: 'check' },
  concerns: { title: 'alert', item: 'alert' },
  recommendations: { title: 'target', item: 'arrowRight' },
};

function SummarySection({ kind, items }: { kind: SectionKind; items: readonly string[] }) {
  const { t } = useTranslation();
  const headingId = useId();
  const title =
    kind === 'highlights'
      ? t('summaries.sections.highlights')
      : kind === 'concerns'
        ? t('summaries.sections.concerns')
        : t('summaries.sections.recommendations');
  const icons = SECTION_ICONS[kind];
  return (
    <section className={`summaries-section summaries-section--${kind}`} aria-labelledby={headingId}>
      <h3 id={headingId} className="summaries-section__title">
        <Icon name={icons.title} size={16} />
        {title}
      </h3>
      {items.length > 0 ? (
        <ul className="summaries-section__list">
          {items.map((item, i) => (
            <li key={i}>
              <Icon name={icons.item} size={14} />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm faint">{t('summaries.sections.none')}</p>
      )}
    </section>
  );
}

export function SummaryCard({ summary, isNew = false }: { summary: Summary; isNew?: boolean }) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const metricsJson = formatMetrics(summary.metrics);
  return (
    <Card
      as="article"
      highlight={isNew}
      title={summary.headline}
      subtitle={
        <span className="summaries-meta">
          <Badge tone="outline" icon={summary.period === 'weekly' ? 'calendar' : 'clock'} size="sm">
            {summary.period === 'weekly' ? t('summaries.period.weekly') : t('summaries.period.daily')}
          </Badge>
          <span>{formatPeriodRange(summary, lang)}</span>
          {isNew ? (
            <Badge tone="accent" icon="sparkles" size="sm">
              {t('summaries.justGenerated')}
            </Badge>
          ) : null}
        </span>
      }
      actions={<AiSourceBadge source={summary.source} model={summary.model} />}
      footer={
        <div className="summaries-footer">
          <span>
            {t('summaries.createdAt')} <DateTime value={summary.created_at} storeId={summary.store_id} />
          </span>
          {summary.locale !== lang ? (
            <span className="row gap-1">
              <Icon name="globe" size={13} />
              {summary.locale === 'en' ? t('summaries.writtenInEnglish') : t('summaries.writtenInIndonesian')}
            </span>
          ) : null}
        </div>
      }
    >
      <div className="summaries-sections">
        <SummarySection kind="highlights" items={summary.highlights} />
        <SummarySection kind="concerns" items={summary.concerns} />
        <SummarySection kind="recommendations" items={summary.recommendations} />
      </div>
      {metricsJson ? (
        <details className="summaries-metrics">
          <summary>{t('summaries.metrics.title')}</summary>
          <p className="text-xs muted mb-2">{t('summaries.metrics.hint')}</p>
          <pre className="code-block">{metricsJson}</pre>
        </details>
      ) : null}
    </Card>
  );
}
