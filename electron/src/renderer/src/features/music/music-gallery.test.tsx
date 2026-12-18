import { fireEvent, render, screen } from '@testing-library/react';
import { it, expect, vi } from 'vitest';
import '@/i18n';
import { MusicGallery } from './music-gallery';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => <a href={to}>{children}</a>,
}));
const history = vi.hoisted(() => vi.fn());
vi.mock('@/hooks/use-history', () => ({
  useHistory: history,
  useToggleStarred: () => ({ isPending: false }),
}));
vi.mock('@/lib/api/client', () => ({ apiPath: (path: string) => path, describeError: String }));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({ src, continueAs }: { src: string; continueAs?: { title: string; kind: string } }) => (
    <audio data-testid="player" src={src} title={continueAs?.title} data-kind={continueAs?.kind} />
  ),
}));
vi.mock('@/components/save-audio-button', () => ({
  SaveAudioButton: ({ url }: { url: string }) => <span>{url}</span>,
}));
it('shows only local music and loads one selected track at a time', () => {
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
  expect(screen.getByTestId('player')).toHaveAttribute('src', '/audio/a.wav');
  fireEvent.click(screen.getByRole('button', { name: /Disco/ }));
  expect(screen.getByTestId('player')).toHaveAttribute('src', '/audio/b.wav');
  expect(screen.getByTestId('player')).toHaveAttribute('title', 'Disco');
  expect(screen.getByTestId('player')).toHaveAttribute('data-kind', 'music');
  expect(screen.getByText('/audio/b.wav')).toBeTruthy();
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
  expect(screen.getByRole('button', { name: /evening\.wav/ })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByTestId('player')).toHaveAttribute('title', 'evening.wav');
});
