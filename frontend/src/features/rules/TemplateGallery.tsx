/** Template gallery (CV-FR-80): starter rules first, feature-flagged templates marked unavailable. */
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { Rule, RuleCatalog } from '@/api/types';
import { useLanguage } from '@/app/language';
import { Badge, SeverityBadge } from '@/components/status';
import { buttonClass } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import type { RuleTemplateDict } from '@/contracts';
import { isTemplateAvailable, splitTemplates, templateUsage } from './rulesListLogic';

interface CardProps {
  template: RuleTemplateDict;
  catalog: RuleCatalog;
  canManage: boolean;
  usedBy: number;
}

function TemplateCard({ template, catalog, canManage, usedBy }: CardProps) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const headingId = useId();
  const available = isTemplateAvailable(template, catalog);
  const canUse = canManage && available;
  const name = lang === 'id' ? template.name_id : template.name_en;
  const description = lang === 'id' ? template.description_id : template.description_en;
  return (
    <article
      className={['card', 'rules-template', template.starter && 'rules-template--starter'].filter(Boolean).join(' ')}
      aria-labelledby={headingId}
    >
      <div className="rules-template__body">
        <div className="row-wrap gap-1">
          <Badge tone="outline" size="sm" title={t('rules.gallery.priorityHint', { priority: template.priority })}>
            {template.priority}
          </Badge>
          {template.starter ? (
            <Badge tone="accent" icon="sparkles" size="sm">
              {t('rules.gallery.starter')}
            </Badge>
          ) : null}
          {!available ? (
            <Badge tone="warning" icon="lock" size="sm">
              {t('rules.gallery.unavailable')}
            </Badge>
          ) : null}
        </div>
        <h3 id={headingId} className="rules-template__name">
          {name}
        </h3>
        <p className="text-sm rules-template__desc">{description}</p>
        <div className="row-wrap gap-1 text-xs muted">
          <SeverityBadge severity={template.spec.severity} size="sm" />
          <span>{t(`enums.subject.${template.spec.subject}`, { defaultValue: template.spec.subject })}</span>
          <span aria-hidden="true">·</span>
          <span>{t(`enums.scheduleMode.${template.spec.schedule.mode}`, { defaultValue: template.spec.schedule.mode })}</span>
        </div>
        {template.auto_create ? (
          <p className="text-xs muted row gap-1">
            <Icon name="zap" size={13} />
            {t('rules.gallery.autoCreate')}
          </p>
        ) : null}
        {!available ? <p className="text-xs muted">{t('rules.gallery.unavailableHint')}</p> : null}
        {usedBy > 0 ? (
          <p className="text-xs muted row gap-1">
            <Icon name="checkCircle" size={13} />
            {t('rules.gallery.inUse', { count: usedBy })}
          </p>
        ) : null}
      </div>
      <div className="rules-template__footer">
        <Link
          to={`/rules/new?template=${encodeURIComponent(template.key)}`}
          className={buttonClass(canUse ? 'primary' : 'secondary', 'sm')}
          aria-describedby={headingId}
        >
          <Icon name={canUse ? 'plus' : 'eye'} size={15} />
          {canUse ? t('rules.gallery.use') : t('rules.gallery.view')}
        </Link>
      </div>
    </article>
  );
}

function TemplateGroup({
  title,
  description,
  templates,
  catalog,
  canManage,
  usage,
}: {
  title: string;
  description: string;
  templates: RuleTemplateDict[];
  catalog: RuleCatalog;
  canManage: boolean;
  usage: Map<string, number>;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="stack-sm">
      <div>
        <h2 id={headingId} className="rules-gallery__title">
          {title}
        </h2>
        <p className="text-sm muted">{description}</p>
      </div>
      <ul className="grid-auto rules-gallery">
        {templates.map((tpl) => (
          <li key={tpl.key}>
            <TemplateCard template={tpl} catalog={catalog} canManage={canManage} usedBy={usage.get(tpl.key) ?? 0} />
          </li>
        ))}
      </ul>
    </section>
  );
}

export function TemplateGallery({ catalog, rules, canManage }: { catalog: RuleCatalog; rules: readonly Rule[] | undefined; canManage: boolean }) {
  const { t } = useTranslation();
  if (catalog.templates.length === 0) {
    return <EmptyState icon="rules" title={t('rules.gallery.empty')} />;
  }
  const { starter, more } = splitTemplates(catalog.templates);
  const usage = templateUsage(rules ?? []);
  return (
    <div className="stack-lg">
      {starter.length > 0 ? (
        <TemplateGroup
          title={t('rules.gallery.starterTitle')}
          description={t('rules.gallery.starterDescription')}
          templates={starter}
          catalog={catalog}
          canManage={canManage}
          usage={usage}
        />
      ) : null}
      {more.length > 0 ? (
        <TemplateGroup
          title={t('rules.gallery.moreTitle')}
          description={t('rules.gallery.moreDescription')}
          templates={more}
          catalog={catalog}
          canManage={canManage}
          usage={usage}
        />
      ) : null}
    </div>
  );
}
