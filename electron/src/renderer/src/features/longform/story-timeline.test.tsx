import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { parseChapterBody } from '@shared/utils/longformParser';

const media = vi.hoisted(() => ({
  paused: true,
  currentTime: 30,
  duration: 120,
  playbackRate: 1,
  play: vi.fn(),
  pause: vi.fn(),
}));
const api = vi.hoisted(() => ({
  apiJson: vi.fn((..._args: unknown[]): Promise<unknown> => new Promise(() => {})),
}));
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: api.apiJson,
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
import { blankLongformDraft, type Draft } from './longform-session';
import { StoryTimeline } from './story-timeline';
import { transportAction } from './story-timeline-keys';
import { MIN_LABELLED_CLIP, rulerStep, TRACK_LABEL_WIDTH } from './story-timeline-tracks';
import {
  clipAt,
  formatLineTime,
  STORY_PLAYBACK,
  storyTimeline,
  clipOutline,
  estimateLineSeconds,
  linesChangedSinceRender,
  linesInFailedChapters,
  REACTION_SECONDS,
  storyTimingKey,
  timingContext,
} from './story-timeline-model';

const words = (n: number) => Array.from({ length: n }, () => 'word').join(' ');

afterEach(() => {
  resetPlaybackClock(STORY_PLAYBACK);
  // Collapsing the dock is remembered; the next test starts with it open.
  localStorage.removeItem('voicestudio.stories.timelineOpen');
});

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
  const { clips, total, measured } = storyTimeline(lines, 1, {
    chapters,
    script: storyTimingKey(lines, 1),
  });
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
    script: storyTimingKey(lines, 1),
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
  draft.outputScript = storyTimingKey(draft.lines, 1, timingContext(draft));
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
    script: storyTimingKey(lines, 1),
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
    script: storyTimingKey(lines, 1),
  });
  expect(timeline.measured).toBe(true);
  expect(timeline.clips.map((c) => [c.id, c.start, c.end])).toEqual([['b', 0, 50]]);
  // Without per-chapter durations a partial render can't be spread over the script.
  expect(
    storyTimeline(lines, 1, { duration: 50, failed: 1, script: storyTimingKey(lines, 1) }).measured,
  ).toBe(false);
});

it('maps a render only onto the script it was made from', () => {
  const lines = [line('a', words(150)), line('b', words(150))];
  const render = { duration: 100, script: storyTimingKey(lines, 1) };
  expect(storyTimeline(lines, 1, render).measured).toBe(true);
  const reordered = [lines[1], lines[0]];
  expect(storyTimeline(reordered, 1, render).measured).toBe(false);
  expect(storyTimeline(lines, 1.2, render).measured).toBe(false);
  // A render with no saved key (resumed, or saved before keys existed) can't
  // prove it matches today's lines, so they keep their estimates.
  expect(storyTimeline(lines, 1, { duration: 100, script: '' }).measured).toBe(false);
  expect(storyTimeline(lines, 1, { duration: 100 }).measured).toBe(false);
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

it('maps editing-suite keys, leaving fields, buttons and modified keys alone', () => {
  const key = (k: string, target: Element = document.body, mods = {}) =>
    transportAction({ key: k, target, altKey: false, ctrlKey: false, metaKey: false, ...mods });
  expect([' ', 'k', 'J', 'l', 'Home', 'End', 'x'].map((k) => key(k))).toEqual([
    'toggle',
    'pause',
    'back',
    'forward',
    'start',
    'end',
    null,
  ]);
  expect(key('k', document.createElement('textarea'))).toBeNull();
  expect(key(' ', document.createElement('button'))).toBeNull();
  expect(key('j', document.body, { ctrlKey: true })).toBeNull();
});

it('drives the render from the keyboard', () => {
  Object.assign(media, { paused: true, currentTime: 30, playbackRate: 1 });
  media.play.mockImplementation(() => {
    media.paused = false;
    return Promise.resolve();
  });
  media.pause.mockImplementation(() => {
    media.paused = true;
  });
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: words(10), profileId: null }];
  render(<StoryTimeline draft={draft} src="/api/audio/story.m4b" />);
  fireEvent.keyDown(document.body, { key: ' ' });
  expect(media.play).toHaveBeenCalledOnce();
  fireEvent.keyDown(document.body, { key: 'l' });
  expect(media.playbackRate).toBe(1.5);
  fireEvent.keyDown(document.body, { key: 'j' });
  expect(media.currentTime).toBe(25);
  fireEvent.keyDown(document.body, { key: 'k' });
  expect(media.paused).toBe(true);
  expect(media.playbackRate).toBe(1);
  fireEvent.keyDown(document.body, { key: 'End' });
  expect(media.currentTime).toBe(120);
  // A key another control already used (a tab list's Home) leaves playback alone.
  const tab = document.createElement('div');
  document.body.append(tab);
  tab.addEventListener('keydown', (event) => event.preventDefault());
  fireEvent.keyDown(tab, { key: 'Home' });
  expect(media.currentTime).toBe(120);
  tab.remove();
});

it('names the lines that changed since the render', () => {
  const lines = [line('h', '# One'), line('a', 'Hello.'), line('b', 'Hi.'), line('c', 'Bye.')];
  const key = storyTimingKey(lines, 1);
  expect([...linesChangedSinceRender(lines, 1, key)]).toEqual([]);
  const edited = [
    lines[0],
    { ...lines[1], text: 'Hello there.' },
    { ...lines[2], character: 'jan' },
    { ...lines[3], speed: 1.2 },
    line('d', 'New.'),
  ];
  expect([...linesChangedSinceRender(edited, 1, key)]).toEqual(['a', 'b', 'c', 'd']);
  // A book speed change re-times every line; reordering alone changes none.
  expect([...linesChangedSinceRender(lines, 1.1, key)]).toEqual(['a', 'b', 'c']);
  expect([...linesChangedSinceRender([lines[2], lines[1]], 1, key)]).toEqual([]);
  // No key (no render, or one saved before keys existed): nothing to compare.
  expect(linesChangedSinceRender(edited, 1, '').size).toBe(0);
});

it('marks lines whose voice changed, directly, through their speaker or the book voice', () => {
  const lines = [
    { ...line('a', 'Hello.'), character: 'mara' },
    line('b', 'Hi.'),
    { ...line('c', 'Bye.'), profileId: 'p3' },
  ];
  const cast = [{ id: 'mara', name: 'Mara', profileId: 'p1' }];
  const voices = { cast, voice: 'book' };
  const key = storyTimingKey(lines, 1, voices);
  expect(linesChangedSinceRender(lines, 1, key, voices).size).toBe(0);
  // The line's own voice.
  const own = [lines[0], { ...lines[1], profileId: 'p9' }, lines[2]];
  expect([...linesChangedSinceRender(own, 1, key, voices)]).toEqual(['b']);
  // Its speaker's voice in the cast.
  const recast = { cast: [{ ...cast[0], profileId: 'p2' }], voice: 'book' };
  expect([...linesChangedSinceRender(lines, 1, key, recast)]).toEqual(['a']);
  // The book voice, used by lines with neither.
  expect([...linesChangedSinceRender(lines, 1, key, { cast, voice: 'other' })]).toEqual(['b']);
  // The timeline stops mapping the old audio onto the re-voiced script too.
  const timeline = storyTimeline(own, 1, {
    chapters: [{ title: '', status: 'done', duration_s: 9 }],
    script: key,
    voices,
  });
  expect(timeline.measured).toBe(false);
});

it('times [slow] and [fast] spans at their own speed', () => {
  const plain = estimateLineSeconds(line('a', words(10)), 1);
  // A [fast] span replaces the line's speed for its words only.
  const half = `${words(5)} [fast]${words(5)}[/fast]`;
  const fast = parseChapterBody(half).find((span) => span.speed)?.speed ?? 1;
  expect(estimateLineSeconds(line('b', half), 1)).toBeCloseTo(plain / 2 + plain / 2 / fast);
  // At another book speed, only the untagged words follow it.
  expect(estimateLineSeconds(line('c', half), 0.5)).toBeCloseTo(plain + plain / 2 / fast);
});

it('gives reaction-only lines the time the engine voices them in', () => {
  expect(estimateLineSeconds(line('a', '[laughter]'), 1)).toBeCloseTo(REACTION_SECONDS);
  expect(estimateLineSeconds(line('b', '[sigh] [laughter]'), 2)).toBeCloseTo(REACTION_SECONDS);
  // Other markup is still not spoken.
  expect(estimateLineSeconds(line('c', '[voice:p1]'), 1)).toBe(0);
  const withWords = estimateLineSeconds(line('d', 'Well [laughter] fine.'), 1);
  expect(withWords).toBeCloseTo(REACTION_SECONDS + (2 / 155) * 60);
  // A chapter of reactions alone is still a spoken chapter, so later chapters
  // stay aligned with the render's.
  const lines = [
    line('h1', '# One'),
    line('r', '[laughter]'),
    line('h2', '# Two'),
    line('w', words(10)),
  ];
  const timeline = storyTimeline(lines, 1, {
    chapters: [
      { title: 'One', status: 'done', duration_s: 2 },
      { title: 'Two', status: 'done', duration_s: 8 },
    ],
    script: storyTimingKey(lines, 1),
  });
  expect(timeline.measured).toBe(true);
  expect(timeline.starts[3]).toBeCloseTo(2);
});

it('outlines a clip from the loudest peak in each column', () => {
  const render = { duration: 4, peaks: [10, 80, 20, 40, 0, 0, 90, 5] };
  expect(clipOutline(render, 0, 2, 2)).toEqual([80, 40]);
  expect(clipOutline(render, 3, 4, 10)).toEqual([90, 5]);
  expect(clipOutline(render, 2, 2, 4)).toEqual([]);
});

it('draws the render waveform in clips once their timing matches the audio', async () => {
  api.apiJson.mockResolvedValue({ duration: 100, peaks: Array.from({ length: 2000 }, () => 50) });
  const draft = blankLongformDraft();
  draft.lines = [
    { id: 'a', text: words(150), profileId: null },
    { id: 'b', text: words(150), profileId: null },
  ];
  draft.output = 'story_1.m4b';
  draft.outputScript = storyTimingKey(draft.lines, 1, timingContext(draft));
  draft.outputChapters = [{ title: 'Story', status: 'done', duration_s: 100 }];
  const { container } = render(<StoryTimeline draft={draft} src="/api/audio/story_1.m4b" />);
  await screen.findAllByRole('button', { name: /word/ });
  await act(async () => {});
  expect(api.apiJson).toHaveBeenCalledWith(
    '/audio-peaks/story_1.m4b?buckets=2000',
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(container.querySelectorAll('[data-slot="clip-wave"]')).toHaveLength(2);
});

it('remembers whether the dock was left open or collapsed', () => {
  localStorage.removeItem('voicestudio.stories.timelineOpen');
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: words(10), profileId: null }];
  const resize = () => screen.queryByRole('separator', { name: i18n.t('stories.resizeTimeline') });
  const { unmount } = render(<StoryTimeline draft={draft} src={null} />);
  expect(resize()).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('stories.hideTimeline') }));
  expect(resize()).toBeNull();
  unmount();
  render(<StoryTimeline draft={draft} src={null} />);
  expect(resize()).toBeNull();
  localStorage.removeItem('voicestudio.stories.timelineOpen');
});

it('finds the lines of chapters the last render failed, through later edits', () => {
  const lines = [
    line('h1', '# One'),
    line('a', words(20)),
    line('h2', '# Two'),
    line('b', words(20)),
    line('c', words(20)),
  ];
  const key = storyTimingKey(lines, 1);
  const chapters = [
    { title: 'One', status: 'done', duration_s: 8 },
    { title: 'Two', status: 'failed' },
  ];
  const failed = (script: typeof lines, list = chapters) =>
    [...linesInFailedChapters(script, 1, key, list)].sort();
  const byId = (...ids: string[]) => ids.map((id) => lines.find((l) => l.id === id)!);
  expect(failed(lines)).toEqual(['b', 'c']);
  // An edit elsewhere keeps them marked; the edited line itself shows as changed.
  expect(failed(lines.map((l) => (l.id === 'a' ? { ...l, text: words(5) } : l)))).toEqual([
    'b',
    'c',
  ]);
  expect(failed(lines.map((l) => (l.id === 'b' ? { ...l, text: words(5) } : l)))).toEqual(['c']);
  // A line keeps the chapter it was rendered in when it moves across a heading.
  expect(failed(byId('h1', 'a', 'b', 'h2', 'c'))).toEqual(['b', 'c']);
  expect(failed(byId('h1', 'h2', 'a', 'b', 'c'))).toEqual(['b', 'c']);
  // A chapter added after the render does not move the rendered ones.
  expect(failed([...lines, line('h3', '# Three'), line('d', words(3))])).toEqual(['b', 'c']);
  // A heading removed since: its lines were still rendered in the failed chapter.
  expect(failed(byId('h1', 'a', 'b', 'c'))).toEqual(['b', 'c']);
  expect(linesInFailedChapters(lines, 1, '', chapters).size).toBe(0);
  expect(
    failed(lines, [
      { title: 'One', status: 'done' },
      { title: 'Two', status: 'done' },
    ]),
  ).toEqual([]);
});

it('keeps failed marks after a punctuation-only chapter is deleted', () => {
  const lines = [line('h1', '# One'), line('p', '…'), line('h2', '# Two'), line('b', words(20))];
  const key = storyTimingKey(lines, 1);
  const edited = lines.filter((item) => item.id !== 'p');
  expect([...linesInFailedChapters(edited, 1, key, [{ title: 'Two', status: 'failed' }])]).toEqual([
    'b',
  ]);
});

it('does not move a failed mark when a silent line and a heading are deleted', () => {
  const lines = [
    line('h2', '# Two'),
    line('alpha', words(20)),
    line('h3', '# Three'),
    line('beta', words(20)),
    line('p', '…'),
    line('h4', '# Four'),
  ];
  const key = storyTimingKey(lines, 1);
  const edited = lines.filter((item) => !['p', 'h4'].includes(item.id));
  expect([
    ...linesInFailedChapters(edited, 1, key, [
      { title: 'Two', status: 'done' },
      { title: 'Three', status: 'failed' },
    ]),
  ]).toEqual(['beta']);
});

it('keeps measured timing for a render saved before silent lines were marked', () => {
  const lines = [line('a', words(20)), line('p', '…')];
  const render = {
    script: storyTimingKey(lines, 1)
      .replace('story-timing:v4:', 'story-timing:v3:')
      .replace(/[~#](?=,|$)/g, ''),
    chapters: [{ title: 'Story', status: 'done', duration_s: 100 }],
  };
  expect(storyTimeline(lines, 1, render).measured).toBe(true);
});

it('keeps each failed mark in its chapter after headings are deleted', () => {
  const lines = [
    line('ha', '# A'),
    line('a', words(20)),
    line('he', '# Empty'),
    line('hf', '# Also empty'),
    line('hb', '# B'),
    line('b', words(20)),
    line('hc', '# C'),
    line('c', words(20)),
  ];
  const key = storyTimingKey(lines, 1);
  const edited = lines.filter((item) => !['hf', 'hc'].includes(item.id));
  expect([
    ...linesInFailedChapters(edited, 1, key, [
      { title: 'A', status: 'done' },
      { title: 'B', status: 'done' },
      { title: 'C', status: 'failed' },
    ]),
  ]).toEqual(['c']);
});

it('marks nothing when a render saved before line kinds were recorded lost a line', () => {
  const lines = [
    line('h1', '# One'),
    line('a', words(20)),
    line('h2', '# Two'),
    line('b', words(20)),
  ];
  const legacy = storyTimingKey(lines, 1)
    .replace('story-timing:v4:', 'story-timing:v3:')
    .replace(/[~#](?=,|$)/g, '');
  const chapters = [
    { title: 'One', status: 'done' },
    { title: 'Two', status: 'failed' },
  ] as const;
  expect([...linesInFailedChapters(lines, 1, legacy, chapters)]).toEqual(['b']);
  const edited = lines.filter((item) => item.id !== 'h1');
  expect([...linesInFailedChapters(edited, 1, legacy, chapters)]).toEqual([]);
});
