import { afterEach, expect, it } from 'vitest';
import { act, cleanup, render } from '@testing-library/react';
import { Activity, createRef } from 'react';
import {
  MediaProvider,
  StudioMediaPlayer,
  audioLoaders,
  audioSource,
  type MediaPlayerInstance,
} from './media-player';

class NoopObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
}
globalThis.ResizeObserver ??= NoopObserver as unknown as typeof ResizeObserver;
globalThis.IntersectionObserver ??= NoopObserver as unknown as typeof IntersectionObserver;
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener() {},
  removeListener() {},
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent: () => false,
})) as typeof window.matchMedia;

afterEach(cleanup);

function Player({ mode, label }: { mode: 'visible' | 'hidden'; label: string }) {
  const ref = createRef<MediaPlayerInstance>();
  return (
    <Activity mode={mode}>
      <StudioMediaPlayer sourceKey="k" playerRef={ref} src={audioSource('/api/audio/a.wav')}>
        <MediaProvider loaders={audioLoaders} />
        <span>{label}</span>
      </StudioMediaPlayer>
    </Activity>
  );
}

const flush = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));

// #4724: Dubbing is a kept page, hidden in <Activity> when you leave it. Hiding
// runs effect cleanups, which make Vidstack destroy the provider a tick later;
// the hidden page then rendered against a null $state and threw.
it('a player hidden in a kept page survives renders while hidden and when shown again', async () => {
  const view = render(<Player mode="visible" label="1" />);
  await flush();
  view.rerender(<Player mode="hidden" label="1" />);
  await flush();
  view.rerender(<Player mode="hidden" label="2" />);
  await flush();
  view.rerender(<Player mode="visible" label="3" />);
  await flush();
  expect(view.getByText('3')).toBeTruthy();
});
