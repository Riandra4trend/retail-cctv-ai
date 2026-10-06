import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import '@/i18n';
import i18n from '@/i18n';
import { ApiError } from '@/api/client';
import { ErrorState } from './Feedback';
import { Field, Input, SegmentedControl } from './Form';
import { ConfirmDialog } from './Modal';

describe('Field', () => {
  it('labels the control and exposes hint and error', () => {
    render(
      <Field label="Name" hint="Shown on reports" error="Required" required>
        <Input />
      </Field>,
    );
    const input = screen.getByLabelText(/Name/);
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-required', 'true');
    expect(input.getAttribute('aria-describedby')).toMatch(/hint/);
    expect(screen.getByRole('alert')).toHaveTextContent('Required');
  });
});

describe('SegmentedControl', () => {
  it('is a radiogroup with arrow-key navigation', async () => {
    const onChange = vi.fn();
    render(
      <SegmentedControl
        label="Layout"
        value="a"
        onChange={onChange}
        options={[
          { value: 'a', label: 'One' },
          { value: 'b', label: 'Two' },
        ]}
      />,
    );
    expect(screen.getByRole('radiogroup', { name: 'Layout' })).toBeInTheDocument();
    const first = screen.getByRole('radio', { name: 'One' });
    expect(first).toHaveAttribute('aria-checked', 'true');
    first.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(onChange).toHaveBeenCalledWith('b');
  });
});

describe('ErrorState', () => {
  it('shows the API message and a retry button', async () => {
    await i18n.changeLanguage('en');
    const onRetry = vi.fn();
    render(<ErrorState error={new ApiError(503, 'edge_unavailable', 'Edge box KMG-01 is offline')} onRetry={onRetry} />);
    expect(screen.getByText("The store's edge box is offline")).toBeInTheDocument();
    expect(screen.getByText('Edge box KMG-01 is offline')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('renders 403 as a friendly no-access state without retry', async () => {
    await i18n.changeLanguage('en');
    render(<ErrorState error={new ApiError(403, 'store_forbidden', 'forbidden')} onRetry={() => undefined} />);
    expect(screen.getByText('No access to this store')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument();
  });
});

describe('ConfirmDialog', () => {
  it('requires text when asked and passes it to onConfirm', async () => {
    await i18n.changeLanguage('en');
    const onConfirm = vi.fn();
    render(
      <ConfirmDialog open title="Delete store?" requireText={{ label: 'Reason', required: true }} confirmLabel="Delete" onConfirm={onConfirm} onCancel={() => undefined} />,
    );
    const dialog = screen.getByRole('dialog', { name: 'Delete store?' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    const confirm = screen.getByRole('button', { name: 'Delete' });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Reason/), 'duplicate');
    fireEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith('duplicate');
  });
});
