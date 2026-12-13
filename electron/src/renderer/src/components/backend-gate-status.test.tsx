import { Profiler } from 'react';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const fixture = vi.hoisted(() => {
  const listeners = new Set<(status: unknown) => void>();
  const status = {
    stage: 'installing',
    baseUrl: 'http://127.0.0.1:3900',
    port: 3900,
    managed: false,
    remote: false,
    elapsedMs: 1000,
    logTail: [],
    setupPhase: 'installing_deps',
    runtimePath: '/owned-test/runtime',
  };
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      app: { platform: 'win32', version: '0.0.0-test', isDev: false },
      backend: {
        getStatus: async () => status,
        onStatus: (listener: (status: unknown) => void) => {
          listeners.add(listener);
          return () => listeners.delete(listener);
        },
      },
      diagnostics: {
        getStatus: async () => ({
          enabled: false,
          opted_in: false,
          available: false,
          prompted: false,
        }),
      },
    },
  });
  return { listeners, status };
});
import '@/i18n';
import { BackendGate } from './backend-gate';
import { getBackendStatusSnapshot } from '@/hooks/use-backend-status';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
const send = (status: object) => {
  for (const listener of fixture.listeners) listener(status);
};

it('renders each native elapsed update without a second passive counter commit', async () => {
  const frames: string[] = [];
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Profiler
        id="gate"
        onRender={() => frames.push(screen.queryByText(/^Elapsed /)?.textContent ?? '')}
      >
        <BackendGate>
          <div>workspace</div>
        </BackendGate>
      </Profiler>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(getBackendStatusSnapshot().stage).toBe('installing'));
  await act(async () => {
    await Promise.resolve();
  });
  frames.length = 0;
  await act(async () => {
    send({ ...fixture.status, elapsedMs: 1600 });
  });
  expect(frames).toEqual([expect.stringContaining('Elapsed 2s')]);
  expect(screen.getByText('Elapsed 2s')).toBeInTheDocument();
});

it('formats elapsed time in the setup progress card', async () => {
  fixture.status.elapsedMs = 127_000;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BackendGate>
        <div>workspace</div>
      </BackendGate>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(getBackendStatusSnapshot().stage).toBe('installing'));
  expect(screen.getByText('Elapsed 2m 7s')).toBeInTheDocument();
  fixture.status.elapsedMs = 1000;
});

it('keeps elapsed ticks, status resync, unchanged floors, idle and a fresh start accurate', async () => {
  const clock = vi.spyOn(Date, 'now').mockReturnValue(100_000);
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  let commits = 0;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Profiler
        id="gate"
        onRender={() => {
          commits += 1;
        }}
      >
        <BackendGate>
          <div>workspace</div>
        </BackendGate>
      </Profiler>
    </QueryClientProvider>,
  );
  await act(async () => {
    await Promise.resolve();
  });
  expect(screen.getByText('Elapsed 1s')).toBeInTheDocument();
  const resumeVisible = () => {
    visibility.mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    visibility.mockReturnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
  };
  clock.mockReturnValue(102_000);
  act(resumeVisible);
  expect(screen.getByText('Elapsed 3s')).toBeInTheDocument();
  await act(async () => {
    send({ ...fixture.status, elapsedMs: 4999 });
  });
  expect(screen.getByText('Elapsed 5s')).toBeInTheDocument();
  commits = 0;
  await act(async () => {
    send({ ...fixture.status, elapsedMs: 4001, logTail: ['next line'] });
  });
  expect(screen.getByText('Elapsed 4s')).toBeInTheDocument();
  expect(commits).toBe(1);
  await act(async () => {
    send({ ...fixture.status, elapsedMs: 24_000 });
  });
  expect(screen.getByText('Elapsed 24s')).toBeInTheDocument();
  await act(async () => {
    send({ ...fixture.status, stage: 'failed', elapsedMs: 24_000 });
  });
  expect(screen.queryByText(/^Elapsed /)).toBeNull();
  commits = 0;
  clock.mockReturnValue(104_000);
  act(resumeVisible);
  expect(commits).toBe(0);
  await act(async () => {
    send({ ...fixture.status, elapsedMs: 500 });
  });
  expect(screen.getByText('Elapsed 1s')).toBeInTheDocument();
  clock.mockReturnValue(105_500);
  act(resumeVisible);
  expect(screen.getByText('Elapsed 2s')).toBeInTheDocument();
});
