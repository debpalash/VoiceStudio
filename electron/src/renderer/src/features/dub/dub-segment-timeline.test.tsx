import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import {
  DubSegmentTimeline,
  SegmentTimelineToggle,
  useSegmentTimelineShown,
} from './dub-segment-timeline';
import type { DubPageModel } from './use-dub-page-model';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./dub-session', () => ({ deleteDubSegment: vi.fn(), moveResizeDubSegment: vi.fn() }));
vi.mock('./use-dub-onsets', () => ({ useDubOnsets: () => ({ onsets: [], peaks: [] }) }));
vi.mock('@/lib/audio/playback-clock', () => ({
  usePlaybackClock: () => ({ duration: 10, time: 0 }),
  requestPlaybackRange: vi.fn(),
  requestPlaybackSeek: vi.fn(),
}));
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('remembers whether the segment timeline is shown (#4717)', () => {
  const first = renderHook(() => useSegmentTimelineShown());
  expect(first.result.current[0]).toBe(false);
  act(() => first.result.current[1]());
  expect(first.result.current[0]).toBe(true);
  expect(renderHook(() => useSegmentTimelineShown()).result.current[0]).toBe(true);
});

it('toggles with a pressed state', () => {
  const onToggle = vi.fn();
  render(<SegmentTimelineToggle shown onToggle={onToggle} label="dub.segment_timeline" />);
  const button = screen.getByRole('button', { name: 'dub.segment_timeline' });
  expect(button.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(button);
  expect(onToggle).toHaveBeenCalledOnce();
});

it('draws every line of the project on the timeline and selects one', () => {
  const selectTranscriptSegment = vi.fn();
  const model = {
    session: {
      jobId: 'job',
      phase: 'editing',
      duration: 10,
      subtitleOnly: false,
      recovery: null,
      segments: [
        { id: 'a', start: 0, end: 2, text: 'One', text_original: 'One' },
        { id: 'b', start: 3, end: 5, text: 'Two', text_original: 'Two' },
      ],
    },
    busy: false,
    playbackSource: 'dub-preview',
    preview: 'original',
    source: 'blob:source',
    canSeekPreview: true,
    previewingSegmentId: null,
    selectedSegmentId: null,
    selectTranscriptSegment,
    cueRangeForTrack: () => null,
    readySpeechIds: new Set<string>(),
    regenerationBlock: undefined,
    issueSeverities: new Map(),
    previewDubSegment: vi.fn(),
  } as unknown as DubPageModel;
  render(<DubSegmentTimeline model={model} />);
  expect(screen.getByRole('listbox', { name: 'segmentEditing.timeline' })).toBeTruthy();
  const options = screen.getAllByRole('option');
  expect(options).toHaveLength(2);
  fireEvent.click(options[1]);
  expect(selectTranscriptSegment).toHaveBeenCalledWith('b');
});
