import { act, cleanup, fireEvent, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getPlaybackSeekId,
  publishPlaybackClock,
  resetPlaybackClock,
} from '@/lib/audio/playback-clock';
import { dubReview, isReviewed, setReviewLoop } from './dub-review';
import type { DubPageModel } from './use-dub-page-model';
import { useDubReviewKeys } from './use-dub-review-keys';

const lines = [
  { id: 'a', start: 0, end: 2, text: 'Hola', text_original: 'Hello' },
  { id: 'b', start: 2, end: 5, text: 'Adiós', text_original: 'Bye' },
];

function model(overrides: Record<string, unknown> = {}) {
  return {
    session: { jobId: 'job', segments: lines },
    selectedSegmentId: 'a',
    selectTranscriptSegment: vi.fn(),
    previewPlayer: { current: null },
    playbackSource: 'review-test',
    preview: 'es',
    source: 'media',
    cueRangeForTrack: (_track: string, cue?: { start: number; end: number }) => cue,
    canSeekPreview: true,
    hasMonitor: true,
    switchPreview: vi.fn(),
    previewTracks: ['es'],
    code: 'es',
    landing: false,
    ...overrides,
  } as unknown as DubPageModel;
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  dubReview.setState(() => ({ rate: 1, loop: false, reviewed: {} }));
  resetPlaybackClock('review-test');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('steps lines, plays, compares, changes speed and marks checked from the keyboard', () => {
  const props = model();
  renderHook(() => useDubReviewKeys(props));
  fireEvent.keyDown(window, { key: 'ArrowDown' });
  expect(props.selectTranscriptSegment).toHaveBeenCalledWith('b');
  const before = getPlaybackSeekId('review-test');
  fireEvent.keyDown(window, { key: ' ' });
  expect(getPlaybackSeekId('review-test')).toBeGreaterThan(before);
  fireEvent.keyDown(window, { key: 'o' });
  expect(props.switchPreview).toHaveBeenCalledWith('original');
  fireEvent.keyDown(window, { key: '.' });
  expect(dubReview.state.rate).toBe(1.25);
  fireEvent.keyDown(window, { key: 'L' });
  expect(dubReview.state.loop).toBe(true);
  // R marks the selected line and moves to the next.
  fireEvent.keyDown(window, { key: 'r' });
  expect(isReviewed(dubReview.state.reviewed, 'job:es', lines[0])).toBe(true);
  expect(props.selectTranscriptSegment).toHaveBeenLastCalledWith('b');
});

it('leaves keys alone while typing, in menus and with a modifier held', () => {
  const props = model();
  renderHook(() => useDubReviewKeys(props));
  const { getByRole } = render(
    <>
      <textarea />
      <button type="button">Go</button>
    </>,
  );
  fireEvent.keyDown(getByRole('textbox'), { key: 'r' });
  fireEvent.keyDown(getByRole('textbox'), { key: 'ArrowDown' });
  // Space on a button presses the button.
  const before = getPlaybackSeekId('review-test');
  fireEvent.keyDown(getByRole('button'), { key: ' ' });
  fireEvent.keyDown(window, { key: 'r', ctrlKey: true });
  expect(props.selectTranscriptSegment).not.toHaveBeenCalled();
  expect(dubReview.state.reviewed).toEqual({});
  expect(getPlaybackSeekId('review-test')).toBe(before);
});

it('replays the selected line when it plays out with loop on, not after a scrub elsewhere', () => {
  act(() => setReviewLoop(true));
  renderHook(() => useDubReviewKeys(model()));
  const before = getPlaybackSeekId('review-test');
  act(() => publishPlaybackClock('review-test', 1, 10));
  act(() => vi.advanceTimersByTime(300));
  expect(getPlaybackSeekId('review-test')).toBe(before);
  act(() => publishPlaybackClock('review-test', 2, 10));
  act(() => vi.advanceTimersByTime(300));
  const looped = getPlaybackSeekId('review-test');
  expect(looped).toBeGreaterThan(before);
});

it('keeps the chosen speed on the player', () => {
  const player = document.createElement('video');
  act(() => dubReview.setState((state) => ({ ...state, rate: 1.5 })));
  renderHook(() => useDubReviewKeys(model({ previewPlayer: { current: player } })));
  expect(player.playbackRate).toBe(1.5);
});
