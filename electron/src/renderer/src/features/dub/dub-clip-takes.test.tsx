import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubClipTakes } from './dub-clip-takes';

const request = vi.hoisted(() => vi.fn());
const saveExport = vi.hoisted(() => vi.fn());
vi.mock('@/lib/export-history', () => ({ saveExport }));
vi.mock('@/lib/api/client', () => ({
  apiJson: request,
  apiPath: (path: string) => path,
  describeError: String,
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: 'en' } }),
}));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({ src }: { src: string }) => <span data-testid="player">{src}</span>,
}));
afterEach(cleanup);

it('auditions a previous take, pins it for ZIP, and restores following the published render', async () => {
  const takes = { revision: 9, selected: null, takes: ['new', 'old'], times: { new: 20, old: 10 } };
  request.mockImplementation(async (_path, init) =>
    init?.method === 'PUT' ? { ...takes, selected: JSON.parse(init.body).take } : takes,
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const path = '/dub/clip-takes/project/fr/a';
  const buttons = await screen.findAllByRole('button', { name: /common.play/ });
  fireEvent.click(buttons[1]);
  expect(screen.getByTestId('player')).toHaveTextContent(path + '/old');
  const old = screen.getByRole('button', {
    name: new Date(10000).toLocaleString('en', { dateStyle: 'short', timeStyle: 'medium' }),
  });
  fireEvent.click(old);
  await waitFor(() => expect(old).toHaveAttribute('aria-pressed', 'true'));
  expect(request).toHaveBeenCalledWith(
    path,
    expect.objectContaining({ method: 'PUT', body: JSON.stringify({ revision: 9, take: 'old' }) }),
  );
  const latest = screen.getByRole('button', { name: 'dub.clip_latest' });
  fireEvent.click(latest);
  await waitFor(() => expect(latest).toHaveAttribute('aria-pressed', 'true'));
});

it('saves one take of one line, and says why when it cannot', async () => {
  request.mockResolvedValue({
    revision: 9,
    selected: null,
    takes: ['new', 'old'],
    times: { new: 20, old: 10 },
  });
  saveExport.mockResolvedValueOnce({ canceled: false }).mockRejectedValueOnce('disk full');
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const [, older] = await screen.findAllByRole('button', { name: /clone.download/ });
  fireEvent.click(older);
  await waitFor(() =>
    expect(saveExport).toHaveBeenCalledWith('/dub/clip-takes/project/fr/a/old', 'a_fr_old.wav'),
  );
  await waitFor(() => expect(older).toBeEnabled());
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(older);
  expect(await screen.findByRole('alert')).toHaveTextContent('disk full');
});

it('shows the reason for the last action only', async () => {
  const takes = { revision: 9, selected: null, takes: ['new'], times: { new: 20 } };
  request.mockImplementation(async (_path, init) => {
    if (init?.method === 'PUT') throw 'subtitles changed';
    return takes;
  });
  saveExport.mockRejectedValueOnce('disk full');
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const latest = await screen.findByRole('button', { name: 'dub.clip_latest' });
  fireEvent.click(latest);
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('subtitles changed'));
  fireEvent.click(screen.getByRole('button', { name: /clone.download/ }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('disk full'));
  fireEvent.click(latest);
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('subtitles changed'));
});

it('keeps a running action locked while the other one starts', async () => {
  const takes = { revision: 9, selected: null, takes: ['new'], times: { new: 20 } };
  const never = new Promise(() => {});
  request.mockImplementation((_path, init) =>
    init?.method === 'PUT' ? never : Promise.resolve(takes),
  );
  saveExport.mockReturnValue(never);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const latest = await screen.findByRole('button', { name: 'dub.clip_latest' });
  const save = screen.getByRole('button', { name: /clone.download/ });
  fireEvent.click(latest);
  await waitFor(() => expect(latest).toBeDisabled());
  fireEvent.click(save);
  await waitFor(() => expect(save).toBeDisabled());
  expect(latest).toBeDisabled();
});

it('keeps a running save locked while a take is chosen', async () => {
  const takes = { revision: 9, selected: null, takes: ['new'], times: { new: 20 } };
  request.mockResolvedValue(takes);
  saveExport.mockReturnValue(new Promise(() => {}));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const latest = await screen.findByRole('button', { name: 'dub.clip_latest' });
  const save = screen.getByRole('button', { name: /clone.download/ });
  fireEvent.click(save);
  await waitFor(() => expect(save).toBeDisabled());
  const before = request.mock.calls.length;
  fireEvent.click(latest);
  await waitFor(() => expect(request.mock.calls.length).toBeGreaterThan(before));
  await waitFor(() => expect(latest).toBeEnabled());
  expect(save).toBeDisabled();
});

it('gives each take of one line its own name, so a second save cannot replace the first', async () => {
  request.mockResolvedValue({
    revision: 9,
    selected: null,
    takes: ['new', 'old'],
    times: { new: 20, old: 10 },
  });
  // Earlier tests leave a never-settling implementation behind, and nothing in
  // the Vite config clears mocks between tests.
  saveExport.mockReset();
  saveExport.mockResolvedValue({ canceled: false });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const [newer, older] = await screen.findAllByRole('button', { name: /clone.download/ });
  fireEvent.click(newer);
  await waitFor(() => expect(newer).toBeEnabled());
  fireEvent.click(older);
  await waitFor(() => expect(saveExport).toHaveBeenCalledTimes(2));
  expect(saveExport.mock.calls.map((call) => call[1])).toEqual(['a_fr_new.wav', 'a_fr_old.wav']);
});

it('requires an explicit choice when the saved selection is unavailable', async () => {
  const takes = { revision: 9, selected: null, takes: ['old'], times: { old: 10 } };
  request.mockImplementation(async (_path, init) =>
    init?.method === 'PUT' ? takes : { ...takes, selected: '', selection_unavailable: true },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  const latest = await screen.findByRole('button', { name: 'dub.clip_latest' });
  expect(latest).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByRole('alert')).toHaveTextContent('dub.clip_unavailable');
  expect(screen.getByRole('button', { name: /common.play/ })).toBeEnabled();
  fireEvent.click(latest);
  await waitFor(() => expect(latest).toHaveAttribute('aria-pressed', 'true'));
  expect(screen.queryByRole('alert')).toBeNull();
});

it('ignores a stale refresh that finishes after a successful recovery', async () => {
  const client = new QueryClient();
  const key = ['dub-clip-takes', 'project', 'fr', 'a'];
  const latest = { revision: 9, selected: null, takes: [], times: {} };
  const broken = { ...latest, selected: '', selection_unavailable: true };
  client.setQueryData(key, broken);
  let finish!: () => void;
  const refresh = new Promise((resolve) => {
    finish = () => resolve(broken);
  });
  request.mockImplementation((_path, init) =>
    init?.method === 'PUT' ? Promise.resolve(latest) : refresh,
  );
  render(
    <QueryClientProvider client={client}>
      <DubClipTakes job="project" cue="a" language="fr" close={() => {}} />
    </QueryClientProvider>,
  );
  expect(client.isFetching({ queryKey: key })).toBe(1);
  const button = screen.getByRole('button', { name: 'dub.clip_latest' });
  fireEvent.click(button);
  await waitFor(() => expect(button).toHaveAttribute('aria-pressed', 'true'));
  finish();
  await waitFor(() => expect(client.isFetching({ queryKey: key })).toBe(0));
  expect(client.getQueryData(key)).toEqual(latest);
});
