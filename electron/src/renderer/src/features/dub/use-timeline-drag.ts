import { useMemo, useRef, useState, type RefObject } from 'react';
import { clampSegmentEdit, snapCandidates, snapTime } from '@shared/utils/timeline';
import type { DubSegment } from './dub-session';
import { moveResizeDubSegment } from './dub-session';

type Gesture = {
  index: number;
  id: string;
  mode: 'start' | 'end' | 'move';
  pointerId: number;
  x: number;
  secondsPerPixel: number;
  start: number;
  end: number;
};

/**
 * Dragging a cue on the timeline: its body moves it, its edges trim it, and
 * either snaps to speech onsets, neighbouring cues and the playhead unless Alt
 * is held. `effective` is the cue list with the drag applied, for drawing.
 */
export function useTimelineDrag({
  segments,
  disabled,
  duration,
  editDuration,
  timelineWidth,
  host,
  onsets,
  playhead,
  onSelect,
}: {
  segments: DubSegment[];
  disabled: boolean;
  duration: number;
  editDuration: number;
  timelineWidth: number;
  host: RefObject<HTMLElement | null>;
  onsets: number[];
  playhead: number;
  onSelect: (id: string) => void;
}) {
  const gesture = useRef<Gesture | null>(null);
  const liveRef = useRef<{ id: string; start: number; end: number } | null>(null);
  const [live, setLive] = useState<{ id: string; start: number; end: number } | null>(null);
  const effective = useMemo(
    () =>
      live
        ? segments.map((segment) =>
            segment.id === live.id ? { ...segment, start: live.start, end: live.end } : segment,
          )
        : segments,
    [live, segments],
  );

  const begin = (event: React.PointerEvent<HTMLDivElement>, index: number) => {
    const width = host.current?.clientWidth;
    if (disabled || event.button !== 0 || !width) return;
    if (((effective[index].end - effective[index].start) / duration) * timelineWidth < 16) return;
    const segment = effective[index];
    const mode =
      (event.target as HTMLElement).dataset.edge === 'start'
        ? 'start'
        : (event.target as HTMLElement).dataset.edge === 'end'
          ? 'end'
          : 'move';
    gesture.current = {
      index,
      id: segment.id,
      mode,
      pointerId: event.pointerId,
      x: event.clientX,
      secondsPerPixel: duration / width,
      start: segment.start,
      end: segment.end,
    };
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* Pointer capture is absent in some embedded/test DOMs. */
    }
    onSelect(segment.id);
  };

  const move = (event: React.PointerEvent<HTMLDivElement>) => {
    const active = gesture.current;
    if (!active) return;
    const delta = (event.clientX - active.x) * active.secondsPerPixel;
    const proposed =
      active.mode === 'move'
        ? { start: active.start + delta, end: active.end + delta }
        : active.mode === 'start'
          ? { start: active.start + delta, end: active.end }
          : { start: active.start, end: active.end + delta };
    let snapped = proposed;
    if (!event.altKey) {
      const edge = active.mode === 'end' ? proposed.end : proposed.start;
      const candidates = snapCandidates({
        onsets,
        prevEnd: segments[active.index - 1]?.end,
        nextStart: segments[active.index + 1]?.start,
        playhead,
        pxPerSec: 1 / active.secondsPerPixel,
        t: edge,
      });
      const result = snapTime(edge, candidates, 8 * active.secondsPerPixel);
      if (result.candidate != null) {
        if (active.mode === 'move') {
          const length = active.end - active.start;
          snapped = { start: result.time, end: result.time + length };
        } else if (active.mode === 'start') snapped = { ...proposed, start: result.time };
        else snapped = { ...proposed, end: result.time };
      }
    }
    const next = clampSegmentEdit(segments, active.index, active.mode, snapped, {
      allowOverlap: event.altKey,
      duration: editDuration,
    });
    liveRef.current = { id: active.id, ...next };
    setLive(liveRef.current);
  };

  const finish = (event: React.PointerEvent<HTMLDivElement>, commit = true) => {
    const active = gesture.current;
    gesture.current = null;
    const current = liveRef.current;
    if (commit && active && current?.id === active.id)
      moveResizeDubSegment(
        active.id,
        {
          start: current.start,
          end: current.end,
        },
        active.mode,
      );
    liveRef.current = null;
    setLive(null);
    try {
      if (event.currentTarget.hasPointerCapture(event.pointerId))
        event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* Pointer capture is absent in some embedded/test DOMs. */
    }
  };

  return { live, effective, begin, move, finish };
}
