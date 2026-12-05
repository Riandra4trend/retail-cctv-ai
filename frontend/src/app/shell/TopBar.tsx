import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useTheme, type ThemePreference } from '@/app/theme';
import { useAuth } from '@/auth/AuthProvider';
import { useMe } from '@/auth/MeProvider';
import { IconButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { MenuItem, Popover } from '@/components/ui/Popover';
import { useRealtime } from '@/realtime/RealtimeProvider';
import { NotificationBell } from './NotificationBell';
import { ProfileModal } from './ProfileModal';

export function TopBar({ onOpenMenu }: { onOpenMenu: () => void }) {
  const { t } = useTranslation();
  return (
    <header className="topbar">
      <IconButton className="topbar__menu" icon="menu" label={t('shell.openMenu')} onClick={onOpenMenu} />
      <StoreSelector />
      <div className="topbar__spacer" />
      <RealtimeIndicator />
      <div className="topbar__actions">
        {/* On phones language and theme move into the user menu so the store name fits. */}
        <span className="hide-sm topbar__group">
          <LanguageMenu />
          <ThemeMenu />
        </span>
        <NotificationBell />
        <UserMenu />
      </div>
    </header>
  );
}

function StoreSelector() {
  const { t } = useTranslation();
  const { stores, storeId, setStoreId } = useStoreContext();
  if (stores.length === 0) return <span className="muted text-sm">{t('shell.noStores')}</span>;
  return (
    <div className="topbar__store">
      <label htmlFor="store-selector" className="sr-only">
        {t('shell.storeSelector')}
      </label>
      <select id="store-selector" className="select" value={storeId ?? ''} onChange={(e) => setStoreId(e.target.value)}>
        {stores.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
    </div>
  );
}

function RealtimeIndicator() {
  const { t } = useTranslation();
  const { status } = useRealtime();
  const label =
    status === 'open' ? t('shell.realtimeConnected') : status === 'connecting' ? t('shell.realtimeConnecting') : t('shell.realtimeOffline');
  const color = status === 'open' ? 'var(--success)' : status === 'connecting' ? 'var(--text-faint)' : 'var(--warning)';
  const short =
    status === 'open' ? t('shell.realtimeShortOn') : status === 'connecting' ? t('shell.realtimeShortConnecting') : t('shell.realtimeShortOff');
  return (
    <span className="topbar__status hide-sm" title={label}>
      <span className="dot" style={{ color }} aria-hidden="true" />
      <span className="sr-only" role="status">
        {label}
      </span>
      <span aria-hidden="true">{short}</span>
    </span>
  );
}

function LanguageMenu() {
  const { t } = useTranslation();
  const { lang, setLang } = useLanguage();
  return (
    <Popover
      kind="menu"
      label={t('shell.language')}
      width={200}
      trigger={({ triggerProps }) => (
        <button type="button" className="btn btn--ghost btn--sm" aria-label={`${t('shell.language')}: ${lang.toUpperCase()}`} {...triggerProps}>
          <Icon name="globe" size={16} />
          <span className="strong">{lang.toUpperCase()}</span>
        </button>
      )}
    >
      {(close) => (
        <div className="menu">
          <MenuItem checked={lang === 'id'} onSelect={() => (setLang('id'), close())}>
            {t('shell.languageId')}
          </MenuItem>
          <MenuItem checked={lang === 'en'} onSelect={() => (setLang('en'), close())}>
            {t('shell.languageEn')}
          </MenuItem>
        </div>
      )}
    </Popover>
  );
}

const THEME_ICONS: Record<ThemePreference, string> = { light: 'sun', dark: 'moon', system: 'monitor' };

function ThemeMenu() {
  const { t } = useTranslation();
  const { preference, resolved, setPreference } = useTheme();
  const options: { value: ThemePreference; label: string }[] = [
    { value: 'light', label: t('shell.themeLight') },
    { value: 'dark', label: t('shell.themeDark') },
    { value: 'system', label: t('shell.themeSystem') },
  ];
  return (
    <Popover
      kind="menu"
      label={t('shell.theme')}
      width={180}
      trigger={({ triggerProps }) => (
        <IconButton icon={resolved === 'dark' ? 'moon' : 'sun'} label={`${t('shell.theme')}: ${options.find((o) => o.value === preference)?.label ?? ''}`} {...triggerProps} />
      )}
    >
      {(close) => (
        <div className="menu">
          {options.map((o) => (
            <MenuItem key={o.value} checked={preference === o.value} icon={<Icon name={THEME_ICONS[o.value]} size={16} />} onSelect={() => (setPreference(o.value), close())}>
              {o.label}
            </MenuItem>
          ))}
        </div>
      )}
    </Popover>
  );
}

function UserMenu() {
  const { t } = useTranslation();
  const { me } = useMe();
  const { logout } = useAuth();
  const [profileOpen, setProfileOpen] = useState(false);
  const initials = (me.user.name || me.user.email)
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((s) => s[0])
    .join('');
  return (
    <>
      <Popover
        kind="menu"
        label={t('shell.userMenu')}
        width={240}
        trigger={({ triggerProps }) => (
          <button type="button" className="btn btn--ghost btn--icon" aria-label={t('shell.userMenu')} title={me.user.email} {...triggerProps}>
            <span className="avatar" style={{ width: 28, height: 28, fontSize: 12 }} aria-hidden="true">
              {initials || '?'}
            </span>
          </button>
        )}
      >
        {(close) => (
          <div className="menu">
            <div style={{ padding: '8px 10px' }}>
              <div className="strong truncate">{me.user.name || me.user.email}</div>
              <div className="text-xs muted truncate">{me.user.email}</div>
              <div className="text-xs faint truncate">{me.org.name}</div>
            </div>
            <div className="menu__sep" />
            <MenuItem icon={<Icon name="user" size={16} />} onSelect={() => (setProfileOpen(true), close())}>
              {t('shell.profile')}
            </MenuItem>
            <CompactPreferences onDone={close} />
            <MenuItem icon={<Icon name="logout" size={16} />} onSelect={() => (close(), void logout())}>
              {t('shell.logout')}
            </MenuItem>
          </div>
        )}
      </Popover>
      <ProfileModal open={profileOpen} onClose={() => setProfileOpen(false)} />
    </>
  );
}

/** Language and theme inside the user menu on phones (the top bar buttons are hidden there). */
function CompactPreferences({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation();
  const { lang, setLang } = useLanguage();
  const { preference, setPreference } = useTheme();
  const themes: { value: ThemePreference; label: string }[] = [
    { value: 'light', label: t('shell.themeLight') },
    { value: 'dark', label: t('shell.themeDark') },
    { value: 'system', label: t('shell.themeSystem') },
  ];
  return (
    <div className="show-sm">
      <div className="menu__sep" />
      <div className="menu__label">{t('shell.language')}</div>
      <MenuItem checked={lang === 'id'} icon={<Icon name="globe" size={16} />} onSelect={() => (setLang('id'), onDone())}>
        {t('shell.languageId')}
      </MenuItem>
      <MenuItem checked={lang === 'en'} icon={<Icon name="globe" size={16} />} onSelect={() => (setLang('en'), onDone())}>
        {t('shell.languageEn')}
      </MenuItem>
      <div className="menu__label">{t('shell.theme')}</div>
      {themes.map((o) => (
        <MenuItem key={o.value} checked={preference === o.value} icon={<Icon name={THEME_ICONS[o.value]} size={16} />} onSelect={() => (setPreference(o.value), onDone())}>
          {o.label}
        </MenuItem>
      ))}
    </div>
  );
}
