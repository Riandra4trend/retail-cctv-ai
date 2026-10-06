/** Cards, tabs, page header, KPI tiles, meters and small layout helpers. */
import { useId, useRef, type HTMLAttributes, type KeyboardEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Icon, type IconName } from './Icon';

// ------------------------------------------------------------------------------------- Card
export interface CardProps extends Omit<HTMLAttributes<HTMLElement>, 'title'> {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  /** Remove body padding (tables, lists). */
  flush?: boolean;
  footer?: ReactNode;
  as?: 'section' | 'div' | 'article';
  highlight?: boolean;
}

export function Card({ title, subtitle, actions, flush, footer, children, className, as = 'section', highlight, ...rest }: CardProps) {
  const headingId = useId();
  const Tag = as;
  return (
    <Tag
      className={['card', highlight && 'card--highlight', className].filter(Boolean).join(' ')}
      aria-labelledby={title ? headingId : undefined}
      {...rest}
    >
      {title || actions ? (
        <div className="card__header">
          <div className="grow" style={{ minWidth: 0 }}>
            {title ? (
              <h2 id={headingId} className="card__title">
                {title}
              </h2>
            ) : null}
            {subtitle ? <div className="card__subtitle">{subtitle}</div> : null}
          </div>
          {actions ? <div className="row-wrap">{actions}</div> : null}
        </div>
      ) : null}
      <div className={flush ? 'card__body--flush' : 'card__body'}>{children}</div>
      {footer ? <div className="card__footer">{footer}</div> : null}
    </Tag>
  );
}

// ------------------------------------------------------------------------------------- Tabs
export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
  icon?: IconName | string;
  badge?: ReactNode;
  hidden?: boolean;
}

export interface TabsProps<T extends string> {
  tabs: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  label: string;
  /** Prefix for tab/panel ids so panels can reference `tabPanelProps`. */
  idPrefix?: string;
}

/** WAI-ARIA tabs (manual activation with arrow keys / Home / End). */
export function Tabs<T extends string>({ tabs, value, onChange, label, idPrefix: idPrefixProp }: TabsProps<T>) {
  const autoId = useId();
  const idPrefix = idPrefixProp ?? `tabs${autoId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const listRef = useRef<HTMLDivElement>(null);
  const visible = tabs.filter((t) => !t.hidden);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const idx = visible.findIndex((t) => t.id === value);
    let next = idx;
    if (e.key === 'ArrowRight') next = (idx + 1) % visible.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + visible.length) % visible.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = visible.length - 1;
    else return;
    e.preventDefault();
    const tab = visible[next];
    if (tab) {
      onChange(tab.id);
      listRef.current?.querySelector<HTMLButtonElement>(`#${CSS.escape(`${idPrefix}-${tab.id}`)}`)?.focus();
    }
  };
  return (
    <div ref={listRef} role="tablist" aria-label={label} className="tabs" onKeyDown={onKeyDown}>
      {visible.map((t) => (
        <button
          key={t.id}
          id={`${idPrefix}-${t.id}`}
          type="button"
          role="tab"
          aria-selected={t.id === value}
          aria-controls={`${idPrefix}-panel-${t.id}`}
          tabIndex={t.id === value ? 0 : -1}
          className="tab"
          onClick={() => onChange(t.id)}
        >
          {t.icon ? <Icon name={t.icon} size={16} /> : null}
          {t.label}
          {t.badge}
        </button>
      ))}
    </div>
  );
}

export function tabPanelProps(idPrefix: string, id: string) {
  return { id: `${idPrefix}-panel-${id}`, role: 'tabpanel' as const, 'aria-labelledby': `${idPrefix}-${id}`, tabIndex: 0 };
}

// ------------------------------------------------------------------------------ Page header
export interface Crumb {
  label: ReactNode;
  to?: string;
}

export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
  breadcrumbs,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  eyebrow?: ReactNode;
  breadcrumbs?: Crumb[];
}) {
  return (
    <header className="page-header">
      <div className="page-header__titles">
        {breadcrumbs && breadcrumbs.length > 0 ? (
          <nav aria-label="Breadcrumb" className="breadcrumbs">
            {breadcrumbs.map((c, i) => (
              <span key={i} className="row gap-1">
                {c.to ? <Link to={c.to}>{c.label}</Link> : <span aria-current="page">{c.label}</span>}
                {i < breadcrumbs.length - 1 ? <Icon name="chevronRight" size={14} /> : null}
              </span>
            ))}
          </nav>
        ) : null}
        {eyebrow ? <div className="page-header__eyebrow">{eyebrow}</div> : null}
        <h1>{title}</h1>
        {description ? <p className="page-header__desc">{description}</p> : null}
      </div>
      {actions ? <div className="page-header__actions">{actions}</div> : null}
    </header>
  );
}

// ---------------------------------------------------------------------------------- KPI tile
export interface KpiCardProps {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  icon?: IconName | string;
  meta?: ReactNode;
  children?: ReactNode;
  /** Announce value changes politely (realtime counters). */
  live?: boolean;
  to?: string;
  loading?: boolean;
}

export function KpiCard({ label, value, unit, icon, meta, children, live, to, loading }: KpiCardProps) {
  const body = (
    <div className="kpi">
      <div className="kpi__label">
        {icon ? <Icon name={icon} size={16} /> : null}
        <span>{label}</span>
      </div>
      {loading ? (
        <span className="skeleton" style={{ width: '50%', height: 30 }} aria-hidden="true" />
      ) : (
        <div className="kpi__value" aria-live={live ? 'polite' : undefined} aria-atomic={live ? true : undefined}>
          {value}
          {unit ? <small>{unit}</small> : null}
        </div>
      )}
      {children}
      {meta ? <div className="kpi__meta">{meta}</div> : null}
    </div>
  );
  if (to) {
    return (
      <Link to={to} className="card card--interactive" style={{ color: 'inherit', textDecoration: 'none' }}>
        {body}
      </Link>
    );
  }
  return <div className="card">{body}</div>;
}

// ------------------------------------------------------------------------------------ Meter
export interface MeterProps {
  /** 0..100 */
  value: number | null | undefined;
  label: string;
  /** Thresholds that switch tone (defaults: warning ≥ 80, critical ≥ 100). */
  warnAt?: number;
  criticalAt?: number;
  tone?: 'auto' | 'accent' | 'success' | 'warning' | 'critical';
}

export function Meter({ value, label, warnAt = 80, criticalAt = 100, tone = 'auto' }: MeterProps) {
  const v = value === null || value === undefined || !Number.isFinite(value) ? 0 : Math.max(0, value);
  const resolved = tone === 'auto' ? (v >= criticalAt ? 'critical' : v >= warnAt ? 'warning' : 'accent') : tone;
  return (
    <div
      className={['meter', resolved !== 'accent' && `meter--${resolved}`].filter(Boolean).join(' ')}
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(Math.min(v, 100))}
    >
      <div className="meter__fill" style={{ width: `${Math.min(100, v)}%` }} />
    </div>
  );
}

// ----------------------------------------------------------------------------- Description
export function DescriptionList({ items }: { items: { label: ReactNode; value: ReactNode; hidden?: boolean }[] }) {
  return (
    <dl className="dl">
      {items
        .filter((i) => !i.hidden)
        .map((item, idx) => (
          <div key={idx}>
            <dt>{item.label}</dt>
            <dd>{item.value}</dd>
          </div>
        ))}
    </dl>
  );
}

export function Legend({ items }: { items: { label: ReactNode; color: string }[] }) {
  return (
    <ul className="legend" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {items.map((it, i) => (
        <li key={i} className="legend__item">
          <span className="legend__swatch" style={{ background: it.color }} aria-hidden="true" />
          {it.label}
        </li>
      ))}
    </ul>
  );
}
