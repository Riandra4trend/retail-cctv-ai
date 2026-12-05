import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { mockFetch, renderWithProviders, STORE_KEMANG } from '@/test/render';
import { AddCameraModal } from './AddCameraModal';

let created: Record<string, unknown> | null = null;

beforeEach(async () => {
  await i18n.changeLanguage('en');
  created = null;
  vi.stubGlobal(
    'fetch',
    mockFetch({
      [`/stores/${STORE_KEMANG.id}/floors`]: [],
      '/cameras': (init: RequestInit | undefined) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        created = body;
        return new Response(JSON.stringify({ id: 'cam-new', store_id: STORE_KEMANG.id, name: body.name }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      },
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function open() {
  const onClose = vi.fn();
  renderWithProviders(<AddCameraModal open storeId={STORE_KEMANG.id} onClose={onClose} />);
  return { onClose, user: userEvent.setup() };
}

// Typing into a large dialog in jsdom is slow; these flows type a few dozen characters each.
describe('AddCameraModal', { timeout: 30_000 }, () => {
  it('starts with the source choice and can go back to it', async () => {
    const { user } = open();
    expect(screen.getByRole('heading', { name: 'What do you want to connect?' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add camera' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Video file/ }));
    expect(screen.getByRole('heading', { name: 'Video file' })).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Change' }));
    expect(screen.getByRole('heading', { name: 'What do you want to connect?' })).toBeInTheDocument();
  });

  it('builds an NVR channel sub-stream URL from the brand preset and sends it unmasked', async () => {
    const { user, onClose } = open();
    await user.click(screen.getByRole('button', { name: /CCTV \/ IP camera/ }));
    await user.type(screen.getByLabelText(/Camera name/), 'Kasir');
    await user.selectOptions(screen.getByLabelText('Brand'), 'dahua');
    await user.type(screen.getByLabelText(/IP address/), '192.168.1.108');
    await user.type(screen.getByLabelText('Password'), 'p@ss');
    const channel = screen.getByLabelText(/Channel/);
    await user.clear(channel);
    await user.type(channel, '3');

    expect(screen.getByLabelText('Username')).toHaveValue('admin');
    expect(screen.getByRole('radio', { name: 'Sub-stream (recommended)' })).toBeChecked();
    expect(screen.getByText('rtsp://admin:***@192.168.1.108:554/cam/realmonitor?channel=3&subtype=1')).toBeInTheDocument();
    expect(screen.queryByText(/p@ss|p%40ss/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Add camera' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(created).toMatchObject({
      store_id: STORE_KEMANG.id,
      name: 'Kasir',
      stream_url: 'rtsp://admin:p%40ss@192.168.1.108:554/cam/realmonitor?channel=3&subtype=1',
    });
  });

  it('shows what is missing instead of submitting an incomplete preset', async () => {
    const { user } = open();
    await user.click(screen.getByRole('button', { name: /CCTV \/ IP camera/ }));
    await user.type(screen.getByLabelText(/Camera name/), 'Pintu');
    await user.click(screen.getByRole('button', { name: 'Add camera' }));
    expect(screen.getByText('Enter the IP address.')).toBeInTheDocument();
    expect(created).toBeNull();
  });

  it('guides a phone that pushes to the media server', async () => {
    const { user, onClose } = open();
    await user.click(screen.getByRole('button', { name: /Phone camera/ }));
    await user.click(screen.getByRole('radio', { name: /Stream to the media server/ }));
    await user.type(screen.getByLabelText(/Camera name/), 'Kasir Depan');

    // jsdom runs on localhost: the phone could not reach it, so the form says so.
    expect(screen.getByText('The phone cannot reach "localhost"')).toBeInTheDocument();
    const host = screen.getByRole('textbox', { name: 'Media server address' });
    await user.clear(host);
    await user.type(host, '192.168.1.10');
    expect(screen.queryByText('The phone cannot reach "localhost"')).not.toBeInTheDocument();

    expect(screen.getByText('rtsp://192.168.1.10:8554/kasir-depan')).toBeInTheDocument();
    expect(screen.getByText('rtmp://192.168.1.10:1935/kasir-depan')).toBeInTheDocument();
    expect(screen.getByText('rtsp://mediamtx:8554/kasir-depan')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Add camera' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(created).toMatchObject({ name: 'Kasir Depan', stream_url: 'rtsp://mediamtx:8554/kasir-depan' });
  });

  it('builds the URL of an Android camera app with the app default port', async () => {
    const { user } = open();
    await user.click(screen.getByRole('button', { name: /Phone camera/ }));
    await user.type(screen.getByLabelText(/Phone IP address/), '192.168.1.23');
    expect(screen.getByText('http://192.168.1.23:8080/video')).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: /DroidCam app/ }));
    expect(screen.getByText('http://192.168.1.23:4747/video')).toBeInTheDocument();
  });

  it('maps a video file to the edge media folder', async () => {
    const { user } = open();
    await user.click(screen.getByRole('button', { name: /Video file/ }));
    await user.type(screen.getByLabelText(/File name/), 'day 1.mp4');
    expect(screen.getByText('file:///media/day%201.mp4')).toBeInTheDocument();
  });
});
