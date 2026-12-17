import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import '@/i18n';
import { Music } from './music';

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
  WaveformPlayer: ({ src }: { src: string }) => <audio data-testid="song" src={src} />,
}));
vi.mock('@/components/save-audio-button', () => ({ SaveAudioButton: () => null }));

afterEach(() => {
  cleanup();
  api.mockReset();
});

function show(installed: boolean) {
  api.mockResolvedValueOnce({ installed, bytes: 7754603274, runtime: 'MLX', terms: 'Local terms' });
  render(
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
