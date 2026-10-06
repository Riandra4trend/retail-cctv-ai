import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { createTestQueryClient } from '@/test/render';
import { DEMO_USERS, DevLoginPage } from './DevLoginPage';

const devLogin = vi.fn<(email: string) => Promise<void>>();

vi.mock('./AuthProvider', () => ({
  useAuth: () => ({ devLogin, sessionExpired: true }),
}));

function renderPage() {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <DevLoginPage />
    </QueryClientProvider>,
  );
}

describe('DevLoginPage', () => {
  beforeEach(async () => {
    devLogin.mockReset();
    devLogin.mockResolvedValue(undefined);
    await i18n.changeLanguage('en');
  });

  it('lists all seven demo users and signs in with one click', async () => {
    renderPage();
    expect(DEMO_USERS).toHaveLength(7);
    for (const u of DEMO_USERS) expect(screen.getByText(u.email)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /owner@demo\.local/ }));
    await waitFor(() => expect(devLogin).toHaveBeenCalledWith('owner@demo.local'));
  });

  it('signs in with a typed e-mail and shows the session-expired notice', async () => {
    renderPage();
    expect(screen.getByText('Your session expired. Please sign in again.')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('E-mail'), 'hr@demo.local');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(devLogin).toHaveBeenCalledWith('hr@demo.local'));
  });
});
