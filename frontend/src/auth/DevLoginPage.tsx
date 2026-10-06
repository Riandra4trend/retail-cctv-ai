/** Development sign-in (`POST /auth/dev-login`): e-mail input plus one-click demo users. */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useLanguage } from '@/app/language';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Field, Input } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { useAuth } from './AuthProvider';

export const DEMO_USERS = [
  { email: 'owner@demo.local', roleKey: 'owner' },
  { email: 'area.manager@demo.local', roleKey: 'area_manager' },
  { email: 'manager.kemang@demo.local', roleKey: 'manager_kemang' },
  { email: 'manager.senopati@demo.local', roleKey: 'manager_senopati' },
  { email: 'hr@demo.local', roleKey: 'hr' },
  { email: 'analyst@demo.local', roleKey: 'analyst' },
  { email: 'admin@demo.local', roleKey: 'admin' },
] as const;

export function DevLoginPage() {
  const { t } = useTranslation();
  const { devLogin, sessionExpired } = useAuth();
  const { lang, setLang } = useLanguage();
  const [email, setEmail] = useState('');
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const signIn = async (address: string) => {
    if (!address.trim()) return;
    setPending(address);
    setError(null);
    try {
      await devLogin(address);
    } catch (e) {
      setError(e);
      setPending(null);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void signIn(email);
  };

  return (
    <div className="auth-page">
      <main className="auth-card">
        <div className="auth-card__toolbar">
          <button type="button" className="btn btn--ghost btn--sm" aria-pressed={lang === 'id'} onClick={() => setLang('id')}>
            ID
          </button>
          <button type="button" className="btn btn--ghost btn--sm" aria-pressed={lang === 'en'} onClick={() => setLang('en')}>
            EN
          </button>
        </div>
        <div className="card">
          <div className="card__body stack" style={{ padding: 28 }}>
            <div className="auth-card__brand">
              <span className="sidebar__logo" aria-hidden="true">
                <Icon name="cctv" size={18} />
              </span>
              <div>
                <div className="sidebar__name">{t('app.name')}</div>
                <div className="sidebar__tagline">{t('app.tagline')}</div>
              </div>
            </div>
            <div>
              <h1>{t('auth.devTitle')}</h1>
              <p className="muted mt-1">{t('auth.devSubtitle')}</p>
            </div>
            {sessionExpired ? (
              <Banner tone="warning" role="status">
                {t('auth.sessionExpired')}
              </Banner>
            ) : null}
            <form onSubmit={onSubmit} className="stack-sm" noValidate>
              <Field label={t('auth.emailLabel')}>
                <Input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder={t('auth.emailPlaceholder')}
                  autoComplete="email"
                  inputMode="email"
                  required
                />
              </Field>
              <Button type="submit" variant="primary" block loading={pending === email && email !== ''} disabled={!email.trim() || pending !== null}>
                {t('auth.signIn')}
              </Button>
            </form>
            <InlineError error={error} />
            <div className="stack-sm">
              <h2 className="field__label">{t('auth.demoUsers')}</h2>
              <div className="demo-users">
                {DEMO_USERS.map((u) => (
                  <button key={u.email} type="button" className="demo-user" disabled={pending !== null} onClick={() => void signIn(u.email)}>
                    <span className="avatar" aria-hidden="true">
                      {u.email[0]}
                    </span>
                    <span className="grow" style={{ minWidth: 0 }}>
                      <span className="demo-user__email truncate" style={{ display: 'block' }}>
                        {u.email}
                      </span>
                      <span className="demo-user__role">{t(`auth.demoRoles.${u.roleKey}`)}</span>
                    </span>
                    {pending === u.email ? <span className="spinner" aria-hidden="true" /> : <Icon name="arrowRight" size={16} />}
                  </button>
                ))}
              </div>
            </div>
            <p className="text-xs muted row gap-1">
              <Icon name="info" size={13} />
              {t('auth.devNotice')}
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}
