export const MIN_SEG_DUR: number;
export const MAX_OVERLAP: number;
export const SNAP_PX: number;

export interface TimelineSegment {
  id: string | number;
  start: number;
  end: number;
  speed?: number;
  original_duration?: number;
}

export function clampSegmentEdit(
  segments: TimelineSegment[],
  index: number,
  mode: 'start' | 'end' | 'move',
  proposed: { start: number; end: number },
  // Required so every edit states the media's length (undefined when unknown):
  // a line must never be moved or stretched past the end of the recording.
  options: { allowOverlap?: boolean; duration: number | undefined },
): { start: number; end: number };
export function commitMoveResize<T extends TimelineSegment>(
  segment: T,
  timing: { start: number; end: number },
  options?: { preservePrecision?: boolean; mode?: 'start' | 'end' | 'move' },
): T;
export function detectOverlaps(segments: TimelineSegment[], epsilon?: number): Set<string>;
export function snapCandidates(options: {
  onsets?: number[];
  prevEnd?: number;
  nextStart?: number;
  playhead?: number;
  pxPerSec: number;
  t: number;
}): number[];
export function snapTime(
  time: number,
  candidates: number[],
  thresholdSeconds: number,
): { time: number; candidate: number | null };
export function nearestOnset(time: number, onsets: number[]): number | null;
