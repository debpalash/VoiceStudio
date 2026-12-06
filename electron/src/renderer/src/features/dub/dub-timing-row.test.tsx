import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubTimingRow, TIMING_PX_PER_SECOND, timingBlockHeight } from './dub-timing-row';
import { moveResizeDubSegment } from './dub-session';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { seconds?: string }) =>
      values?.seconds ? `${key}:${values.seconds}` : key,
  }),
}));
vi.mock('./dub-session', () => ({ moveResizeDubSegment: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const first = { id: 'a', start: 0, end: 4, text: 'Hola', text_original: 'Hello' };
const second = { id: 'b', start: 6, end: 9, text: 'Adiós', text_original: 'Bye' };

function row(overrides: Record<string, unknown> = {}) {
  const props = {
    busy: false,
    find: { query: '', activeRange: () => ({}) },
    index: 1,
    issueSeverities: new Map(),
    onEdit: vi.fn(),
    playbackSource: 'dub-preview',
    previewDubSegment: vi.fn(),
    previewingSegmentId: null,
    readySpeechIds: new Set<string>(),
    seekToSegment: vi.fn(),
    segment: second,
    selectedSegmentId: null,
    session: { segments: [first, second], recovery: null },
    setSelectedSegmentId: vi.fn(),
    ...overrides,
  } as unknown as Parameters<typeof DubTimingRow>[0];
  const view = render(<DubTimingRow {...props} />);
  return { props, view };
}

const slot = (name: string) => document.querySelector<HTMLElement>(`[data-slot="${name}"]`);
const edge = (name: string) => document.querySelector<HTMLElement>(`[data-timing-edge="${name}"]`)!;

it('draws a line as tall as it is long, with the pause before it', () => {
  row();
  expect(slot('timing-block')!.style.height).toBe(`${3 * TIMING_PX_PER_SECOND}px`);
  expect(slot('timing-gap')).toHaveTextContent('segmentEditing.pause:2.0');
  expect(slot('timing-overlap')).toBeNull();
  expect(screen.getByText('segmentEditing.span:3.0')).toBeInTheDocument();
});

it('keeps a very short or very long line readable', () => {
  expect(timingBlockHeight(0, 0.2)).toBe(30);
  expect(timingBlockHeight(0, 600)).toBe(240);
});

it('flags a line that starts before the previous one ends', () => {
  const early = { ...second, start: 3.5 };
  row({ segment: early, session: { segments: [first, early], recovery: null } });
  expect(slot('timing-overlap')).toHaveTextContent('segmentEditing.overlap');
  expect(slot('timing-gap')).toBeNull();
});

it('selects and seeks on click, and opens the text on double click', () => {
  const { props } = row();
  const line = screen.getByRole('button', { name: /clone.text_label 2/ });
  fireEvent.click(line);
  expect(props.setSelectedSegmentId).toHaveBeenCalledWith('b');
  expect(props.seekToSegment).toHaveBeenCalledWith(second);
  fireEvent.doubleClick(line);
  expect(props.onEdit).toHaveBeenCalledWith('b');
});

it('retimes the end by dragging the bottom edge, committing once on release', () => {
  row();
  fireEvent.pointerDown(edge('end'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('end'), { clientY: 100 + TIMING_PX_PER_SECOND, pointerId: 1 });
  expect(moveResizeDubSegment).not.toHaveBeenCalled();
  expect(slot('timing-block')!.style.height).toBe(`${4 * TIMING_PX_PER_SECOND}px`);
  fireEvent.pointerUp(edge('end'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenCalledWith('b', { start: 6, end: 10 }, 'end');
});

it('stops the start edge at the previous line', () => {
  row();
  fireEvent.pointerDown(edge('start'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('start'), { clientY: 100 - 10 * TIMING_PX_PER_SECOND, pointerId: 1 });
  fireEvent.pointerUp(edge('start'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenCalledWith('b', { start: 4, end: 9 }, 'start');
});

it('stops the last line at the end of the recording, dragged or moved', () => {
  row({ mediaDuration: 10 });
  fireEvent.pointerDown(edge('end'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('end'), { clientY: 100 + 5 * TIMING_PX_PER_SECOND, pointerId: 1 });
  fireEvent.pointerUp(edge('end'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenLastCalledWith('b', { start: 6, end: 10 }, 'end');
  fireEvent.pointerDown(edge('move'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('move'), { clientY: 100 + 5 * TIMING_PX_PER_SECOND, pointerId: 1 });
  fireEvent.pointerUp(edge('move'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenLastCalledWith('b', { start: 7, end: 10 }, 'move');
});

it('offers no retiming while the project is busy', () => {
  row({ busy: true });
  expect(document.querySelector('[data-timing-edge]')).toBeNull();
});

it('shows how far an overflowing line runs over', () => {
  const over = { ...second, fit_status: { status: 'overflows', overflow_s: 0.8 } };
  row({ segment: over, session: { segments: [first, over], recovery: null } });
  expect(slot('timing-block')).toHaveAttribute('data-fit', 'over');
  expect(screen.getByText('+segmentEditing.span:0.8')).toBeInTheDocument();
});

it('moves a whole line by its grip, keeping its length and stopping at the next line', () => {
  const third = { id: 'c', start: 10, end: 12, text: 'Fin', text_original: 'End' };
  row({ session: { segments: [first, second, third], recovery: null } });
  fireEvent.pointerDown(edge('move'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('move'), { clientY: 100 + 5 * TIMING_PX_PER_SECOND, pointerId: 1 });
  fireEvent.pointerUp(edge('move'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenCalledWith('b', { start: 7, end: 10 }, 'move');
});

it('lets a subtitle-only timeline grow past its last cue', async () => {
  const { dubCueEditDuration } = await import('./dub-cue-playback');
  // No source recording: nothing caps the timeline, unlike a media-backed project.
  expect(dubCueEditDuration({ duration: 9, subtitleOnly: true })).toBeUndefined();
  expect(dubCueEditDuration({ duration: 10, subtitleOnly: false })).toBe(10);
  row({ mediaDuration: dubCueEditDuration({ duration: 9, subtitleOnly: true }) });
  fireEvent.pointerDown(edge('end'), { button: 0, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(edge('end'), { clientY: 100 + 3 * TIMING_PX_PER_SECOND, pointerId: 1 });
  fireEvent.pointerUp(edge('end'), { pointerId: 1 });
  expect(moveResizeDubSegment).toHaveBeenLastCalledWith('b', { start: 6, end: 12 }, 'end');
});

it('follows the line where the previewed track plays it, not its source times', async () => {
  const { publishPlaybackClock, resetPlaybackClock } = await import('@/lib/audio/playback-clock');
  const { act } = await import('@testing-library/react');
  try {
    // Source cue is 6–9s; the fitted dub plays it at 20–24s.
    const { view, props } = row({ playbackRange: { start: 20, end: 24 } });
    act(() => publishPlaybackClock('dub-preview', 7, 60));
    expect(slot('timing-playhead')).toBeNull();
    act(() => publishPlaybackClock('dub-preview', 22, 60));
    expect(slot('timing-playhead')?.style.top).toBe('50%');
    // A track that lacks the line shows no playhead at all.
    view.rerender(<DubTimingRow {...props} playbackRange={undefined} />);
    expect(slot('timing-playhead')).toBeNull();
  } finally {
    resetPlaybackClock('dub-preview');
  }
});
