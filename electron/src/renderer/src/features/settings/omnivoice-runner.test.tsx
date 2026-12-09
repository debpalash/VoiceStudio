import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import enLocale from '../../i18n/locales/en.json';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => {
      const value = key
        .split('.')
        .reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], enLocale);
      return typeof value === 'string' ? value : key;
    },
  }),
}));
import { OmniVoiceRunner } from './omnivoice-runner';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const state = (over = {}) => ({
  runner: 'pytorch',
  runners: ['pytorch', 'mlx'],
  mlx_available: true,
  mlx_reason: null,
  env_override: false,
  ...over,
});

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <OmniVoiceRunner />
    </QueryClientProvider>,
  );
}

it('is hidden when MLX is unavailable', async () => {
  mock.api.mockResolvedValue(state({ mlx_available: false, mlx_reason: 'no apple silicon' }));
  show();
  await waitFor(() => expect(mock.api).toHaveBeenCalled());
  expect(screen.queryByText('OmniVoice MLX')).toBeNull();
});

it('shows both runners and saves the MLX choice', async () => {
  mock.api.mockResolvedValueOnce(state()).mockResolvedValueOnce(state({ runner: 'mlx' }));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'OmniVoice MLX' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/engines/omnivoice/runner', {
      method: 'POST',
      body: JSON.stringify({ runner: 'mlx' }),
    }),
  );
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'OmniVoice MLX' }).getAttribute('aria-pressed')).toBe(
      'true',
    ),
  );
  expect(screen.getByRole('button', { name: 'OmniVoice (PyTorch)' })).toBeTruthy();
});

it('disables the buttons when the env var pins the runner', async () => {
  mock.api.mockResolvedValue(state({ env_override: true }));
  show();
  const button = await screen.findByRole('button', { name: 'OmniVoice MLX' });
  expect((button as HTMLButtonElement).disabled).toBe(true);
});
