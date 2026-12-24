import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useAsrModelMissing } from './use-asr-model-missing';

const apiJson = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', () => ({ apiJson }));

const whisper = (installed: boolean) => [
  { repo_id: 'Systran/faster-whisper-large-v3', role: 'ASR', installed },
];
const show = (installed: boolean) => {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook(
    ({ models, model }) => useAsrModelMissing('faster-whisper', model, models, true),
    {
      wrapper,
      initialProps: { models: whisper(installed), model: 'large-v3' },
    },
  );
  return { ...view, client };
};

beforeEach(() => {
  apiJson.mockReset();
});

it('follows the models being deleted and installed again', async () => {
  apiJson.mockResolvedValueOnce({ ready: true });
  const view = show(true);
  await waitFor(() => expect(apiJson).toHaveBeenCalledTimes(1));
  expect(view.result.current).toBe(false);

  apiJson.mockResolvedValueOnce({ ready: false });
  view.rerender({ models: whisper(false), model: 'large-v3' });
  await waitFor(() => expect(view.result.current).toBe(true));

  apiJson.mockResolvedValueOnce({ ready: true });
  view.rerender({ models: whisper(true), model: 'large-v3' });
  await waitFor(() => expect(view.result.current).toBe(false));
});

it('follows a switch to another installed model', async () => {
  apiJson.mockResolvedValueOnce({ ready: false });
  const view = show(true);
  await waitFor(() => expect(view.result.current).toBe(true));

  apiJson.mockResolvedValueOnce({ ready: true });
  view.rerender({ models: whisper(true), model: 'large-v3-turbo' });
  await waitFor(() => expect(view.result.current).toBe(false));
});

it('stays quiet when the computer will not say', async () => {
  apiJson.mockImplementation(async () => {
    throw new Error('403');
  });
  const view = show(false);
  await waitFor(() => expect(view.client.getQueryCache().getAll()[0]?.state.status).toBe('error'));
  expect(view.result.current).toBe(false);
});
