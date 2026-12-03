import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { setAfterPaintDeferred } from '@/hooks/use-after-paint';

vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: () => new Promise(() => {}),
}));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => ({ stage: 'running', logTail: ['first line', 'last line'] }),
}));
import { LogSettings } from './log-settings';

afterEach(() => setAfterPaintDeferred(false));

it('opens at the newest line once the deferred lines mount', async () => {
  // Cached lines exist on mount, but render a frame later; the view must still
  // follow the tail instead of staying at the oldest line.
  setAfterPaintDeferred(true);
  const tops: number[] = [];
  const height = vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(900);
  const top = vi.spyOn(HTMLElement.prototype, 'scrollTop', 'set').mockImplementation((value) => {
    tops.push(value);
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LogSettings />
    </QueryClientProvider>,
  );
  await screen.findByText(/last line/);
  await waitFor(() => expect(tops.at(-1)).toBe(900));
  expect(tops.length).toBeGreaterThan(1);
  height.mockRestore();
  top.mockRestore();
});
