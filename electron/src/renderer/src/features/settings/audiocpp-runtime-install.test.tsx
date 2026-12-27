import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));

vi.mock('@/lib/api/client', () => ({
  apiJson: mock.api,
  describeError: (error: unknown) => (error instanceof Error ? error.message : String(error)),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import { AUDIOCPP_TTS_ENGINES, AudioCppRuntimeInstall } from './audiocpp-runtime-install';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderInstall() {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AudioCppRuntimeInstall />
    </QueryClientProvider>,
  );
}

it('covers all audio.cpp TTS engines (#2665, #3129)', () => {
  expect([...AUDIOCPP_TTS_ENGINES].sort()).toEqual([
    'audiocpp',
    'audiocpp-dots',
    'audiocpp-drama3',
  ]);
});

it('installs the shared runtime from a TTS engine row', async () => {
  let installed = false;
  mock.api.mockImplementation((path: string, init?: RequestInit) => {
    if (path === '/engines/audiocpp/runtime/install' && init?.method === 'POST') {
      installed = true;
      return Promise.resolve({});
    }
    if (path === '/engines/audiocpp/runtime/install/status')
      return Promise.resolve({ installed, supported: true, job: { state: 'idle', progress: 0 } });
    return Promise.resolve({});
  });
  renderInstall();
  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.install' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/engines/audiocpp/runtime/install', { method: 'POST' }),
  );
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'modelMaintenance.install' })).toBeNull(),
  );
});

it('offers nothing where the runtime is installed or has no prebuilt', async () => {
  mock.api.mockResolvedValue({ installed: false, supported: false });
  renderInstall();
  await waitFor(() => expect(mock.api).toHaveBeenCalled());
  expect(screen.queryByRole('button')).toBeNull();
});

it('cancels a running install and offers Install again once it stopped', async () => {
  let job = { state: 'running', cancelling: false, progress: 0.2 };
  mock.api.mockImplementation(async (path: string) => {
    if (path.endsWith('/cancel')) {
      job = { ...job, cancelling: true };
      return { status: 'cancelling' };
    }
    return { installed: false, supported: true, job };
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AudioCppRuntimeInstall />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
  const stopping = await screen.findByRole('button', { name: 'modelInstall.cancelling' });
  expect(stopping.hasAttribute('disabled')).toBe(true);
  expect(mock.api).toHaveBeenCalledWith('/engines/audiocpp/runtime/install/cancel', {
    method: 'POST',
  });

  job = { state: 'cancelled', cancelling: false, progress: 0 };
  await act(async () => client.invalidateQueries({ queryKey: ['audiocpp-runtime-install'] }));
  const install = await screen.findByRole('button', { name: 'modelMaintenance.install' });
  expect(install.hasAttribute('disabled')).toBe(false);
  expect(screen.queryByRole('button', { name: 'common.cancel' })).toBeNull();
});
