import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { it, expect, vi } from 'vitest';
import '@/i18n';
import {
  DownloadActivityList,
  useDownloadActivity,
} from '@/components/app-shell/download-activity';
import { MusicGallery } from './music-gallery';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
}));
const history = vi.hoisted(() => vi.fn());
vi.mock('@/hooks/use-history', () => ({
  useHistory: history,
  useDeleteHistoryItem: () => ({ isPending: false }),
  useToggleStarred: () => ({ isPending: false }),
}));
const api = vi.hoisted(() => vi.fn(async (_path: string): Promise<unknown> => ({ ready: true })));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => ({ stage: 'ready' }) }));
vi.mock('@/lib/api/client', () => ({
  apiJson: api,
  apiPath: (path: string) => path,
  describeError: String,
}));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({
    src,
    continueAs,
  }: {
    src: string;
    continueAs?: { title: string; kind: string };
  }) => (
    <audio data-testid="player" src={src} title={continueAs?.title} data-kind={continueAs?.kind} />
  ),
}));
vi.mock('@/components/save-audio-button', () => ({
  SaveAudioButton: ({ url }: { url: string }) => <span>{url}</span>,
}));
it('shows only local music and loads one selected track at a time', async () => {
  history.mockReturnValue({
    data: [
      { mode: 'clone', text: 'Speech', audio_path: 'speech.wav' },
      {
        mode: 'music',
        text: 'Jazz trio',
        id: 'a',
        audio_path: 'a.wav',
        duration_seconds: 30,
        seed: 0,
      },
      {
        mode: 'music',
        text: 'Disco',
        id: 'b',
        audio_path: 'b.wav',
        duration_seconds: 164,
        seed: 7,
      },
    ],
  });
  render(<MusicGallery />);
  expect(history).toHaveBeenCalledWith('music');
  expect(screen.queryByText('Speech')).toBeNull();
  // Required by the model's licence on the screen where its music plays.
  expect(screen.getByRole('link', { name: 'ACE Music' })).toHaveAttribute(
    'href',
    'https://acemusic.ai',
  );
  expect(screen.getByTestId('player')).toHaveAttribute('src', '/audio/a.wav');
  fireEvent.click(screen.getByRole('button', { name: /Disco/ }));
  expect(screen.getByTestId('player')).toHaveAttribute('src', '/audio/b.wav');
  expect(screen.getByTestId('player')).toHaveAttribute('title', 'Disco');
  expect(screen.getByTestId('player')).toHaveAttribute('data-kind', 'music');
  fireEvent.click(screen.getByRole('button', { name: /Save as/i }));
  expect(await screen.findByText('/api/music/tracks/b/export?format=wav&strip=false')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'FLAC' }));
  fireEvent.click(screen.getByRole('checkbox'));
  expect(screen.getByText('/api/music/tracks/b/export?format=flac&strip=true')).toBeTruthy();
});
it('keeps non-music history out of an empty music gallery', () => {
  history.mockReturnValue({ data: [{ mode: 'design', text: 'Voice' }] });
  render(<MusicGallery />);
  expect(screen.getByText('Nothing here yet')).toBeTruthy();
  expect(screen.queryByTestId('player')).toBeNull();
  expect(screen.getByRole('link', { name: 'Make Music' })).toHaveAttribute('href', '/music/create');
});

it('identifies tracks with empty prompts by their saved filename', () => {
  history.mockReturnValue({
    data: [{ mode: 'music', id: 'c', text: '   ', audio_path: 'evening.wav', duration_seconds: 8 }],
  });
  render(<MusicGallery />);
  expect(screen.getByRole('button', { name: /evening\.wav/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(screen.getByTestId('player')).toHaveAttribute('title', 'evening.wav');
});

it('searches lyrics and singer direction, filters albums and favorites and keeps the player mounted', () => {
  history.mockReturnValue({
    data: [
      {
        id: 'one',
        audio_path: 'a.wav',
        mode: 'music',
        text: 'Quiet',
        starred: true,
        music: {
          credits: { title: 'Dawn', album: 'Blue' },
          lyrics: 'morning light',
          direction: { personality: 'cheerful' },
        },
      },
      { id: 'two', audio_path: 'b.wav', mode: 'music', text: 'Night' },
    ],
  });
  render(<MusicGallery />);
  const player = screen.getByTestId('player');
  for (const query of ['morning', 'cheerful']) {
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: query } });
    expect(screen.getByRole('button', { name: /Dawn/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Night/ })).toBeNull();
  }
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'List view' }));
  fireEvent.click(screen.getByRole('button', { name: 'Album · Blue' }));
  expect(screen.queryByRole('button', { name: /Night/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'All' }));
  expect(screen.getByRole('button', { name: /Night/ })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Favorites' }));
  expect(screen.queryByRole('button', { name: /Night/ })).toBeNull();
  expect(screen.getByTestId('player')).toBe(player);
});

it('keeps lyrics and details beside the library without a modal for older tracks', () => {
  history.mockReturnValue({
    data: [{ id: 'old', mode: 'music', audio_path: 'old.wav', text: 'Trio' }],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MusicGallery />
    </QueryClientProvider>,
  );
  const player = screen.getByTestId('player');
  fireEvent.click(screen.getByRole('button', { name: 'Lyrics' }));
  expect(screen.getByRole('button', { name: 'Transcribe' })).toBeTruthy();
  fireEvent.change(screen.getByRole('textbox', { name: 'Lyrics' }), {
    target: { value: 'First verse' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('complementary')).toBeTruthy();
  expect(screen.getByTestId('player')).toBe(player);
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('complementary')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Lyrics' }));
  expect(screen.getByDisplayValue('First verse')).toBeTruthy();
});

it('downloads the missing transcription model on click and follows it in notifications', async () => {
  const repo = 'org/whisper-small';
  let installed = false;
  let started = false;
  api.mockImplementation(async (path) => {
    if (path === '/dictation/readiness?purpose=transcribe')
      return { ready: installed, missing: installed ? null : { missing_repo_id: repo } };
    if (path === '/models/install') started = true;
    if (path === '/models/install/status')
      return {
        jobs:
          started && !installed
            ? [{ repo_id: repo, state: 'downloading', bytes_done: 1, total_bytes: 4 }]
            : [],
      };
    return { models: [{ repo_id: repo, installed }] };
  });
  function Notifications() {
    return <DownloadActivityList activity={useDownloadActivity()} />;
  }
  const client = new QueryClient();
  history.mockReturnValue({
    data: [{ id: 'old', mode: 'music', audio_path: 'old.wav', text: 'Trio' }],
  });
  render(
    <QueryClientProvider client={client}>
      <MusicGallery />
      <Notifications />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Lyrics' }));
  const action = await screen.findByRole('button', { name: /install speech-to-text/i });
  expect(started).toBe(false);
  fireEvent.click(action);
  expect(await screen.findByText(/whisper-small/)).toBeTruthy();
  expect(api).toHaveBeenCalledWith('/models/install', {
    method: 'POST',
    body: JSON.stringify({ repo_id: repo }),
  });
  expect(screen.getAllByText(/25%/).length).toBeGreaterThan(0);
  installed = true;
  await client.invalidateQueries({ queryKey: ['model-install-jobs'] });
  expect(await screen.findByRole('button', { name: 'Transcribe' })).toBeTruthy();
  expect(screen.queryByText(/whisper-small/)).toBeNull();
});

it('allows extending a 599-second track by one second', () => {
  history.mockReturnValue({
    data: [
      {
        mode: 'music',
        id: 'long',
        text: 'Long track',
        audio_path: 'long.wav',
        duration_seconds: 599,
      },
    ],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MusicGallery />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(screen.getByRole('link', { name: 'Extend track' })).toBeVisible();
});

it('offers Retry over an empty gallery whose refresh failed', () => {
  const refetch = vi.fn();
  history.mockReturnValue({ data: [], refetch, isError: true, error: new Error('offline') });
  render(<MusicGallery />);
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(refetch).toHaveBeenCalled();
});

it('keeps the playing track when a later refresh fails', () => {
  const data = [{ mode: 'music', id: 'a', text: 'Jazz trio', audio_path: 'a.wav' }];
  history.mockReturnValue({ data });
  const view = render(<MusicGallery />);
  const player = screen.getByTestId('player');
  const refetch = vi.fn();
  history.mockReturnValue({ data, refetch, isError: true, error: new Error('offline') });
  view.rerender(<MusicGallery />);
  // The same element: a new one would start the track again.
  expect(screen.getByTestId('player')).toBe(player);
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(refetch).toHaveBeenCalled();
});
