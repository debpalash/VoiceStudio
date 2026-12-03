import { act, cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import '@/i18n';
import {
  InterruptedRenderNotice,
  RECOVERY_CHECK_ATTEMPTS,
  RECOVERY_CHECK_RETRY_MS,
} from './interrupted-render-notice';

const mock = vi.hoisted(() => ({ api: vi.fn(), toast: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api }));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => ({ stage: 'ready' }) }));
vi.mock('sonner', () => ({ toast: mock.toast }));
vi.mock('@/router', () => ({
  router: { state: { location: { pathname: '/' } }, navigate: vi.fn() },
}));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  mock.api.mockReset();
  mock.toast.mockReset();
  localStorage.clear();
});

const interrupted = {
  jobs: [
    {
      job_id: 'book',
      type: 'audiobook',
      title: 'Book',
      chapters_done: 1,
      total_chapters: 3,
      created_at: 1,
    },
  ],
};

it('checks again after a failed check, so a brief outage does not hide the notice', async () => {
  vi.useFakeTimers();
  mock.api.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(interrupted);
  render(<InterruptedRenderNotice />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(mock.api).toHaveBeenCalledTimes(1);
  expect(mock.toast).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(RECOVERY_CHECK_RETRY_MS));
  expect(mock.api).toHaveBeenCalledTimes(2);
  expect(mock.toast).toHaveBeenCalledTimes(1);
});

it('stops after a few failed checks', async () => {
  vi.useFakeTimers();
  mock.api.mockRejectedValue(new Error('offline'));
  render(<InterruptedRenderNotice />);
  for (let step = 0; step < 10; step++)
    await act(() => vi.advanceTimersByTimeAsync(RECOVERY_CHECK_RETRY_MS));
  expect(mock.api).toHaveBeenCalledTimes(RECOVERY_CHECK_ATTEMPTS);
});
