import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import '@/i18n';
import { Music, musicSession } from './music';

const api = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', () => ({
  apiJson: api,
  apiPath: (s: string) => s,
  describeError: String,
}));
vi.mock('@/features/settings/engine-install', () => ({
  EngineInstall: ({ id }: { id: string }) => <span>{id}</span>,
}));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({
    src,
    continueAs,
  }: {
    src: string;
    continueAs?: { title: string; kind: string };
  }) => (
    <audio data-testid="song" src={src} title={continueAs?.title} data-kind={continueAs?.kind} />
  ),
}));
vi.mock('@/components/save-audio-button', () => ({ SaveAudioButton: () => null }));

afterEach(() => {
  cleanup();
  musicSession.reset();
  api.mockReset();
});

function show(installed: boolean) {
  api.mockResolvedValueOnce({ installed, bytes: 7754603274, runtime: 'MLX', terms: 'Local terms' });
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Music />
    </QueryClientProvider>,
  );
}

it('loads an instrumental example, with no implicit download or render', async () => {
  show(false);
  expect(await screen.findByText('ace-music-flash')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'ACE Music' }).getAttribute('href')).toBe(
    'https://acemusic.ai',
  );
  expect(screen.getByDisplayValue(/Instrumental/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Generate' })).toHaveProperty('disabled', true);
  expect(api).toHaveBeenCalledTimes(1);
});

it('submits lyrics, score and seed zero and previews the result', async () => {
  show(true);
  await screen.findByText('ace-music-flash');
  api.mockResolvedValueOnce({
    audio_url: '/audio/track.wav',
    duration_s: 20,
    id: 'track',
    seed: 0,
  });
  fireEvent.change(screen.getByLabelText(/Lyrics/), { target: { value: '[Verse]\nDawn' } });
  fireEvent.click(screen.getByText('Advanced'));
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '0' } });
  fireEvent.change(screen.getByRole('slider'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({
    lyrics: '[Verse]\nDawn',
    duration: 20,
    seed: 0,
    score: true,
  });
  expect((await screen.findByTestId('song')).getAttribute('src')).toBe('/audio/track.wav');
});

it('auditions prompt presets without losing edits or starting a render', async () => {
  show(true);
  await screen.findByText('ace-music-flash');
  const prompt = screen.getByDisplayValue(/Instrumental/);
  fireEvent.change(prompt, { target: { value: 'My track' } });
  fireEvent.click(screen.getByRole('button', { name: /Synthwave/ }));
  expect(prompt).toHaveProperty('value', expect.stringContaining('synthwave'));
  fireEvent.click(screen.getByRole('button', { name: /Synthwave/ }));
  expect(prompt).toHaveProperty('value', 'My track');
  fireEvent.click(screen.getByText('[Verse]'));
  expect(screen.getByLabelText(/Lyrics/)).toHaveProperty('value', '[Verse]\n');
  fireEvent.click(screen.getByText('1:00'));
  expect(screen.getByRole('slider')).toHaveProperty('value', '60');
  expect(api).toHaveBeenCalledTimes(1);
});

it('continues a song off-tab and restores its draft and completed audio', async () => {
  const first = show(true);
  await screen.findByText('ace-music-flash');
  let finish!: (take: unknown) => void;
  api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  fireEvent.change(screen.getByDisplayValue(/Instrumental/), { target: { value: 'Piano solo' } });
  fireEvent.change(screen.getByLabelText(/Lyrics/), { target: { value: 'Night train' } });
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  const signal = api.mock.calls[1][1].signal;
  first.unmount();
  expect(signal.aborted).toBe(false);
  const second = show(true);
  expect(screen.getByDisplayValue('Night train')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeTruthy();
  second.unmount();
  finish({ id: 'done', audio_url: '/audio/done.wav', seed: 2, duration_s: 12 });
  await Promise.resolve();
  show(true);
  expect((await screen.findByTestId('song')).getAttribute('src')).toBe('/audio/done.wav');
  fireEvent.change(screen.getByDisplayValue('Piano solo'), { target: { value: 'Brass band' } });
  expect(screen.getByTestId('song')).toHaveAttribute('title', 'Piano solo');
  expect(screen.getByTestId('song')).toHaveAttribute('data-kind', 'music');
  expect(api.mock.calls.filter(([url]) => url === '/api/music/generate')).toHaveLength(1);
});

it('lets a returning user cancel and retry without accepting the cancelled take', async () => {
  const view = show(true);
  await screen.findByText('ace-music-flash');
  let finish!: (take: unknown) => void;
  api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  const signal = api.mock.calls[1][1].signal;
  view.unmount();
  show(true);
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(signal.aborted).toBe(true);
  finish({ id: 'cancelled', audio_url: '/audio/cancelled.wav', seed: 1, duration_s: 12 });
  const retry = await screen.findByRole('button', { name: 'Generate' });
  expect(screen.queryByTestId('song')).toBeNull();
  api.mockResolvedValueOnce({
    id: 'retry',
    audio_url: '/audio/retry.wav',
    seed: 3,
    duration_s: 12,
  });
  fireEvent.click(retry);
  expect((await screen.findByTestId('song')).getAttribute('src')).toBe('/audio/retry.wav');
});

it('sends singer direction separately from credits and removes the default instrumental cue', async () => {
  show(true);
  await screen.findByText('ace-music-flash');
  api.mockResolvedValueOnce({ id: 'song', audio_url: '/audio/song.wav', duration_s: 30, seed: 9 });
  fireEvent.click(screen.getByText('Singer'));
  fireEvent.change(screen.getByLabelText('Vocal range'), { target: { value: 'Alto' } });
  fireEvent.change(screen.getByLabelText('Personality'), { target: { value: 'Playful' } });
  fireEvent.click(screen.getByText('Cover & details'));
  fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Dawn' } });
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  const body = JSON.parse(api.mock.calls[1][1].body);
  expect(body.prompt).not.toContain('Instrumental');
  expect(body.direction).toEqual({ 'vocal range': 'Alto', personality: 'Playful' });
  expect(body.credits.title).toBe('Dawn');
  expect(await screen.findByTestId('song')).toHaveAttribute('title', 'Dawn');
});

it('counts internal lyric line breaks but ignores trailing whitespace for the engine limit', async () => {
  show(true);
  await screen.findByText('ace-music-flash');
  fireEvent.change(screen.getByDisplayValue(/Instrumental/), { target: { value: 'Jazz' } });
  const input = screen.getByLabelText(/Lyrics/);
  const generate = screen.getByRole('button', { name: 'Generate' });
  const words = 'a'.repeat(4092);
  fireEvent.change(input, { target: { value: words } });
  expect(generate).toBeEnabled();
  fireEvent.change(input, { target: { value: words + '\n' } });
  expect(generate).toBeEnabled();
  fireEvent.change(input, { target: { value: 'a\n' + words.slice(1) } });
  expect(generate).toBeDisabled();
  expect(screen.getByText('4097 / 4096')).toBeTruthy();
});
