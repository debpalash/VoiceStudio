import type { ReactNode } from 'react';
import { act, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { queryKeys } from '@/lib/query';
import { useEngines } from './use-engines';

const server = vi.hoisted(() => ({ down: false }));
vi.mock('./use-backend-status', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./use-backend-status')>();
  return { ...actual, useBackendStatus: () => ({ stage: 'ready' }) };
});
vi.mock('@/lib/api/engines', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getEngines: vi.fn(async () => {
    if (server.down) throw new Error('down');
    return { tts: { active: 'a', backends: [{ id: 'a', available: true }] } };
  }),
}));

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());

it('recovers by itself after a failed refresh', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(() => useEngines(), { wrapper });
  await act(() => vi.advanceTimersByTimeAsync(10));
  expect(result.current.activeTtsReady).toBe(true);

  server.down = true;
  await act(async () => {
    await client.refetchQueries({ queryKey: queryKeys.engines });
    await vi.advanceTimersByTimeAsync(10);
  });
  expect(result.current.isError).toBe(true);

  server.down = false;
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(result.current.isError).toBe(false);
});
