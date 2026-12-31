import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api, describeError: String }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('@tanstack/react-router', () => ({ Link: (props: any) => <a>{props.children}</a> }));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => ({ stage: 'ready' }) }));
import { DictationSetup } from './dictation-setup';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount(onReady = vi.fn(), compact = false) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DictationSetup onReady={onReady} compact={compact} />
    </QueryClientProvider>,
  );
  return onReady;
}

it('selects an installed model inline without starting a download', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/dictation/models')
      return Promise.resolve({
        engine_available: true,
        models: [
          {
            id: 'installed',
            repo_id: 'owner/installed',
            label: 'Installed ASR',
            tag: 'offline',
            recommended: false,
            size_gb: 0.1,
            installed: true,
          },
        ],
      });
    return Promise.resolve({});
  });
  const onReady = mount();

  fireEvent.click(await screen.findByRole('button', { name: 'asr_missing.use' }));
  expect(screen.getByRole('button', { name: 'sidebarTools.modelLabel' })).toBeDisabled();
  await waitFor(() => expect(onReady).toHaveBeenCalled());
  expect(screen.getByRole('button', { name: 'sidebarTools.modelLabel' })).toBeEnabled();
  expect(mock.api).toHaveBeenCalledWith(
    '/dictation/prefs',
    expect.objectContaining({ body: JSON.stringify({ model_id: 'installed', enabled: true }) }),
  );
  expect(mock.api.mock.calls.some(([path]) => path === '/models/install')).toBe(false);
});

it('starts only the recommended model after an explicit click', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/dictation/models')
      return Promise.resolve({
        engine_available: true,
        models: [
          {
            id: 'recommended',
            repo_id: 'owner/recommended',
            label: 'Recommended ASR',
            tag: 'streaming',
            recommended: true,
            size_gb: 0.04,
            installed: false,
          },
        ],
      });
    // The backend lists a job as soon as it accepts the install request.
    if (path === '/models/install/status')
      return Promise.resolve({
        jobs: mock.api.mock.calls.some(([called]) => called === '/models/install')
          ? [{ repo_id: 'owner/recommended', state: 'downloading' }]
          : [],
      });
    return Promise.resolve({});
  });
  mount();

  fireEvent.click(await screen.findByRole('button', { name: 'asr_missing.download' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith(
      '/models/install',
      expect.objectContaining({
        body: JSON.stringify({ repo_id: 'owner/recommended' }),
      }),
    ),
  );
  await waitFor(() =>
    expect(screen.getByRole('status')).toHaveTextContent('Recommended ASR · modelInstall.queued'),
  );
  const requests = mock.api.mock.calls.map(([path]) => path);
  expect(requests.filter((path) => ['/dictation/prefs', '/models/install'].includes(path))).toEqual(
    ['/dictation/prefs', '/models/install'],
  );
  expect(screen.getByRole('button', { name: 'common.cancel' })).toBeInTheDocument();
});

it('offers to turn speech to text on instead of a model while it is off', async () => {
  let enabled = false;
  mock.api.mockImplementation((path: string) => {
    if (path === '/engines/asr/enabled') {
      enabled = true;
      return Promise.resolve({ enabled });
    }
    if (path === '/engines')
      return Promise.resolve({ asr: { active: 'whisperx', enabled, backends: [] } });
    return Promise.resolve({ models: [], jobs: [], engine_available: true });
  });
  const onReady = mount();
  fireEvent.click(await screen.findByRole('button', { name: 'modelSettings.asr_enabled' }));
  await waitFor(() => expect(screen.queryByText('asr_missing.off')).toBeNull());
  expect(onReady).toHaveBeenCalled();
  expect(mock.api).toHaveBeenCalledWith(
    '/engines/asr/enabled',
    expect.objectContaining({ body: JSON.stringify({ enabled: true }) }),
  );
  expect(mock.api.mock.calls.some(([path]) => path === '/models/install')).toBe(false);
});

it('finds a language by name and activates the right language in a shared TinyASR pack', async () => {
  const models = ['en', 'ru', 'uk'].map((code) => ({
    id: 'tinyasr-' + code,
    label: 'TinyASR · ' + code.toUpperCase(),
    repo_id: 'owner/shared',
    languages: code,
    installed: true,
    tag: 'streaming',
    size_gb: 0.03,
  }));
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(path === '/dictation/models' ? { engine_available: true, models } : {}),
  );
  mount();
  const trigger = await screen.findByRole('button', { name: 'sidebarTools.modelLabel' });
  fireEvent.click(trigger);
  const search = screen.getByRole('combobox');
  fireEvent.change(search, { target: { value: 'Ukrainian' } });
  expect(screen.getByRole('option')).toHaveTextContent('Ukrainian');
  fireEvent.keyDown(search, { key: 'Enter' });
  expect(trigger).toHaveTextContent('Ukrainian');
  fireEvent.click(screen.getByRole('button', { name: 'asr_missing.use' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith(
      '/dictation/prefs',
      expect.objectContaining({ body: JSON.stringify({ model_id: 'tinyasr-uk', enabled: true }) }),
    ),
  );
  expect(mock.api.mock.calls.some(([path]) => path === '/models/install')).toBe(false);
});

it('keeps the exact TinyASR script variant in the compact transcript toolbar', async () => {
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(
      path === '/dictation/models'
        ? {
            engine_available: true,
            models: [
              {
                id: 'tinyasr-ja-kana',
                repo_id: 'owner/ja',
                languages: 'ja',
                label: 'TinyASR · JA-KANA',
                installed: true,
                tag: 'streaming',
                size_gb: 0.03,
              },
            ],
          }
        : {},
    ),
  );
  mount(vi.fn(), true);
  const trigger = await screen.findByRole('button', { name: 'sidebarTools.modelLabel' });
  expect(trigger).toHaveTextContent('Japanese');
  expect(trigger).toHaveTextContent('JA-KANA');
});
