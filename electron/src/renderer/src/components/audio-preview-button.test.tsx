import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
type Handlers = Record<string, (() => void) | undefined> & { src: { src: string } };
const players = vi.hoisted(() => ({ mounted: [] as Handlers[], live: null as Handlers | null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./media-player', async () => {
  const { useEffect } = await import('react');
  return {
    audioSource: (src: string) => ({ src }),
    audioLoaders: [],
    MediaProvider: () => null,
    StudioMediaPlayer: (props: Handlers) => {
      players.live = props;
      useEffect(() => {
        players.mounted.push(props);
        return () => {
          if (players.live === props) players.live = null;
        };
      }, []);
      return null;
    },
  };
});
import { AudioPreviewButton } from './audio-preview-button';
afterEach(() => {
  cleanup();
  players.mounted = [];
  players.live = null;
});
const fire = (name: string) => act(() => players.live?.[name]?.());
// The player is a lazy chunk: wait for it to mount after the click that starts it.
const start = async (button: HTMLElement) => {
  const mounted = players.mounted.length;
  fireEvent.click(button);
  await waitFor(() => expect(players.mounted).toHaveLength(mounted + 1));
};
it('mounts no player until the first click', async () => {
  render(<AudioPreviewButton src="/a" source="s" />);
  expect(players.mounted).toHaveLength(0);
  await start(screen.getByRole('button', { name: 'clone.preview_voice' }));
  expect(screen.getByRole('button', { name: 'common.loading · common.cancel' })).toBeEnabled();
});
it('lets a slow load be cancelled instead of freezing the button', async () => {
  render(<AudioPreviewButton src="/a" source="s" />);
  await start(screen.getByRole('button'));
  fireEvent.click(screen.getByRole('button', { name: 'common.loading · common.cancel' }));
  expect(players.live).toBeNull();
  expect(screen.getByRole('button', { name: 'clone.preview_voice' })).toBeEnabled();
});
it('retries an errored preview with a fresh request', async () => {
  render(<AudioPreviewButton src="/a" source="s" />);
  await start(screen.getByRole('button'));
  fire('onError');
  const retry = screen.getByRole('button', { name: 'player.unavailable · common.retry' });
  expect(retry).toBeEnabled();
  await start(retry);
  fire('onPlaying');
  expect(screen.getByRole('button', { name: 'player.pause' })).toBeInTheDocument();
});
it('falls back once before reporting an error', async () => {
  const onLoading = vi.fn();
  render(<AudioPreviewButton src="/a" fallbackSrc="/a?local" source="s" onLoading={onLoading} />);
  await start(screen.getByRole('button'));
  fire('onError');
  expect(players.live?.src.src).toBe('/a?local');
  expect(onLoading.mock.calls).toEqual([[false], [true]]);
  expect(screen.getByRole('button', { name: 'common.loading · common.cancel' })).toBeVisible();
  fire('onError');
  expect(screen.getByRole('button', { name: 'player.unavailable · common.retry' })).toBeVisible();
});
it('defers onReady until playback stops so a refetch cannot cut the clip', async () => {
  const onReady = vi.fn();
  render(<AudioPreviewButton src="/a" source="s" onReady={onReady} />);
  await start(screen.getByRole('button'));
  fire('onPlaying');
  expect(onReady).not.toHaveBeenCalled();
  fire('onEnded');
  expect(onReady).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'clone.preview_voice' })).toBeVisible();
});
it('notifies the virtual owner only for user interaction, not playback events or rerenders', async () => {
  const onInteract = vi.fn();
  const onPlaying = vi.fn();
  const view = render(
    <AudioPreviewButton src="/a" source="s" onInteract={onInteract} onPlaying={onPlaying} />,
  );
  expect(onInteract).not.toHaveBeenCalled();
  await start(screen.getByRole('button'));
  expect(onInteract).toHaveBeenCalledTimes(1);
  expect(onPlaying).not.toHaveBeenCalled();
  fire('onPlaying');
  expect(onPlaying).toHaveBeenCalledTimes(1);
  fire('onPause');
  view.rerender(
    <AudioPreviewButton src="/a" source="s" onInteract={onInteract} onPlaying={onPlaying} />,
  );
  expect(onInteract).toHaveBeenCalledTimes(1);
  expect(onPlaying).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button'));
  expect(onInteract).toHaveBeenCalledTimes(2);
});

it('keeps preview feedback in sync with the player across retry, pause and completion', async () => {
  render(<AudioPreviewButton src="/a" source="s" />);
  const button = screen.getByRole('button');
  const state = (value: string) => expect(button).toHaveAttribute('data-preview-state', value);
  state('idle');
  await start(button);
  state('loading');
  fire('onError');
  state('error');
  await start(button);
  fire('onPlaying');
  state('playing');
  fire('onPause');
  state('paused');
  fire('onPlaying');
  fire('onEnded');
  state('ended');
});
