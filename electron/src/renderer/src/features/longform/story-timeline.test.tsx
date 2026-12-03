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
import { StoryTimeline, rulerStep } from './story-timeline';
import { clipAt, formatLineTime, STORY_PLAYBACK, storyTimeline } from './story-timeline-model';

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

it('keeps about a dozen ruler labels in view', () => {
  expect(rulerStep(30)).toBe(5);
  expect(rulerStep(600)).toBe(60);
  expect(rulerStep(10 * 3600)).toBe(3600);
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
  expect(playhead?.style.left).toBe('50%');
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
