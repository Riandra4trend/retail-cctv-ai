import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, NavLink } from 'react-router-dom';
import { useStoreContext } from '@/app/StoreProvider';
import { access, NAV_SECTIONS } from '@/app/nav';
import { useMe } from '@/auth/MeProvider';
import { Icon } from '@/components/ui/Icon';

export function Sidebar({ variant = 'static', onNavigate }: { variant?: 'static' | 'drawer'; onNavigate?: () => void }) {
  const { t } = useTranslation();
  const { can } = useMe();
  const { storeId } = useStoreContext();
  const ctx = { can, storeId };
  const brandRef = useRef<HTMLAnchorElement>(null);

  // The mobile drawer takes focus when it opens.
  useEffect(() => {
    if (variant === 'drawer') brandRef.current?.focus();
  }, [variant]);

  return (
    <aside className={['sidebar', variant === 'drawer' && 'sidebar--drawer'].filter(Boolean).join(' ')}>
      <Link ref={brandRef} to="/" className="sidebar__brand" onClick={onNavigate}>
        <span className="sidebar__logo" aria-hidden="true">
          <Icon name="cctv" size={18} />
        </span>
        <span>
          <span className="sidebar__name" style={{ display: 'block' }}>
            {t('app.name')}
          </span>
          <span className="sidebar__tagline">{t('app.tagline')}</span>
        </span>
      </Link>
      <nav className="sidebar__nav" aria-label={t('nav.main')}>
        {NAV_SECTIONS.map((section) => {
          const items = section.items.filter((item) => access[item.key](ctx));
          if (items.length === 0) return null;
          return (
            <div key={section.titleKey} className="nav-section">
              <div className="nav-section__title">{t(section.titleKey)}</div>
              {items.map((item) => (
                <NavLink key={item.to} to={item.to} className="nav-link" onClick={onNavigate} end={item.to === '/dashboard'}>
                  <Icon name={item.icon} size={18} />
                  <span className="truncate">{t(item.labelKey)}</span>
                </NavLink>
              ))}
            </div>
          );
        })}
      </nav>
      <div className="sidebar__footer row gap-1">
        <Icon name="shield" size={13} />
        <span>{t('app.privacyFooter')}</span>
      </div>
    </aside>
  );
}
