import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';

const media = vi.hoisted(() => ({
  events: new EventTarget(),
  addEventListener(type: string, listener: EventListener) {
    this.events.addEventListener(type, listener);
  },
  removeEventListener(type: string, listener: EventListener) {
    this.events.removeEventListener(type, listener);
  },
  paused: true,
  currentTime: 0,
  duration: 30,
  playbackRate: 1,
  play: vi.fn(),
  pause: vi.fn(),
}));
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: () => new Promise(() => {}),
}));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({ playerRef }: { playerRef?: { current: unknown } }) => {
    if (playerRef) playerRef.current = media;
    return null;
  },
}));

import {
  getPlaybackSeek,
  publishPlaybackClock,
  resetPlaybackClock,
} from '@/lib/audio/playback-clock';
import { blankLongformDraft } from './longform-session';
import { StoryTimeline } from './story-timeline';
import { lineStep, transportAction } from './story-timeline-keys';
import { noteSelectedStoryLine, selectedStoryLine } from './story-timeline-data';
import { TRACK_LABEL_WIDTH } from './story-timeline-tracks';
import { STORY_PLAYBACK, storyTimingKey, timingContext } from './story-timeline-model';

const grains: { src: string; time: number }[] = [];
class FakeAudio {
  paused = true;
  preload = '';
  currentTime = 0;
  constructor(public src: string) {}
  play() {
    this.paused = false;
    grains.push({ src: this.src, time: this.currentTime });
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
  }
  removeAttribute() {}
  load() {}
}

const words = (n: number) => Array.from({ length: n }, () => 'word').join(' ');

/** Narrator reads a (0–10 s) and c (20–30 s), Mara reads b (10–20 s), all rendered. */
function renderedStory(onMoveLine = vi.fn(), marked: string[] = []) {
  const draft = blankLongformDraft();
  draft.cast = [
    { id: 'narrator', name: 'Narrator', profileId: null },
    { id: 'mara', name: 'Mara', profileId: null },
  ];
  draft.lines = [
    { id: 'a', text: words(10), profileId: null, character: 'narrator' },
    { id: 'b', text: words(10), profileId: null, character: 'mara' },
    { id: 'c', text: words(10), profileId: null, character: 'narrator' },
  ];
  for (const line of draft.lines) if (marked.includes(line.id)) line.marked = true;
  draft.output = 'story.m4b';
  draft.outputScript = storyTimingKey(draft.lines, 1, timingContext(draft));
  draft.outputChapters = [{ title: '', status: 'done', duration_s: 30 }];
  const view = render(
    <StoryTimeline draft={draft} src="/audio/story.m4b" onMoveLine={onMoveLine} />,
  );
  const clip = (id: string) =>
    view.container.querySelector<HTMLElement>(`[data-clip-id="${id}"]`) as HTMLElement;
  const lanes = view.container.querySelector<HTMLElement>(
    '[data-slot="timeline-scroller"] > div',
  ) as HTMLElement;
  return { ...view, clip, lanes, onMoveLine };
}

beforeEach(() => {
  vi.stubGlobal('Audio', FakeAudio);
  media.paused = true;
  grains.length = 0;
});
afterEach(() => {
  vi.unstubAllGlobals();
  resetPlaybackClock(STORY_PLAYBACK);
  localStorage.removeItem('voicestudio.stories.skimming');
});

it('maps S to skimming and Shift+Z to fit', () => {
  const key = (k: string, shiftKey = false) =>
    transportAction({
      key: k,
      target: document.body,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      shiftKey,
    });
  expect([key('s'), key('S', true), key('Z', true), key('z')]).toEqual(['skim', null, 'fit', null]);
});

it('skims: a line and timecode under the pointer, and a grain of audio there', () => {
  const { container, lanes } = renderedStory();
  // Lanes are 800 px wide before layout is measured: 400 px in is 15 s.
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 400 });
  const skimmer = container.querySelector('[data-slot="timeline-skimmer"]');
  expect(skimmer?.textContent).toBe('0:15');
  expect(grains).toEqual([{ src: '/audio/story.m4b', time: 15 }]);
  // The main player never moves while skimming.
  expect(getPlaybackSeek(STORY_PLAYBACK)).toBeFalsy();
  fireEvent.pointerLeave(lanes);
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).toBeNull();

  // S turns it off (and the choice is remembered).
  fireEvent.keyDown(document.body, { key: 's' });
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 400 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).toBeNull();
  expect(localStorage.getItem('voicestudio.stories.skimming')).toBe('off');
  screen.getByRole('button', { name: i18n.t('stories.skimOn') });
});

it('does not skim over the pinned speaker names after scrolling', () => {
  const { container, lanes } = renderedStory();
  const scroller = container.querySelector('[data-slot="timeline-scroller"]') as HTMLElement;
  // Scrolled 300 px: the lanes' box starts left of the view, names stay pinned at 0.
  vi.spyOn(lanes, 'getBoundingClientRect').mockReturnValue({ left: -300 } as DOMRect);
  vi.spyOn(scroller, 'getBoundingClientRect').mockReturnValue({ left: 0 } as DOMRect);
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH - 10 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).toBeNull();
  expect(grains).toEqual([]);
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 10 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).not.toBeNull();
});

it('shows the skimmer without sound while the render plays', () => {
  const { container, lanes } = renderedStory();
  media.paused = false;
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 400 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).not.toBeNull();
  expect(grains).toEqual([]);
});

it('fits the whole story back in view with Shift+Z', () => {
  renderedStory();
  const fit = screen.getByRole('button', { name: i18n.t('stories.fitTimeline') });
  // Tooltip triggers stay focusable when disabled, so they mark it with aria-disabled.
  expect(fit).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('button', { name: i18n.t('trimmer.zoom_in') }));
  expect(fit).toHaveAttribute('aria-disabled', 'false');
  fireEvent.keyDown(document.body, { key: 'Z', shiftKey: true });
  expect(fit).toHaveAttribute('aria-disabled', 'true');
});

it('drags a clip along the story to move its line, closing the gap live', () => {
  const { clip, onMoveLine } = renderedStory();
  fireEvent.pointerDown(clip('a'), { button: 0, pointerId: 1, clientX: 10 });
  // 700 px is about 26 s: a's middle passes both b and c.
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 710 });
  expect(clip('a').dataset.dragging).toBe('true');
  // b and c close up to the start while a waits at the end.
  expect(clip('b').style.left).toBe('0px');
  expect(clip('a').style.left).toBe(`${(20 / 30) * 800}px`);
  fireEvent.pointerUp(window, { pointerId: 1, clientX: 710 });
  fireEvent.click(clip('a'));
  expect(onMoveLine).toHaveBeenCalledWith('a', { after: 'c' });
  // The click ending a drag doesn't seek.
  expect(getPlaybackSeek(STORY_PLAYBACK)).toBeFalsy();
});

it('hides the skimmer while a clip is dragged', () => {
  const { container, clip, lanes } = renderedStory();
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 400 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).not.toBeNull();
  fireEvent.pointerDown(clip('a'), { button: 0, pointerId: 1, clientX: 10 });
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 710 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).toBeNull();
  fireEvent.pointerUp(window, { pointerId: 1, clientX: 710 });
});

it('treats a press that barely moves as a click', () => {
  const { clip, onMoveLine } = renderedStory();
  fireEvent.pointerDown(clip('b'), { button: 0, pointerId: 1, clientX: 300 });
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 302 });
  fireEvent.pointerUp(window, { pointerId: 1, clientX: 302 });
  fireEvent.click(clip('b'));
  expect(onMoveLine).not.toHaveBeenCalled();
  expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(10);
});

it('keeps the order when a long first clip barely moves left', () => {
  // A long clip's middle once decided its slot, so a nudge sent it past short neighbours.
  const onMoveLine = vi.fn();
  const draft = blankLongformDraft();
  draft.lines = [
    { id: 'long', text: words(150), profileId: null },
    { id: 'x', text: 'Hi.', profileId: null },
    { id: 'y', text: 'Yes.', profileId: null },
  ];
  const { container } = render(<StoryTimeline draft={draft} src={null} onMoveLine={onMoveLine} />);
  const long = container.querySelector('[data-clip-id="long"]') as HTMLElement;
  fireEvent.pointerDown(long, { button: 0, pointerId: 1, clientX: 100 });
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 95 });
  fireEvent.pointerUp(window, { pointerId: 1, clientX: 95 });
  // Left where it was, the line is not moved at all (a slot relative to its
  // neighbour could carry it across a chapter heading the timeline hides).
  expect(onMoveLine).not.toHaveBeenCalled();
});

it('moves a line with Alt+arrows on its clip', () => {
  const { clip, onMoveLine } = renderedStory();
  fireEvent.keyDown(clip('a'), { key: 'ArrowRight', altKey: true });
  expect(onMoveLine).toHaveBeenLastCalledWith('a', { after: 'b' });
  fireEvent.keyDown(clip('c'), { key: 'ArrowLeft', altKey: true });
  expect(onMoveLine).toHaveBeenLastCalledWith('c', { before: 'b' });
  fireEvent.keyDown(clip('a'), { key: 'ArrowLeft', altKey: true });
  expect(onMoveLine).toHaveBeenCalledTimes(2);
});

it('skims silently while clips are only estimates', () => {
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: words(10), profileId: null }];
  // A render of an older script: its audio no longer lines up with the clips.
  draft.output = 'story.m4b';
  draft.outputScript = 'story-timing:v3:stale';
  const { container } = render(<StoryTimeline draft={draft} src="/audio/story.m4b" />);
  const lanes = container.querySelector('[data-slot="timeline-scroller"] > div') as HTMLElement;
  fireEvent.pointerMove(lanes, { clientX: TRACK_LABEL_WIDTH + 400 });
  expect(container.querySelector('[data-slot="timeline-skimmer"]')).not.toBeNull();
  expect(grains).toEqual([]);
});

describe('line steps', () => {
  const starts = [0, 2, 2, 5, 9];
  it('maps ↑ and ↓ to the previous and next line', () => {
    const key = (k: string, shiftKey = false) =>
      transportAction({
        key: k,
        target: null,
        altKey: false,
        ctrlKey: false,
        metaKey: false,
        shiftKey,
      });
    expect(key('ArrowUp')).toBe('previousLine');
    expect(key('ArrowDown')).toBe('nextLine');
    expect(key('ArrowDown', true)).toBe('nextMark');
    expect(key('ArrowUp', true)).toBe('previousMark');
  });
  it('moves to the next line start after the playhead', () => {
    expect(lineStep(starts, 0, 1)).toBe(2);
    expect(lineStep(starts, 3, 1)).toBe(5);
    expect(lineStep(starts, 9, 1)).toBeNull();
  });
  it('goes back a line when already at a line start, like an editing suite', () => {
    expect(lineStep(starts, 5.1, -1)).toBe(2);
    expect(lineStep(starts, 6, -1)).toBe(5);
    expect(lineStep(starts, 0.1, -1)).toBeNull();
  });
  it('never skips a line shorter than the start slack', () => {
    // A 0.1 s pause-only line at 5 s, then the next line at 5.1 s.
    expect(lineStep([0, 5, 5.1, 8], 5.1, -1)).toBe(5);
    expect(lineStep([0, 5, 5.1, 8], 5, -1)).toBe(0);
  });
});

describe('in and out points', () => {
  const startPlaying = () => media.events.dispatchEvent(new Event('play'));

  it('starts playback at the in point from before it, however play was pressed', () => {
    renderedStory();
    media.currentTime = 10;
    fireEvent.keyDown(document.body, { key: 'i', code: 'KeyI' });
    media.currentTime = 0;
    startPlaying();
    expect(media.currentTime).toBe(10);
  });

  it('starts from 0 when only an out point is set and the playhead is past it', () => {
    renderedStory();
    media.currentTime = 10;
    fireEvent.keyDown(document.body, { key: 'o', code: 'KeyO' });
    media.currentTime = 12;
    startPlaying();
    expect(media.currentTime).toBe(0);
  });

  it('jumps to the next review mark with Shift+↓ even from a focused clip', () => {
    const { clip } = renderedStory(vi.fn(), ['c']);
    media.currentTime = 1;
    clip('a').focus();
    fireEvent.keyDown(clip('a'), { key: 'ArrowDown', shiftKey: true });
    // Line c starts at 20 s; the clip's own arrow handling would have moved focus to b.
    expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(20);
    expect(document.activeElement).toBe(clip('a'));
  });
});

it('steps on past a review mark in a chapter that failed to render', () => {
  const draft = blankLongformDraft();
  draft.lines = [
    { id: 'h1', text: '# One', profileId: null },
    { id: 'a', text: words(10), profileId: null, marked: true },
    { id: 'h2', text: '# Two', profileId: null },
    { id: 'b', text: words(10), profileId: null, marked: true },
    { id: 'h3', text: '# Three', profileId: null },
    { id: 'c', text: words(10), profileId: null, marked: true },
  ];
  draft.output = 'story.m4b';
  draft.outputScript = storyTimingKey(draft.lines, 1, timingContext(draft));
  draft.outputChapters = [
    { title: 'One', status: 'done', duration_s: 10 },
    { title: 'Two', status: 'failed' },
    { title: 'Three', status: 'done', duration_s: 10 },
  ];
  draft.outputFailedChapters = 1;
  render(<StoryTimeline draft={draft} src="/audio/story.m4b" />);
  media.currentTime = 1;
  const next = () => fireEvent.keyDown(document.body, { key: 'ArrowDown', shiftKey: true });
  next(); // b: in the failed chapter, no clip, so the playhead stays
  expect(getPlaybackSeek(STORY_PLAYBACK)).toBeFalsy();
  next(); // on to c rather than b again
  expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(10);
});

it('steps from a line picked by hand when there is no render', () => {
  const draft = blankLongformDraft();
  draft.lines = ['a', 'b', 'c', 'd'].map((id) => ({
    id,
    text: words(3),
    profileId: null,
    ...(id === 'a' || id === 'c' ? { marked: true } : {}),
  }));
  render(<StoryTimeline draft={draft} src={null} />);
  const next = () => fireEvent.keyDown(document.body, { key: 'ArrowDown', shiftKey: true });
  noteSelectedStoryLine('d');
  next();
  expect(selectedStoryLine()).toBe('a');
  // Picking c by hand: the next jump starts there, not from the last mark.
  noteSelectedStoryLine('c');
  next();
  expect(selectedStoryLine()).toBe('a');
  noteSelectedStoryLine('b');
  next();
  expect(selectedStoryLine()).toBe('c');
});

it('forgets the pre-jump playhead once a mark jump lands', () => {
  renderedStory(vi.fn(), ['b', 'c']);
  media.currentTime = 0;
  const next = () => fireEvent.keyDown(document.body, { key: 'ArrowDown', shiftKey: true });
  next();
  expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(10);
  // The seek lands at b, then J goes back to the start.
  act(() => publishPlaybackClock(STORY_PLAYBACK, 10, 30));
  media.currentTime = 0;
  act(() => publishPlaybackClock(STORY_PLAYBACK, 0, 30));
  next();
  // From the start the next mark is b again, not c.
  expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(10);
});
