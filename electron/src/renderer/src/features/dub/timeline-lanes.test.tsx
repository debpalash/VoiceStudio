import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubTimeline } from './dub-timeline';
import { cueAtPoint } from './timeline-paint';
import { cueFit, rulerTicks, speakerLanes } from './timeline-lanes';
import type { DubSegment } from './dub-session';
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values ? `${key} ${JSON.stringify(values)}` : key,
  }),
}));
vi.mock('./dub-session', () => ({ deleteDubSegment: vi.fn(), moveResizeDubSegment: vi.fn() }));
vi.mock('@/lib/audio/playback-clock', () => ({
  usePlaybackClock: () => ({ duration: 10, time: 0 }),
  requestPlaybackRange: vi.fn(),
  requestPlaybackSeek: vi.fn(),
}));
beforeEach(() => {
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

const cue = (
  id: string,
  start: number,
  end: number,
  extra: Partial<DubSegment> = {},
): DubSegment => ({
  id,
  start,
  end,
  text: id,
  text_original: id,
  ...extra,
});

it('reads a measured fit first, then the estimate', () => {
  expect(cueFit({})).toBeNull();
  expect(
    cueFit({ plan: { status: 'impossible', est_dur_s: 3, available_s: 2, est_overrun_s: 1 } }),
  ).toEqual({ tone: 'over', overrun: 1 });
  expect(
    cueFit({ plan: { status: 'tight', est_dur_s: 2, available_s: 2, est_overrun_s: 0 } })?.tone,
  ).toBe('tight');
  expect(
    cueFit({
      plan: { status: 'impossible', est_dur_s: 3, available_s: 2, est_overrun_s: 1 },
      fit_status: { status: 'fits' },
    }),
  ).toEqual({ tone: 'fits', overrun: 0 });
  expect(cueFit({ fit_status: { status: 'overflows', overflow_s: 0.4 } })).toEqual({
    tone: 'over',
    overrun: 0.4,
  });
  expect(cueFit({ fit_status: { status: 'video_stretched' } })?.tone).toBe('tight');
});

it('gives each speaker a lane in order of first appearance and hit-tests within it', () => {
  const cues = [
    cue('a', 0, 2, { speaker_id: 'S1' }),
    cue('b', 1, 3, { speaker_id: 'S0' }),
    cue('c', 4, 5, { speaker_id: 'S1' }),
  ];
  const lanes = speakerLanes(cues);
  expect(lanes.names).toEqual(['S1', 'S0']);
  expect([...lanes.laneOf.values()]).toEqual([0, 1, 0]);
  const at = (y: number) =>
    cueAtPoint(cues, {
      x: 150,
      y,
      width: 1000,
      height: 56,
      duration: 10,
      lanes: { count: 2, laneOf: lanes.laneOf },
    });
  // At 1.5s both a and b play; the lane under the pointer decides.
  expect(at(14)).toBe(0);
  expect(at(42)).toBe(1);
  expect(speakerLanes([]).names).toEqual(['']);
  // Fixed lanes under the waveform strip: the strip and below the last lane scrub.
  const fixed = (y: number) =>
    cueAtPoint(cues, { x: 150, y, width: 1000, height: 400, duration: 10, lanes: { count: 2, laneOf: lanes.laneOf, top: 40, laneHeight: 30 } });
  expect(fixed(20)).toBeNull();
  expect(fixed(55)).toBe(0);
  expect(fixed(85)).toBe(1);
  expect(fixed(200)).toBeNull();
});

it('marks the ruler at round steps that keep labels apart', () => {
  expect(rulerTicks(10, 1000)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  expect(rulerTicks(600, 1000)).toEqual([0, 60, 120, 180, 240, 300, 360, 420, 480, 540, 600]);
  expect(rulerTicks(0, 1000)).toEqual([]);
});

it('shows fit on each cue and opens the fix from an overflow tail', () => {
  const onFixCue = vi.fn();
  const onSelect = vi.fn();
  const cues = [
    cue('a', 0, 2, { speaker_id: 'S0', fit_status: { status: 'fits' } }),
    cue('b', 3, 5, { speaker_id: 'S1', fit_status: { status: 'overflows', overflow_s: 0.8 } }),
  ];
  const view = render(
    <DubTimeline
      segments={cues}
      mediaDuration={10}
      disabled={false}
      selectedId={null}
      onSelect={onSelect}
      onFixCue={onFixCue}
    />,
  );
  expect(view.container.querySelector('[role="listbox"]')?.getAttribute('data-lanes')).toBe('2');
  expect(screen.getAllByRole('option')[1].getAttribute('aria-label')).toContain(
    'segmentEditing.fit_over_cue',
  );
  expect(
    view.container.querySelector('[data-timeline-segment="a"] [data-fit="fits"]'),
  ).not.toBeNull();
  const tail = view.container.querySelector<HTMLElement>('[data-overflow-cue="b"]')!;
  expect(tail.style.left).toBe('50%');
  expect(tail.style.width).toBe('8%');
  fireEvent.click(tail);
  expect(onSelect).toHaveBeenLastCalledWith('b');
  expect(onFixCue).toHaveBeenCalledWith('b');
  // The summary counts each kind; its overflow count jumps to that line.
  onSelect.mockClear();
  fireEvent.click(view.container.querySelector('[data-slot="timeline-next-overflow"]')!);
  expect(onSelect).toHaveBeenLastCalledWith('b');
  expect(view.container.querySelectorAll('[data-slot="timeline-lane-label"]')).toHaveLength(2);
});
