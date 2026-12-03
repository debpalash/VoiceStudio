import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { useEffect } from 'react';

const mocks = vi.hoisted(() => ({ paused: false, time: 12.5 }));

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/hooks/use-theme', () => ({ useTheme: () => ({ theme: 'dark', paletteId: 'default' }) }));
vi.mock('wavesurfer.js', () => ({
  default: { create: () => ({ on: vi.fn(), unAll: vi.fn(), destroy: vi.fn() }) },
}));
vi.mock('@vidstack/react', () => ({ isAudioProvider: () => true }));
vi.mock('./media-player', () => ({
  audioSource: (src: string) => ({ src }),
  audioLoaders: [],
  MediaProvider: () => null,
  useMediaState: (key: string) =>
    key === 'paused'
      ? mocks.paused
      : key === 'duration'
        ? 60
        : key === 'currentTime'
          ? mocks.time
          : key === 'canPlay'
            ? true
            : key === 'error'
              ? null
              : 0,
  StudioMediaPlayer: ({
    children,
    onProviderChange,
  }: {
    children: React.ReactNode;
    onProviderChange: (provider: { media: HTMLMediaElement }) => void;
  }) => {
    useEffect(() => {
      const media = document.createElement('audio');
      Object.defineProperty(media, 'paused', { get: () => mocks.paused });
      onProviderChange({ media });
    }, []);
    return <>{children}</>;
  },
}));

import { closeDock, nowPlayingStore } from '@/lib/store/now-playing';
import { WaveformPlayer } from './waveform-player';

beforeEach(() => {
  mocks.paused = false;
  mocks.time = 12.5;
  window.location.hash = '#/stories';
});
afterEach(() => {
  cleanup();
  closeDock();
});

it('moves a playing clip to the bottom player when navigation closes its page', () => {
  const view = render(
    <WaveformPlayer
      src="/api/audio/story.m4b"
      source="longform-stories"
      continueAs={{ title: 'My story', kind: 'story' }}
    />,
  );
  window.location.hash = '#/settings';
  view.unmount();
  expect(nowPlayingStore.state).toMatchObject({
    src: '/api/audio/story.m4b',
    source: 'longform-stories',
    title: 'My story',
    kind: 'story',
    duration: 60,
    startAt: 12.5,
  });
});

it('still hands off when playback updates after the address changed but before unmount', () => {
  const props = {
    src: '/api/audio/story.m4b',
    source: 'longform-stories',
    continueAs: { title: 'My story' },
  };
  const view = render(<WaveformPlayer {...props} />);
  window.location.hash = '#/settings';
  // The outgoing page is still mounted and re-renders with a newer position.
  mocks.time = 14;
  view.rerender(<WaveformPlayer {...props} className="leaving" />);
  view.unmount();
  expect(nowPlayingStore.state).toMatchObject({ src: '/api/audio/story.m4b', startAt: 14 });
});

it('treats a page changing its own query as the same page', () => {
  window.location.hash = '#/stories?tab=cast';
  const view = render(<WaveformPlayer src="/api/audio/a.wav" />);
  window.location.hash = '#/stories?tab=timeline';
  view.unmount();
  expect(nowPlayingStore.state).toBeNull();
});

it('lets a clip stop when it closes without navigation, is paused, or is the bottom player', () => {
  render(<WaveformPlayer src="/api/audio/a.wav" />).unmount();
  expect(nowPlayingStore.state).toBeNull();

  mocks.paused = true;
  const paused = render(<WaveformPlayer src="/api/audio/b.wav" />);
  window.location.hash = '#/home';
  paused.unmount();
  expect(nowPlayingStore.state).toBeNull();

  mocks.paused = false;
  const dock = render(<WaveformPlayer src="/api/audio/c.wav" continueAs={false} />);
  window.location.hash = '#/clone';
  dock.unmount();
  expect(nowPlayingStore.state).toBeNull();
});
