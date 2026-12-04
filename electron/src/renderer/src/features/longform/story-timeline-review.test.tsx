import { act, fireEvent, render, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';

const api = vi.hoisted(() => ({
  apiJson: vi.fn((..._args: unknown[]): Promise<unknown> => new Promise(() => {})),
}));
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: api.apiJson,
}));
vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));

import {
  getPlaybackSeek,
  publishPlaybackClock,
  resetPlaybackClock,
} from '@/lib/audio/playback-clock';
import { blankLongformDraft, type Draft } from './longform-session';
import { StoryTimeline } from './story-timeline';
import {
  cachedPeakCount,
  focusStoryLine,
  PEAKS_CACHE_LIMIT,
  trackOf,
  useRenderPeaks,
} from './story-timeline-data';
import { StoryInspector } from './story-inspector';
import {
  estimateLineSeconds,
  formatSpeed,
  linesChangedSinceRender,
  STORY_PLAYBACK,
  storyTimingKey,
  timingContext,
} from './story-timeline-model';

const words = (n: number) => Array.from({ length: n }, () => 'word').join(' ');
const line = (id: string, text: string): Draft['lines'][number] => ({ id, text, profileId: null });

afterEach(() => {
  resetPlaybackClock(STORY_PLAYBACK);
  api.apiJson.mockReset();
  api.apiJson.mockImplementation(() => new Promise(() => {}));
});

it('times literal bracketed text the render speaks', () => {
  // The parser keeps `[Appendix]` as words; only reactions and markup are not words.
  expect(estimateLineSeconds(line('a', '[Appendix]'), 1)).toBeGreaterThan(0);
});

it('marks every line changed when the output language changes', () => {
  const draft = { ...blankLongformDraft(), lines: [line('a', 'Hello.'), line('b', 'Bye.')] };
  const key = storyTimingKey(draft.lines, 1, timingContext(draft));
  expect([...linesChangedSinceRender(draft.lines, 1, key, timingContext(draft))]).toEqual([]);
  const french = { ...draft, language: 'French' };
  expect([...linesChangedSinceRender(draft.lines, 1, key, timingContext(french))]).toEqual([
    'a',
    'b',
  ]);
});

it('writes speeds with the app language’s decimal mark', () => {
  expect(formatSpeed(1.25, 'en')).toBe('1.25×');
  expect(formatSpeed(1.25, 'de')).toBe('1,25×');
});

it('selects a line from the timeline even while its text is locked', () => {
  document.body.innerHTML =
    '<div data-line-id="a"><textarea disabled></textarea></div><div data-line-id="b"></div>';
  const block = document.querySelector<HTMLElement>('[data-line-id="a"]')!;
  block.scrollIntoView = vi.fn();
  focusStoryLine('a');
  expect(document.activeElement).toBe(block);
  document.body.innerHTML = '';
});

it('keeps only the last few waveform outlines', async () => {
  api.apiJson.mockImplementation(async () => ({ duration: 10, peaks: [1, 2, 3] }));
  for (let i = 0; i < PEAKS_CACHE_LIMIT + 3; i++) {
    const { result, unmount } = renderHook(() => useRenderPeaks(`story_${i}.m4b`, 10));
    await waitFor(() => expect(result.current).not.toBeNull());
    unmount();
  }
  expect(cachedPeakCount()).toBe(PEAKS_CACHE_LIMIT);
});

it('does not seek by position or show the estimate as the length when clips are estimates', () => {
  const draft = blankLongformDraft();
  draft.lines = [line('a', words(10)), line('b', words(10))];
  draft.output = 'story.m4b';
  draft.outputScript = ''; // No key: the render can't vouch for these positions.
  const { container } = render(<StoryTimeline draft={draft} src="/audio/story.m4b" />);
  act(() => publishPlaybackClock(STORY_PLAYBACK, 80, 95));
  expect(container.querySelector('[data-slot="timeline-clock"]')?.textContent).toBe('1:20 / 1:35');
  fireEvent.click(container.querySelector('[data-slot="timeline-track"]')!);
  expect(getPlaybackSeek(STORY_PLAYBACK)).toBeFalsy();
  expect(container.querySelector('[data-slot="timeline-playhead"]')).toBeNull();
});

it('moves between clips with the arrow keys, one of them in the Tab order', () => {
  const draft = blankLongformDraft();
  draft.lines = [line('a', words(10)), line('b', words(10)), line('c', words(10))];
  const { container } = render(<StoryTimeline draft={draft} src={null} />);
  const clips = () =>
    Array.from(container.querySelectorAll<HTMLElement>('[data-slot="timeline-clip"]'));
  expect(clips().map((clip) => clip.tabIndex)).toEqual([0, -1, -1]);
  clips()[0].focus();
  fireEvent.keyDown(clips()[0], { key: 'ArrowRight' });
  expect(document.activeElement).toBe(clips()[1]);
  expect(clips().map((clip) => clip.tabIndex)).toEqual([-1, 0, -1]);
  fireEvent.keyDown(clips()[1], { key: 'End' });
  expect(document.activeElement).toBe(clips()[2]);
});

it('ends a resize only when its own pointer lifts', () => {
  const draft = blankLongformDraft();
  draft.lines = [line('a', words(10))];
  const { container } = render(<StoryTimeline draft={draft} src={null} />);
  const handle = container.querySelector<HTMLElement>('[data-slot="timeline-resize"]')!;
  const before = Number(handle.getAttribute('aria-valuenow'));
  fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: 500 });
  // A second finger lifting must not stop the first one's drag.
  fireEvent.pointerUp(handle, { pointerId: 2 });
  fireEvent.pointerMove(handle, { pointerId: 1, clientY: 452 });
  expect(Number(handle.getAttribute('aria-valuenow'))).toBe(before + 48);
  fireEvent.pointerUp(handle, { pointerId: 1 });
  fireEvent.pointerMove(handle, { pointerId: 1, clientY: 400 });
  expect(Number(handle.getAttribute('aria-valuenow'))).toBe(before + 48);
  localStorage.removeItem('voicestudio.stories.timelineHeight');
});

it('summarises unassigned lines when the cast has no Narrator', () => {
  const draft = blankLongformDraft();
  draft.cast = [{ id: 'mara', name: 'Mara', profileId: null }];
  draft.lines = [{ ...line('a', words(10)), character: 'mara' }, line('b', words(10))];
  const clips = [
    { id: 'a', character: 'mara', start: 0, end: 4 },
    { id: 'b', start: 4, end: 9 },
  ] as Parameters<typeof StoryInspector>[0]['clips'];
  const { container } = render(
    <StoryInspector
      draft={draft}
      profiles={[]}
      line={null}
      clips={clips}
      disabled={false}
      canPreview={false}
      previewing={false}
      trackOf={(character) => trackOf(draft.cast, character)}
      onUpdate={vi.fn()}
      onPreview={vi.fn()}
      onStopPreview={vi.fn()}
    />,
  );
  const rows = Array.from(container.querySelectorAll('li')).map((row) => row.textContent);
  expect(rows).toHaveLength(2);
  expect(rows[1]).toContain(i18n.t('stories.speakerNone'));
});
