import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import type { MediaPlayerInstance } from '@/components/media-player';
import { requestPlaybackSeek } from '@/lib/audio/playback-clock';
import type { Line } from './longform-session';
import {
  bladeIndex,
  nextMarked,
  setRangeEnd,
  splitStoryLine,
  toggleMark,
  type PlayRange,
} from './story-edit-tools';
import { noteSelectedStoryLine, revealStoryLine, selectedStoryLine } from './story-timeline-data';
import { clipAt, STORY_PLAYBACK, type TimelineClip } from './story-timeline-model';

const NO_RANGE: PlayRange = { in: null, out: null };

/**
 * The timeline's editing tools: review marks, the blade, and the in/out range.
 * The actions read the latest state through a ref, so a key handler bound once
 * can call them.
 */
export function useTimelineEdits({
  lines,
  clips,
  src,
  time,
  canStep,
  player,
  onChangeLines,
}: {
  lines: Line[];
  clips: TimelineClip[];
  src: string | null;
  /** The playhead, for stopping at the out point. */
  time: number;
  /** A render whose clips match its audio. */
  canStep: boolean;
  player: RefObject<MediaPlayerInstance | null>;
  onChangeLines?: (lines: Line[]) => void;
}) {
  const [range, setRange] = useState<PlayRange>(NO_RANGE);
  // A new render has different timings: its range starts empty.
  useEffect(() => setRange(NO_RANGE), [src]);
  const latest = useRef({ lines, clips, canStep, onChangeLines, range });
  useEffect(() => {
    latest.current = { lines, clips, canStep, onChangeLines, range };
  });
  // The last mark jumped to, and the playhead then: a mark in a chapter that
  // failed to render has no clip and doesn't move the playhead, so the next
  // jump starts from the mark itself rather than the line under the playhead.
  // While a jump's seek is in flight the playhead is still at `from`; once it
  // lands, `from` is forgotten, so returning there later (J) doesn't count.
  const markCursor = useRef<{ id: string; at: number; from?: number } | null>(null);
  useEffect(() => {
    const cursor = markCursor.current;
    if (cursor?.from !== undefined && Math.abs(time - cursor.at) < 0.05) cursor.from = undefined;
  }, [time]);

  const actions = useMemo(() => {
    /** The line edits act on: the one under the playhead, else the selected line. */
    const currentLine = () => {
      const media = player.current;
      if (media && latest.current.canStep)
        return clipAt(latest.current.clips, media.currentTime)?.id ?? null;
      return selectedStoryLine();
    };
    return {
      markLine() {
        const { lines: all, onChangeLines: change } = latest.current;
        const id = currentLine();
        if (change && id) change(toggleMark(all, id));
      },
      blade() {
        const media = player.current;
        const {
          lines: all,
          clips: laid,
          onChangeLines: change,
          canStep: measured,
        } = latest.current;
        if (!media || !change || !measured) return;
        const clip = clipAt(laid, media.currentTime);
        const line = clip && all.find((l) => l.id === clip.id);
        if (!clip || !line) return;
        const fraction = (media.currentTime - clip.start) / Math.max(clip.end - clip.start, 0.001);
        const next = splitStoryLine(all, clip.id, bladeIndex(line.text, fraction));
        if (next) change(next);
      },
      stepMark(direction: -1 | 1) {
        const { lines: all, clips: laid, canStep: measured } = latest.current;
        const now = player.current?.currentTime ?? 0;
        // Without a measured render the selection is the cursor (each jump selects
        // its mark), so a line picked by hand always counts.
        const cursor = measured ? markCursor.current : null;
        const from =
          cursor &&
          [cursor.at, cursor.from].some((t) => t !== undefined && Math.abs(t - now) < 0.05)
            ? cursor.id
            : currentLine();
        const target = nextMarked(all, from, direction);
        if (!target) return;
        noteSelectedStoryLine(target.id);
        revealStoryLine(target.id);
        const clip = measured && laid.find((c) => c.id === target.id);
        if (clip) requestPlaybackSeek(STORY_PLAYBACK, clip.start);
        markCursor.current = clip
          ? { id: target.id, at: clip.start, from: now }
          : { id: target.id, at: now };
      },
      setRangeAt(end: 'in' | 'out') {
        const media = player.current;
        if (media && latest.current.canStep)
          setRange((r) => setRangeEnd(r, end, media.currentTime));
      },
      clearRange() {
        setRange(NO_RANGE);
      },
    };
  }, [player]);

  // However playback starts (Space, L, the play button), from outside the range
  // it starts at the range's start: the in point, or 0 with only an out point.
  useEffect(() => {
    const media = player.current as (MediaPlayerInstance & EventTarget) | null;
    if (!media?.addEventListener) return;
    const onPlay = () => {
      const { in: from, out: to } = latest.current.range;
      const now = media.currentTime;
      if ((from !== null && now < from) || (to !== null && now >= to))
        media.currentTime = from ?? 0;
    };
    const clearForReview = () => {
      // A synchronous play event can precede React's next render.
      latest.current.range = NO_RANGE;
      setRange(NO_RANGE);
    };
    media.addEventListener('narration-review', clearForReview);
    media.addEventListener('play', onPlay);
    return () => {
      media.removeEventListener('narration-review', clearForReview);
      media.removeEventListener('play', onPlay);
    };
  }, [src, player]);
  // Playback stops at the out point, as editing suites play a marked range.
  useEffect(() => {
    const media = player.current;
    if (range.out !== null && media && !media.paused && time >= range.out) void media.pause();
  }, [time, range.out, player]);

  const marked = useMemo(
    () => new Set(lines.filter((line) => line.marked).map((line) => line.id)),
    [lines],
  );
  return { ...actions, range, marked };
}
