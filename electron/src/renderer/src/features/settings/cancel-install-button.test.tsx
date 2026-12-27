import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn(), error: vi.fn() }));
vi.mock('@/lib/api/client', () => ({
  apiJson: mock.api,
  describeError: (error: Error) => error.message,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({ toast: { error: mock.error } }));

import { CancelInstallButton } from './cancel-install-button';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const click = () => {
  const asked = vi.fn(async () => undefined);
  render(<CancelInstallButton path="/x/install" onRequested={asked} />);
  fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
  return asked;
};

it('stays on cancelling once accepted, without waiting for the next status', async () => {
  mock.api.mockResolvedValue({ status: 'cancelling' });
  const asked = click();
  await waitFor(() => expect(asked).toHaveBeenCalled());
  await new Promise((done) => setTimeout(done, 20));
  const button = screen.getByRole('button', { name: 'modelInstall.cancelling' });
  expect(button.hasAttribute('disabled')).toBe(true);
  expect(mock.api).toHaveBeenCalledWith('/x/install/cancel', { method: 'POST' });
});

it('can be used again when it was too late or the request failed', async () => {
  mock.api.mockResolvedValueOnce({ status: 'not_running' });
  const asked = click();
  await waitFor(() => expect(asked).toHaveBeenCalled());
  mock.api.mockRejectedValueOnce(new Error('offline'));
  fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
  await waitFor(() => expect(mock.error).toHaveBeenCalledWith('offline'));
  expect(await screen.findByRole('button', { name: 'common.cancel' })).toBeTruthy();
});
