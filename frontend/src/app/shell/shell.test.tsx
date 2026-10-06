import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import i18n from '@/i18n';
import { makeMe, renderWithProviders, STORE_KEMANG } from '@/test/render';
import { Sidebar } from './Sidebar';

const MANAGER_PERMS = [
  'zones.manage',
  'shifts.manage',
  'rules.manage',
  'notifications.manage',
  'live.view',
  'events.view',
  'events.manage',
  'clips.view',
  'clips.export',
  'reports.workforce',
  'reports.customer',
  'ai.chat',
  'health.view',
] as const;

describe('Sidebar (permission-aware navigation)', () => {
  it('shows a store manager their store tools but not administration', async () => {
    await i18n.changeLanguage('en');
    renderWithProviders(<Sidebar />, { me: makeMe({ storePermissions: { [STORE_KEMANG.id]: [...MANAGER_PERMS] } }) });
    const nav = screen.getAllByRole('navigation', { name: 'Main navigation' })[0]!;
    expect(within(nav).getByRole('link', { name: 'Live view' })).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'Zones' })).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'Ask the store' })).toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Users' })).not.toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Cameras' })).not.toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Store comparison' })).not.toBeInTheDocument();
  });

  it('shows an HR viewer only the workforce report', async () => {
    await i18n.changeLanguage('en');
    renderWithProviders(<Sidebar />, {
      me: makeMe({ storePermissions: { [STORE_KEMANG.id]: ['reports.workforce', 'reports.workforce_individual'] } }),
    });
    const links = screen.getAllByRole('link').map((a) => a.textContent);
    expect(links).toContain('Workforce report');
    expect(links).toContain('Summaries');
    expect(links).not.toContain('Live view');
    expect(links).not.toContain('Events & alerts');
  });

  it('shows an admin the administration section', async () => {
    await i18n.changeLanguage('en');
    renderWithProviders(<Sidebar />, {
      me: makeMe({ orgPermissions: ['users.manage', 'stores.manage', 'cameras.manage', 'audit.view', 'dataset.manage', 'health.view'] }),
    });
    expect(screen.getByRole('link', { name: 'Users' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Cameras' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Audit log' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Organization' })).not.toBeInTheDocument();
  });

  it('follows the profile language (Indonesian) when no device preference is stored', async () => {
    await i18n.changeLanguage('en');
    renderWithProviders(<Sidebar />, { me: makeMe({ locale: 'id', storePermissions: { [STORE_KEMANG.id]: ['live.view', 'events.view'] } }) });
    expect(screen.getByRole('link', { name: 'Tayangan langsung' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Kejadian & peringatan' })).toBeInTheDocument();
  });
});
