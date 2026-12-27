import { installingEngines } from '@/lib/install-activity';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api, describeError: String }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
import { EngineInstall } from './engine-install';

it('suspends the install status observer while a containing disclosure is closed', async () => {
  vi.useFakeTimers();
  focusManager.setFocused(true);
  mock.api.mockReset().mockResolvedValue({ installed: false, job: null });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 10_000 } },
  });
  const component = (active: boolean) => (
    <QueryClientProvider client={client}>
      <EngineInstall id="test" active={active} />
    </QueryClientProvider>
  );
  const tick = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  try {
    const view = render(component(true));
    await tick(10);
    expect(mock.api).toHaveBeenCalledTimes(1);
    view.rerender(component(false));
    await tick(30_000);
    expect(mock.api).toHaveBeenCalledTimes(1);
    view.rerender(component(true));
    await tick(10);
    expect(mock.api).toHaveBeenCalledTimes(2);
    view.unmount();
  } finally {
    vi.useRealTimers();
    focusManager.setFocused(undefined);
  }
});

it('offers repair without marking a working sidecar uninstalled', async () => {
  mock.api.mockResolvedValue({ installed: true, repair_available: true, job: null });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <EngineInstall id="test" />
    </QueryClientProvider>,
  );
  const button = await screen.findByRole('button', { name: 'modelMaintenance.repair' });
  expect(button.hasAttribute('disabled')).toBe(false);
  fireEvent.click(button);
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/engines/sidecar/test/install', { method: 'POST' }),
  );
});

it('refreshes engine inventory when a staged repair succeeds', async () => {
  mock.api.mockResolvedValue({
    installed: true,
    repair_available: true,
    job: { state: 'running', steps: [] },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  render(
    <QueryClientProvider client={client}>
      <EngineInstall id="test" />
    </QueryClientProvider>,
  );
  await screen.findByRole('button', { name: 'backend.installing' });
  await waitFor(() => expect(invalidate).toHaveBeenCalled());
  invalidate.mockClear();
  client.setQueryData(['engine-install', 'test'], {
    installed: true,
    repair_available: false,
    job: { state: 'succeeded', steps: [] },
  });
  await waitFor(() => expect(invalidate).toHaveBeenCalled());
});

it('registers model download progress with notifications', async () => {
  mock.api.mockResolvedValue({
    installed: false,
    job: {
      state: 'running',
      steps: [],
      weights_progress: { filename: 'download', downloaded: 2000000000, total: 8000000000 },
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineInstall id="test" name="ACE Music" />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(installingEngines.state.test).toBe('ACE Music'));
  expect(screen.queryByRole('progressbar')).toBeNull();
  installingEngines.setState(() => ({}));
});

it('cancels a running install and offers Install again once it stopped', async () => {
  let state = 'running';
  let cancelling = false;
  mock.api.mockReset().mockImplementation(async (path: string) => {
    if (path.endsWith('/cancel')) {
      cancelling = true;
      return { status: 'cancelling' };
    }
    return { installed: false, managed: true, job: { state, cancelling, steps: [] } };
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <EngineInstall id="test" />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
  const stopping = await screen.findByRole('button', { name: 'modelInstall.cancelling' });
  expect(stopping.hasAttribute('disabled')).toBe(true);
  expect(mock.api).toHaveBeenCalledWith('/engines/sidecar/test/install/cancel', { method: 'POST' });

  state = 'cancelled';
  cancelling = false;
  await act(async () => client.invalidateQueries({ queryKey: ['engine-install', 'test'] }));
  const install = await screen.findByRole('button', { name: 'modelMaintenance.install' });
  expect(install.hasAttribute('disabled')).toBe(false);
  expect(screen.queryByRole('button', { name: 'common.cancel' })).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
});
