import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';

vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));

import {
  getPlaybackSeek,
  publishPlaybackClock,
  resetPlaybackClock,
} from '@/lib/audio/playback-clock';
import { blankLongformDraft, type Draft } from './longform-session';
import { StoryTimeline } from './story-timeline';
import { MIN_LABELLED_CLIP, rulerStep, TRACK_LABEL_WIDTH } from './story-timeline-tracks';
import {
  clipAt,
  formatLineTime,
  STORY_PLAYBACK,
  storyTimeline,
  storyTimingKey,
} from './story-timeline-model';

const words = (n: number) => Array.from({ length: n }, () => 'word').join(' ');

afterEach(() => resetPlaybackClock(STORY_PLAYBACK));

it('estimates each line from its words and speed, skipping chapter headings', () => {
  const lines: Draft['lines'] = [
    { id: 'h', text: '# One', profileId: null },
    { id: 'a', text: words(150), profileId: null },
    { id: 'b', text: words(150), profileId: null, speed: 2 },
    { id: 'c', text: 'Last.', profileId: null },
  ];
  const { starts, clips, measured } = storyTimeline(lines, 1);
  expect(measured).toBe(false);
  expect(starts.slice(0, 2)).toEqual([0, 0]);
  // The same words at double speed take half as long.
  expect(starts[3] - starts[2]).toBeCloseTo(starts[2] / 2);
  expect(clips.map((clip) => clip.id)).toEqual(['a', 'b', 'c']);
  expect(formatLineTime(65)).toBe('1:05');
  expect(formatLineTime(3725)).toBe('1:02:05');
});

it('lines clips up with a render per spoken chapter, skipping chapters with nothing to say', () => {
  const lines: Draft['lines'] = [
    { id: 'h0', text: '# Empty', profileId: null },
    { id: 'h1', text: '# One', profileId: null },
    { id: 'a', text: words(10), profileId: null },
    { id: 'b', text: words(30), profileId: null },
    { id: 'h2', text: '# Two', profileId: null },
    { id: 'c', text: words(10), profileId: null },
  ];
  const chapters = [
    { title: 'One', status: 'done', duration_s: 20 },
    { title: 'Two', status: 'done', duration_ms: 5000 },
  ];
  const { clips, total, measured } = storyTimeline(lines, 1, { chapters });
  expect(measured).toBe(true);
  expect(total).toBeCloseTo(25);
  // Chapter one's 20 s split by word count: 10 words then 30.
  expect(clips[0]).toMatchObject({ id: 'a', start: 0 });
  expect(clips[0].end).toBeCloseTo(5);
  expect(clips[1].end).toBeCloseTo(20);
  expect(clips[2].start).toBeCloseTo(20);
  expect(clips[2].end).toBeCloseTo(25);
});

it('falls back to the audio length when chapter durations do not match the script', () => {
  const lines: Draft['lines'] = [
    { id: 'a', text: words(10), profileId: null },
    { id: 'b', text: words(10), profileId: null },
  ];
  const stale = storyTimeline(lines, 1, {
    chapters: [
      { title: '1', status: 'done', duration_s: 3 },
      { title: '2', status: 'done', duration_s: 3 },
    ],
    duration: 40,
  });
  expect(stale.measured).toBe(true);
  expect(stale.total).toBeCloseTo(40);
  expect(clipAt(stale.clips, 25)?.id).toBe('b');
  expect(clipAt(stale.clips, 41)).toBeNull();
});

it('spaces ruler labels about 90 px apart at any length and zoom', () => {
  expect(rulerStep(30, 800)).toBe(5);
  expect(rulerStep(600, 800)).toBe(120);
  expect(rulerStep(600, 6400)).toBe(10);
  expect(rulerStep(10 * 3600, 800)).toBe(3600);
});

it('draws one track per speaker, follows playback and seeks from a clip', () => {
  const draft = blankLongformDraft();
  draft.cast = [
    { id: 'narrator', name: 'Narrator', profileId: null },
    { id: 'mara', name: 'Mara', profileId: null },
  ];
  draft.lines = [
    { id: 'a', text: words(10), profileId: null, character: 'narrator' },
    { id: 'b', text: words(10), profileId: null, character: 'mara' },
    { id: 'c', text: words(10), profileId: null },
  ];
  draft.output = 'story.m4b';
  draft.outputChapters = [{ title: '', status: 'done', duration_s: 30 }];
  const { container } = render(<StoryTimeline draft={draft} src="/audio/story.m4b" />);
  const tracks = container.querySelectorAll('[data-slot="timeline-track"]');
  // The unassigned line shares the narrator's track instead of a second "Narrator" row.
  expect(tracks).toHaveLength(2);
  expect(screen.getAllByText('Narrator')).toHaveLength(1);

  act(() => publishPlaybackClock(STORY_PLAYBACK, 15, 30));
  const playhead = container.querySelector<HTMLElement>('[data-slot="timeline-playhead"]');
  // Lanes default to 800 px beside the name column before layout is measured.
  expect(playhead?.style.left).toBe(`${TRACK_LABEL_WIDTH + 400}px`);
  expect(container.querySelector('[data-slot="timeline-clock"]')?.textContent).toBe('0:15 / 0:30');

  const clips = container.querySelectorAll<HTMLElement>('[data-slot="timeline-clip"]');
  // Clips are grouped by track: narrator (a, c), then Mara (b). Line c starts at 20 s.
  fireEvent.click(clips[1]);
  expect(getPlaybackSeek(STORY_PLAYBACK)?.time).toBeCloseTo(20);
});

it('says positions are estimates before anything is rendered and hides on request', () => {
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: words(10), profileId: null }];
  const { container } = render(<StoryTimeline draft={draft} src={null} />);
  screen.getByRole('button', { name: i18n.t('stories.timelineEstimate') });
  expect(container.querySelector('[data-slot="timeline-playhead"]')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('stories.hideTimeline') }));
  expect(container.querySelector('[data-slot="timeline-track"]')).toBeNull();
  screen.getByRole('button', { name: i18n.t('stories.showTimeline') });
});

it('drops the label of a clip too narrow to read instead of showing "L…"', () => {
  const draft = blankLongformDraft();
  draft.lines = [
    { id: 'long', text: words(200), profileId: null },
    { id: 'short', text: 'Hi.', profileId: null },
  ];
  const { container } = render(<StoryTimeline draft={draft} src={null} />);
  const [long, short] = Array.from(
    container.querySelectorAll<HTMLElement>('[data-slot="timeline-clip"]'),
  );
  expect(parseFloat(short.style.width)).toBeLessThan(MIN_LABELLED_CLIP);
  expect(short.textContent).toBe('');
  expect(short.getAttribute('aria-label')).toBe('Hi.');
  expect(long.textContent).not.toBe('');
});

it('resizes the track area from its handle and remembers the height', () => {
  localStorage.removeItem('voicestudio.stories.timelineHeight');
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: words(10), profileId: null }];
  const { container, unmount } = render(<StoryTimeline draft={draft} src={null} />);
  const handle = screen.getByRole('separator', { name: i18n.t('stories.resizeTimeline') });
  const scroller = () =>
    container.querySelector<HTMLElement>('[data-slot="timeline-scroller"]')!.style.maxHeight;
  const before = Number(handle.getAttribute('aria-valuenow'));
  fireEvent.keyDown(handle, { key: 'ArrowUp' });
  expect(Number(handle.getAttribute('aria-valuenow'))).toBe(before + 24);
  expect(scroller()).toBe(`${before + 24}px`);
  unmount();
  render(<StoryTimeline draft={draft} src={null} />);
  expect(
    screen
      .getByRole('separator', { name: i18n.t('stories.resizeTimeline') })
      .getAttribute('aria-valuenow'),
  ).toBe(String(before + 24));
  localStorage.removeItem('voicestudio.stories.timelineHeight');
});

const line = (id: string, text: string): Draft['lines'][number] => ({ id, text, profileId: null });

it('gives pauses their silence, even in a chapter with nothing to say', () => {
  const lines = [
    line('h1', '# Intro'),
    line('p', '[pause 10s]'),
    line('h2', '# One'),
    line('a', `${words(150)} [pause 2s]`),
  ];
  const timeline = storyTimeline(lines, 1);
  const speech = storyTimeline([line('x', words(150))], 1).total;
  expect(timeline.clips.map((c) => [c.id, c.start, c.end])).toEqual([
    ['p', 0, 10],
    ['a', 10, 10 + speech + 2],
  ]);
  // Both chapters are rendered, so per-chapter durations still line up.
  const rendered = storyTimeline(lines, 1, {
    chapters: [
      { title: 'Intro', status: 'done', duration_s: 10 },
      { title: 'One', status: 'done', duration_s: 31 },
    ],
  });
  expect(rendered.measured).toBe(true);
  expect(rendered.clips[1].start).toBe(10);
});

it('gives a failed chapter no time, since its audio is missing', () => {
  const lines = [
    line('h1', '# One'),
    line('a', words(150)),
    line('h2', '# Two'),
    line('b', words(150)),
  ];
  const timeline = storyTimeline(lines, 1, {
    chapters: [
      { title: 'One', status: 'failed' },
      { title: 'Two', status: 'done', duration_s: 50 },
    ],
    duration: 50,
    failed: 1,
  });
  expect(timeline.measured).toBe(true);
  expect(timeline.clips.map((c) => [c.id, c.start, c.end])).toEqual([['b', 0, 50]]);
  // Without per-chapter durations a partial render can't be spread over the script.
  expect(storyTimeline(lines, 1, { duration: 50, failed: 1 }).measured).toBe(false);
});

it('maps a render only onto the script it was made from', () => {
  const lines = [line('a', words(150)), line('b', words(150))];
  const render = { duration: 100, script: storyTimingKey(lines, 1) };
  expect(storyTimeline(lines, 1, render).measured).toBe(true);
  const reordered = [lines[1], lines[0]];
  expect(storyTimeline(reordered, 1, render).measured).toBe(false);
  expect(storyTimeline(lines, 1.2, render).measured).toBe(false);
  // Renders saved before the key existed keep their timing.
  expect(storyTimeline(reordered, 1, { duration: 100, script: '' }).measured).toBe(true);
});

it('lays the time grid out left to right in right-to-left languages', () => {
  const draft = blankLongformDraft();
  draft.lines = [line('a', words(10))];
  const { container } = render(<StoryTimeline draft={draft} src={null} />);
  expect(container.querySelector('[data-slot="timeline-scroller"]')?.getAttribute('dir')).toBe(
    'ltr',
  );
});

it('ends a resize drag when the pointer is cancelled', () => {
  localStorage.removeItem('voicestudio.stories.timelineHeight');
  const draft = blankLongformDraft();
  draft.lines = [line('a', words(10))];
  render(<StoryTimeline draft={draft} src={null} />);
  const handle = screen.getByRole('separator', { name: i18n.t('stories.resizeTimeline') });
  const height = () => Number(handle.getAttribute('aria-valuenow'));
  const start = height();
  fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: 500 });
  fireEvent.pointerMove(handle, { pointerId: 1, clientY: 450 });
  expect(height()).toBe(start + 50);
  fireEvent.pointerCancel(handle, { pointerId: 1 });
  fireEvent.pointerMove(handle, { pointerId: 1, clientY: 300 });
  expect(height()).toBe(start + 50);
  localStorage.removeItem('voicestudio.stories.timelineHeight');
});
