import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useModelInstall } from '@/hooks/use-model-install';
import { DictationSetup } from '@/features/transcriptions/dictation-setup';
import type { CatalogueModel } from './model-catalogue-query';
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
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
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

it('a no to a reinstall keeps the installed copy', async () => {
  answer = false;
  const model = { repo_id: repo, installed: true } as CatalogueModel;
  function Reinstall() {
    const ops = useModelOps();
    return (
      <>
        <button onClick={() => ops.requestReinstall(model)}>start</button>
        {ops.confirmDialog}
      </>
    );
  }
  render(<Reinstall />, { wrapper: wrapper(false) });
  fireEvent.click(screen.getByText('start'));
  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.reinstall' }));
  await waitFor(() => expect(asked).toEqual([[repo]]));
  await act(async () => {});
  expect(api.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false);
  expect(downloads()).toHaveLength(0);
});

it('a no in dictation setup keeps the model in use; a yes asks only once', async () => {
  const serve = api.getMockImplementation()!;
  api.mockImplementation((path: string) =>
    path === '/dictation/models'
      ? Promise.resolve({
          engine_available: true,
          models: [
            {
              id: 'new',
              repo_id: repo,
              label: 'New',
              tag: 'offline',
              recommended: true,
              size_gb: 1,
            },
          ],
        })
      : serve(path),
  );
  const saved = () => api.mock.calls.filter(([path]) => path === '/dictation/prefs');
  answer = false;
  render(<DictationSetup onReady={vi.fn()} />, { wrapper: wrapper(false) });
  const button = await screen.findByRole('button', { name: 'asr_missing.download' });
  fireEvent.click(button);
  await waitFor(() => expect(asked).toHaveLength(1));
  await waitFor(() => expect(button).toBeEnabled());
  expect(saved()).toHaveLength(0);
  expect(downloads()).toHaveLength(0);

  answer = true;
  fireEvent.click(button);
  await waitFor(() => expect(downloads()).toHaveLength(1));
  expect(saved()).toHaveLength(1);
  expect(asked).toHaveLength(2);
});

it('a reinstall unloads a model that was loaded while the question was open', async () => {
  const model = { repo_id: repo, installed: true } as CatalogueModel;
  let loaded = false;
  let unloaded: (() => void) | undefined;
  const serve = api.getMockImplementation()!;
  api.mockImplementation((path: string) =>
    path === '/model/loaded'
      ? Promise.resolve({
          models: loaded ? [{ id: 'tts', checkpoint: repo, unloadable: true }] : [],
          count: 0,
        })
      : path === '/model/unload/tts'
        ? new Promise((resolve) => (unloaded = () => resolve({ success: true })))
        : serve(path),
  );
  answer = true;
  const loadNow = () => (loaded = true);
  window.addEventListener(MODEL_LICENCE_ASK_EVENT, loadNow);
  function Reinstall() {
    const ops = useModelOps();
    return (
      <>
        <button onClick={() => ops.requestReinstall(model)}>start</button>
        {ops.confirmDialog}
      </>
    );
  }
  render(<Reinstall />, { wrapper: wrapper(false) });
  fireEvent.click(screen.getByText('start'));
  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.reinstall' }));
  const removals = () => api.mock.calls.filter(([, init]) => init?.method === 'DELETE');
  await waitFor(() => expect(unloaded).toBeTypeOf('function'));
  await act(async () => {});
  expect(removals()).toHaveLength(0);
  unloaded!();
  await waitFor(() => expect(downloads()).toHaveLength(1));
  expect(removals()).toHaveLength(1);
  window.removeEventListener(MODEL_LICENCE_ASK_EVENT, loadNow);
});

it('joins a download that began elsewhere while the question was open', async () => {
  const serve = api.getMockImplementation()!;
  api.mockImplementation((path: string) =>
    path === '/models/install' ? Promise.resolve({ status: 'already_running' }) : serve(path),
  );
  answer = true;
  const { result } = renderHook(() => useModelInstall(repo), { wrapper: wrapper(false) });
  let outcome: unknown;
  await act(async () => void (outcome = await result.current.start()));
  expect(outcome).toBe('joined');
});

it('a failed check of what is loaded keeps the installed copy', async () => {
  const model = { repo_id: repo, installed: true } as CatalogueModel;
  let broken = false;
  const serve = api.getMockImplementation()!;
  api.mockImplementation((path: string) =>
    path === '/model/loaded' && broken ? Promise.reject(new Error('offline')) : serve(path),
  );
  answer = true;
  const breakNow = () => (broken = true);
  window.addEventListener(MODEL_LICENCE_ASK_EVENT, breakNow);
  function Reinstall() {
    const ops = useModelOps();
    return (
      <>
        <button onClick={() => ops.requestReinstall(model)}>start</button>
        <output>{String(ops.failed)}</output>
        {ops.confirmDialog}
      </>
    );
  }
  render(<Reinstall />, { wrapper: wrapper(false) });
  fireEvent.click(screen.getByText('start'));
  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.reinstall' }));
  await waitFor(() => expect(screen.getByText('true')).toBeInTheDocument());
  window.removeEventListener(MODEL_LICENCE_ASK_EVENT, breakNow);
  expect(api.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false);
  expect(downloads()).toHaveLength(0);
});
