import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubTimeline } from './dub-timeline';
import { TIMELINE_ELEMENT_LIMIT, cueAtPoint, timelineElementIndexes } from './timeline-paint';
import { moveResizeDubSegment } from './dub-session';
import { requestPlaybackRange, requestPlaybackSeek } from '@/lib/audio/playback-clock';
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./dub-session', () => ({ deleteDubSegment: vi.fn(), moveResizeDubSegment: vi.fn() }));
const clock = vi.hoisted(() => ({ duration: 1980, time: 0 }));
vi.mock('@/lib/audio/playback-clock', () => ({
  usePlaybackClock: () => clock,
  requestPlaybackRange: vi.fn(),
  requestPlaybackSeek: vi.fn(),
}));
beforeEach(() => {
  clock.duration = 1980;
  vi.clearAllMocks();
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
it('uses the pointer-down scale even when playback duration grows mid-drag', () => {
  clock.duration = 10;
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1000);
  const segments = [{ id: 'a', start: 2, end: 3, text: 'Cue', text_original: 'Cue' }];
  const view = (sourceDuration: number) => (
    <DubTimeline
      segments={segments}
      mediaDuration={sourceDuration}
      disabled={false}
      selectedId={null}
      onSelect={vi.fn()}
    />
  );
  const { rerender } = render(view(10));
  const cue = screen.getByRole('option');
  fireEvent.pointerDown(cue, { button: 0, pointerId: 1, clientX: 100 });
  clock.duration = 20;
  rerender(view(20));
  fireEvent.pointerMove(cue, { pointerId: 1, clientX: 200, altKey: true });
  fireEvent.pointerUp(cue, { pointerId: 1, clientX: 200 });
  expect(moveResizeDubSegment).toHaveBeenCalledWith('a', { start: 3, end: 4 }, 'move');
});
it('seeks on the timeline for the track that was visible when it was clicked', () => {
  render(
    <DubTimeline
      segments={[]}
      disabled={false}
      selectedId={null}
      onSelect={vi.fn()}
      playbackSource="dub-project"
      playbackTrack="es"
      mediaDuration={1980}
    />,
  );
  const timeline = screen.getByRole('listbox');
  vi.spyOn(timeline, 'getBoundingClientRect').mockReturnValue(new DOMRect(100, 0, 400, 48));
  fireEvent.click(timeline, { clientX: 200 });
  expect(requestPlaybackSeek).toHaveBeenCalledWith('dub-project', 495, {
    track: 'es',
    deferClamping: true,
  });
});
it('keeps short segments proportional on long recordings and offers zoom', () => {
  render(
    <DubTimeline
      segments={[
        { id: 'a', start: 0, end: 1, text: 'a', text_original: 'a' },
        { id: 'b', start: 2, end: 3, text: 'b', text_original: 'b' },
      ]}
      disabled={false}
      mediaDuration={1980}
      selectedId={null}
      onSelect={vi.fn()}
    />,
  );
  const options = screen.getAllByRole('option');
  expect(parseFloat(options[0].style.width)).toBeCloseTo(100 / 1980, 4);
  expect(parseFloat(options[0].style.width)).toBeLessThan(parseFloat(options[1].style.left));
  fireEvent.click(screen.getByRole('button', { name: 'trimmer.zoom_in' }));
  expect(screen.getByRole('listbox', { name: 'stories.timeline' }).style.width).toBe('200%');
  fireEvent.click(screen.getByRole('button', { name: 'trimmer.fit_all' }));
  expect(screen.getByRole('listbox', { name: 'stories.timeline' }).style.width).toBe('100%');
});
it('snaps to an onset with S but leaves Mod+S and Alt+S alone', () => {
  render(
    <DubTimeline
      segments={[{ id: 'a', start: 0.2, end: 1, text: 'a', text_original: 'a' }]}
      disabled={false}
      mediaDuration={10}
      onsets={[0.25]}
      selectedId={null}
      onSelect={vi.fn()}
    />,
  );
  const segment = screen.getByRole('option');
  fireEvent.keyDown(segment, { key: 's', metaKey: true });
  fireEvent.keyDown(segment, { key: 's', ctrlKey: true });
  fireEvent.keyDown(segment, { key: 's', altKey: true });
  expect(moveResizeDubSegment).not.toHaveBeenCalled();
  fireEvent.keyDown(segment, { key: 's' });
  expect(moveResizeDubSegment).toHaveBeenCalledWith(
    'a',
    expect.objectContaining({ start: 0.25 }),
    'start',
  );
});

it('allows Enter to activate the cue play button', () => {
  clock.duration = 10;
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1000);
  const segments = [{ id: 'a', start: 0, end: 2, text: 'Cue', text_original: 'Cue' }];
  render(
    <DubTimeline
      segments={segments}
      mediaDuration={10}
      disabled={false}
      selectedId="a"
      onPreviewSegment={vi.fn()}
      onSelect={vi.fn()}
    />,
  );
  const play = screen.getByRole('button', { name: 'player.play 1' });
  expect(screen.getByRole('listbox')).not.toContainElement(play);
  expect(screen.getByRole('listbox')).not.toContainElement(
    screen.getByRole('button', { name: 'dub.live_preview' }),
  );
  expect(fireEvent.keyDown(play, { key: 'Enter' })).toBe(true);
  fireEvent.click(play);
  expect(requestPlaybackRange).toHaveBeenCalledExactlyOnceWith(
    'dub-preview',
    0,
    2,
    undefined,
    undefined,
  );
});

// A long dub mounted one element per cue on every visit to Dubbing; only focus, selection and grabbable cues get elements.
it('bounds cue elements on long dubs and keeps painted cues selectable', () => {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1000);
  const segments = Array.from({ length: 2000 }, (_, index) => ({
    id: `cue-${index}`,
    start: index,
    end: index + 0.8,
    text: 't',
    text_original: 't',
  }));
  const onSelect = vi.fn();
  render(
    <DubTimeline
      segments={segments}
      disabled={false}
      mediaDuration={2000}
      selectedId="cue-700"
      onSelect={onSelect}
    />,
  );
  const options = screen.getAllByRole('option');
  expect(options.length).toBeLessThanOrEqual(TIMELINE_ELEMENT_LIMIT);
  expect(options.map((option) => option.dataset.timelineSegment)).toEqual(['cue-700']);
  expect(options[0].getAttribute('aria-posinset')).toBe('701');
  expect(options[0].getAttribute('aria-setsize')).toBe('2000');
  const timeline = screen.getByRole('listbox');
  vi.spyOn(timeline, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 1000, 48));
  fireEvent.click(timeline, { clientX: 308.6, clientY: 24 });
  expect(onSelect).toHaveBeenCalledWith('cue-617');
  expect(requestPlaybackSeek).not.toHaveBeenCalled();
});

it('keeps every nearby cue an element once zoomed in', () => {
  const segments = Array.from({ length: 2000 }, (_, index) => ({
    id: `c${index}`,
    start: index,
    end: index + 0.8,
  }));
  const indexes = timelineElementIndexes(segments, {
    duration: 2000,
    width: 16000,
    viewStart: 1000,
    viewEnd: 1030,
    keep: new Set(['c3']),
  });
  expect(indexes[0]).toBe(3);
  expect(indexes.slice(1)).toEqual(Array.from({ length: 91 }, (_, i) => 970 + i));
});

// The first click turns a sub-pixel cue into an element; the second must still find it.
it('double-clicking a tiny painted cue selects and plays it', () => {
  clock.duration = 2000;
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1000);
  const segments = Array.from({ length: 2000 }, (_, index) => ({
    id: `cue-${index}`,
    start: index,
    end: index + 0.8,
    text: 't',
    text_original: 't',
  }));
  const onSelect = vi.fn();
  const { rerender } = render(
    <DubTimeline
      segments={segments}
      disabled={false}
      mediaDuration={2000}
      selectedId={null}
      onSelect={onSelect}
    />,
  );
  const timeline = screen.getByRole('listbox');
  vi.spyOn(timeline, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 1000, 48));
  fireEvent.click(timeline, { clientX: 308.6, clientY: 24 });
  expect(onSelect).toHaveBeenLastCalledWith('cue-617');
  rerender(
    <DubTimeline
      segments={segments}
      disabled={false}
      mediaDuration={2000}
      selectedId="cue-617"
      onSelect={onSelect}
    />,
  );
  fireEvent.click(timeline, { clientX: 308.925, clientY: 24 });
  fireEvent.doubleClick(timeline, { clientX: 308.925, clientY: 24 });
  expect(onSelect).toHaveBeenLastCalledWith('cue-617');
  expect(requestPlaybackRange).toHaveBeenCalledWith(
    'dub-preview',
    617,
    617.8,
    undefined,
    undefined,
  );
  expect(requestPlaybackSeek).not.toHaveBeenCalled();
});

it('scrubs from the strips above and below the cues', () => {
  const cues = [{ id: 'a', start: 0, end: 10 }];
  const at = (y: number) => cueAtPoint(cues, { x: 50, y, width: 1000, height: 48, duration: 100 });
  expect(at(24)).toBe(0);
  expect(at(2)).toBeNull();
  expect(at(46)).toBeNull();
});
