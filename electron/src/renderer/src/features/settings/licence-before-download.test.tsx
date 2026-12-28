import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useModelInstall } from '@/hooks/use-model-install';
import { useModelOps } from './model-list/model-ops';
import { MODEL_LICENCE_ASK_EVENT, type ModelLicenceAsk } from './model-license-contract';

const api = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', async (original) => ({
  ...(await original<typeof import('@/lib/api/client')>()),
  apiJson: api,
}));
vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

const repo = 'k2-fsa/OmniVoice';
let answer = true;
let asked: string[][] = [];
const dialog = (event: Event) => {
  const ask = (event as CustomEvent<ModelLicenceAsk>).detail;
  event.preventDefault();
  expect(downloads()).toHaveLength(0);
  asked.push(ask.models.map((model) => model.repo_id));
  ask.answer(answer);
};
const downloads = () => api.mock.calls.filter(([path]) => path === '/models/install');

beforeEach(() => {
  asked = [];
  api.mockReset();
  api.mockImplementation((path: string) =>
    Promise.resolve(path === '/models' ? { models: [] } : { jobs: [], models: [] }),
  );
  window.addEventListener(MODEL_LICENCE_ASK_EVENT, dialog);
});
afterEach(() => {
  window.removeEventListener(MODEL_LICENCE_ASK_EVENT, dialog);
  cleanup();
});

function wrapper(accepted: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(['model-catalogue'], {
    models: [{ repo_id: repo, license_acceptance: { repo_id: repo, required: true, accepted } }],
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

const starts = {
  'the Download button': () => {
    const { result } = renderHook(() => useModelOps(), { wrapper: wrapper(false) });
    return () => result.current.install(repo);
  },
  'a "model needed" prompt': () => {
    const { result } = renderHook(() => useModelInstall(repo), {
      wrapper: wrapper(false),
    });
    return () => result.current.start();
  },
};

it.each(Object.entries(starts))(
  '%s asks for the licence before it downloads',
  async (_n, start) => {
    answer = false;
    const press = start();
    await act(async () => void (await press()));
    expect(asked).toEqual([[repo]]);
    expect(downloads()).toHaveLength(0);

    answer = true;
    await act(async () => void (await press()));
    await waitFor(() => expect(downloads()).toHaveLength(1));
  },
);

it('does not ask again for an accepted licence', async () => {
  const { result } = renderHook(() => useModelOps(), { wrapper: wrapper(true) });
  await act(async () => void (await result.current.install(repo)));
  expect(asked).toEqual([]);
  expect(downloads()).toHaveLength(1);
});
