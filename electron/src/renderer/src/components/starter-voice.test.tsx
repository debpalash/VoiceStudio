import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  api: vi.fn(),
  active: 'omnivoice',
  available: true,
  installed: false,
}));
vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@/lib/api/client', async (original) => ({
  ...(await original<typeof import('@/lib/api/client')>()),
  apiJson: mock.api,
}));
vi.mock('@/hooks/use-engines', () => ({
  useEngines: () => ({
    data: { tts: { backends: [{ id: 'kittentts', available: mock.available }] } },
    activeTts: { id: mock.active },
  }),
}));
import { StarterVoice } from './starter-voice';

const repo = 'KittenML/kitten-tts-mini-0.8';
beforeEach(() => {
  mock.active = 'omnivoice';
  mock.available = true;
  mock.installed = false;
  mock.api.mockReset();
  mock.api.mockImplementation(async (path: string) => {
    if (path === '/models/install') mock.installed = true;
    if (path === '/models') return { models: [{ repo_id: repo, installed: mock.installed }] };
    if (path === '/engines/select') return { active: 'kittentts', routing: null };
    return { jobs: [] };
  });
});
afterEach(cleanup);
const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StarterVoice />
    </QueryClientProvider>,
  );

it('downloads the small voice on a click and then uses it', async () => {
  mount();
  const button = await screen.findByRole('button', { name: 'setup.starter_action' });
  expect(mock.api.mock.calls.some(([path]) => path === '/models/install')).toBe(false);
  fireEvent.click(button);
  await waitFor(
    () =>
      expect(mock.api).toHaveBeenCalledWith(
        '/engines/select',
        expect.objectContaining({
          body: JSON.stringify({ family: 'tts', backend_id: 'kittentts' }),
        }),
      ),
    { timeout: 10_000 },
  );
  expect(mock.api).toHaveBeenCalledWith(
    '/models/install',
    expect.objectContaining({ body: JSON.stringify({ repo_id: repo }) }),
  );
});

it('says so once the small voice is in use', () => {
  mock.active = 'kittentts';
  mount();
  expect(screen.getByText('setup.starter_ready')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});

it('is not offered where its engine cannot run', () => {
  mock.available = false;
  mount();
  expect(screen.queryByText('setup.starter_title')).toBeNull();
});

it('leaves an engine picked during the download alone', async () => {
  const serve = mock.api.getMockImplementation()!;
  mock.api.mockImplementation((path: string) => {
    if (path === '/models/install') mock.active = 'supertonic3';
    return serve(path);
  });
  const client = new QueryClient();
  const card = () => (
    <QueryClientProvider client={client}>
      <StarterVoice />
    </QueryClientProvider>
  );
  const view = render(card());
  fireEvent.click(await screen.findByRole('button', { name: 'setup.starter_action' }));
  await waitFor(() => expect(mock.installed).toBe(true));
  view.rerender(card());
  await waitFor(
    () => expect(screen.getByRole('button', { name: 'setup.starter_action' })).toBeEnabled(),
    { timeout: 10_000 },
  );
  expect(mock.api.mock.calls.some(([path]) => path === '/engines/select')).toBe(false);
});
