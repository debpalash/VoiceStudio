import { formatTimestamp } from '@shared/utils/timeFormat';
import {
  HeadphonesIcon,
  LoaderCircleIcon,
  PlayIcon,
  TriangleAlertIcon,
  ZoomInIcon,
  ZoomOutIcon,
  MaximizeIcon,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  clampSegmentEdit,
  detectOverlaps,
  nearestOnset,
  snapCandidates,
  snapTime,
} from '@shared/utils/timeline';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import {
  requestPlaybackRange,
  requestPlaybackSeek,
  usePlaybackClock,
} from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { deleteDubSegment, moveResizeDubSegment } from './dub-session';
import type { CueBounds } from './dub-cue-playback';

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

const formatTime = (seconds: number) => formatTimestamp(seconds, { decimals: 1 });

/** Above this many cues in reach, only grabbable cues get an element of their own. */
export const TIMELINE_ELEMENT_LIMIT = 120;
/** Narrower cues cannot start a drag (see `begin`), so they lose nothing on the canvas. */
const GRAB_MIN_PX = 16;
/** A click this close to a painted cue selects it; at fit-all zoom cues can be under a pixel. */
const PAINTED_HIT_PX = 3;

/**
 * Indexes of the cues that render as elements. Every cue used to be an element,
 * so a long dub mounted thousands of them on each visit to Dubbing. Within the
 * visible stretch (plus a viewport either side) all cues stay elements until
 * there are more than TIMELINE_ELEMENT_LIMIT; past that, only cues wide enough
 * to drag do, and the rest are painted. `keep` (focus, selection, a live drag)
 * always renders so keyboard focus and editing never land on a painted cue.
 */
export function timelineElementIndexes(
  segments: readonly { id: string; start: number; end: number }[],
  {
    duration,
    width,
    viewStart,
    viewEnd,
    keep,
  }: {
    duration: number;
    width: number;
    viewStart: number;
    viewEnd: number;
    keep: ReadonlySet<string>;
  },
): number[] {
  const pad = Math.max(0, viewEnd - viewStart);
  const from = viewStart - pad;
  const to = viewEnd + pad;
  const near: number[] = [];
  segments.forEach((segment, index) => {
    if (segment.end >= from && segment.start <= to) near.push(index);
  });
  const shown =
    near.length <= TIMELINE_ELEMENT_LIMIT
      ? near
      : near.filter((index) => {
          const segment = segments[index];
          return ((segment.end - segment.start) / duration) * width >= GRAB_MIN_PX;
        });
  const indexes = new Set(shown);
  segments.forEach((segment, index) => {
    if (keep.has(segment.id)) indexes.add(index);
  });
  return [...indexes].sort((a, b) => a - b);
}

export function DubTimeline({
  segments,
  disabled,
  mediaDuration,
  onsets = [],
  peaks = [],
  playbackSource = 'dub-preview',
  playbackTrack,
  playbackMediaSource,
  canPlay = true,
  canScrub = canPlay,
  playbackBounds,
  previewingId,
  selectedId,
  onSelect,
  onPreviewSegment,
  readyIds,
  auditionBlocked,
  issueSeverities,
}: {
  readyIds?: ReadonlySet<string>;
  auditionBlocked?: string;
  issueSeverities?: ReadonlyMap<string, 'error' | 'warning'>;
  segments: DubSegment[];
  disabled: boolean;
  mediaDuration?: number;
  onsets?: number[];
  peaks?: number[];
  playbackSource?: string;
  playbackTrack?: string;
  playbackMediaSource?: string;
  canPlay?: boolean;
  canScrub?: boolean;
  playbackBounds?: (cue: DubSegment) => CueBounds | undefined;
  previewingId?: string | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onPreviewSegment?: (segment: DubSegment) => void;
}) {
  const { t } = useTranslation();
  const playback = usePlaybackClock(playbackSource);
  const cueBounds = (segment: DubSegment) => playbackBounds ? playbackBounds(segment) : segment;
  const playCue = (segment: DubSegment) => {
    if (!canPlay) return;
    const bounds = cueBounds(segment);
    if (bounds) requestPlaybackRange(playbackSource, bounds.start, bounds.end, playbackTrack, playbackMediaSource);
  };
  const host = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [timelineWidth, setTimelineWidth] = useState(1000);
  const onsetCanvas = useRef<HTMLCanvasElement>(null);
  const segmentRefs = useRef(new Map<string, HTMLDivElement>());
  const gesture = useRef<Gesture | null>(null);
  const liveRef = useRef<{ id: string; start: number; end: number } | null>(null);
  const [live, setLive] = useState<{
    id: string;
    start: number;
    end: number;
  } | null>(null);
  const [focusId, setFocusId] = useState<string | null>(selectedId || segments[0]?.id || null);
  const [editMode, setEditMode] = useState(false);
  const segmentCanvas = useRef<HTMLCanvasElement>(null);
  const paletteRef = useRef<HTMLSpanElement>(null);
  const [scroll, setScroll] = useState<{ left: number; width: number } | null>(null);
  const fitted = useMemo(() => {
    if (!canPlay || !playbackBounds) return [];
    return segments.flatMap((segment) => {
      const range = playbackBounds(segment);
      return range && (Math.abs(range.start - segment.start) > 0.05 || Math.abs(range.end - segment.end) > 0.05)
        ? [{ id: segment.id, start: range.start, end: range.end }]
        : [];
    });
  }, [canPlay, playbackBounds, segments]);
  const duration = Math.max(
    0.3,
    Number.isFinite(mediaDuration) ? Number(mediaDuration) : 0,
    playback.duration,
    ...segments.map((segment) => segment.end),
    ...fitted.map((range) => range.end),
  );
  const editDuration = Number.isFinite(mediaDuration) && Number(mediaDuration) > 0
    ? Number(mediaDuration)
    : duration;
  const effective = useMemo(
    () =>
      live
        ? segments.map((segment) =>
            segment.id === live.id ? { ...segment, start: live.start, end: live.end } : segment,
          )
        : segments,
    [live, segments],
  );
  const overlaps = useMemo(() => detectOverlaps(effective), [effective]);
  const elementIndexes = useMemo(() => {
    const keep = new Set<string>();
    for (const id of [focusId ?? segments[0]?.id, selectedId, live?.id]) if (id) keep.add(id);
    const hostWidth = Math.max(1, timelineWidth);
    // Until the viewport has a size (first frame, hidden), treat all of it as in view.
    const view = scroll && scroll.width > 0 ? scroll : null;
    return timelineElementIndexes(effective, {
      duration,
      width: hostWidth,
      viewStart: view ? (view.left / hostWidth) * duration : 0,
      viewEnd: view ? ((view.left + view.width) / hostWidth) * duration : duration,
      keep,
    });
  }, [duration, effective, focusId, live?.id, scroll, segments, selectedId, timelineWidth]);
  const painted = useMemo(() => {
    const elements = new Set(elementIndexes);
    return effective.flatMap((_, index) => (elements.has(index) ? [] : [index]));
  }, [effective, elementIndexes]);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    let frame = 0;
    const read = () => {
      frame = 0;
      setScroll((current) =>
        current?.left === element.scrollLeft && current.width === element.clientWidth
          ? current
          : { left: element.scrollLeft, width: element.clientWidth },
      );
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(read);
    };
    read();
    element.addEventListener('scroll', schedule, { passive: true });
    const observer = new ResizeObserver(schedule);
    observer.observe(element);
    return () => {
      element.removeEventListener('scroll', schedule);
      observer.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, []);

  useEffect(() => {
    const canvas = segmentCanvas.current;
    const container = host.current;
    const palette = paletteRef.current;
    if (!canvas || !container || !palette) return;
    const draw = () => {
      const width = container.clientWidth;
      const height = container.clientHeight;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.min(8192, Math.max(1, Math.round(width * dpr)));
      canvas.height = Math.max(1, Math.round(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      const context = canvas.getContext('2d');
      if (!context) return;
      context.clearRect(0, 0, canvas.width, canvas.height);
      if (!painted.length) return;
      const colors: Record<string, string> = {};
      for (const swatch of palette.children)
        colors[(swatch as HTMLElement).dataset.tone ?? ''] = getComputedStyle(swatch).color;
      const inset = 4 * dpr;
      for (const index of painted) {
        const segment = effective[index];
        const tone = overlaps.has(segment.id)
          ? 'overlap'
          : (issueSeverities?.get(segment.id) ?? (readyIds?.has(segment.id) ? 'ready' : 'cue'));
        context.fillStyle = colors[tone] ?? colors.cue;
        const x = (segment.start / duration) * canvas.width;
        const w = ((segment.end - segment.start) / duration) * canvas.width;
        context.fillRect(x, inset, Math.max(1, w), Math.max(1, canvas.height - inset * 2));
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(container);
    const themeObserver = new MutationObserver(draw);
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-theme', 'style'],
    });
    return () => {
      observer.disconnect();
      themeObserver.disconnect();
    };
  }, [duration, effective, issueSeverities, overlaps, painted, readyIds]);

  /** The painted cue under a click, if any; element cues handle their own events. */
  const paintedHit = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('[data-timeline-segment]')) return null;
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!painted.length || bounds.width <= 0) return null;
    const time = ((event.clientX - bounds.left) / bounds.width) * duration;
    const tolerance = (PAINTED_HIT_PX / bounds.width) * duration;
    let best: { index: number; distance: number } | null = null;
    for (const index of painted) {
      const segment = effective[index];
      const distance =
        time < segment.start ? segment.start - time : time > segment.end ? time - segment.end : 0;
      if (distance <= tolerance && (!best || distance < best.distance)) best = { index, distance };
    }
    return best ? effective[best.index] : null;
  };

  useEffect(() => {
    if (focusId && segments.some((segment) => segment.id === focusId)) return;
    setFocusId(selectedId || segments[0]?.id || null);
  }, [focusId, segments, selectedId]);

  useEffect(() => {
    const canvas = onsetCanvas.current;
    const container = host.current;
    if (!canvas || !container) return;
    const draw = () => {
      const width = container.clientWidth;
      const height = container.clientHeight;
      setTimelineWidth(width);
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.min(8192, Math.max(1, Math.round(width * dpr)));
      canvas.height = Math.max(1, Math.round(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      const context = canvas.getContext('2d');
      if (!context) return;
      context.clearRect(0, 0, canvas.width, canvas.height);
      const color = getComputedStyle(canvas).color;
      if (peaks.length) {
        const middle = canvas.height / 2;
        const step = (canvas.width * (editDuration / duration)) / peaks.length;
        context.fillStyle = color;
        context.globalAlpha = 0.28;
        for (let index = 0; index < peaks.length; index += 1) {
          const amplitude = Math.min(1, Math.max(0.02, peaks[index])) * canvas.height * 0.42;
          context.fillRect(
            index * step,
            middle - amplitude,
            Math.max(1, step * 0.65),
            amplitude * 2,
          );
        }
        context.globalAlpha = 1;
      }
      context.strokeStyle = color;
      context.lineWidth = dpr;
      context.beginPath();
      for (const onset of onsets) {
        if (onset < 0 || onset > duration) continue;
        const x = Math.round((onset / duration) * canvas.width) + 0.5;
        context.moveTo(x, canvas.height * 0.62);
        context.lineTo(x, canvas.height);
      }
      context.stroke();
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(container);
    const themeObserver = new MutationObserver(draw);
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-theme', 'style'],
    });
    return () => {
      observer.disconnect();
      themeObserver.disconnect();
    };
  }, [duration, editDuration, onsets, peaks]);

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
        playhead: playback.time,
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
      moveResizeDubSegment(active.id, {
        start: current.start,
        end: current.end,
      }, active.mode);
    liveRef.current = null;
    setLive(null);
    try {
      if (event.currentTarget.hasPointerCapture(event.pointerId))
        event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* Pointer capture is absent in some embedded/test DOMs. */
    }
  };

  const selectAndFocus = (id: string) => {
    setFocusId(id);
    onSelect(id);
    requestAnimationFrame(() => segmentRefs.current.get(id)?.focus({ preventScroll: true }));
  };

  const moveFocus = (index: number, direction: -1 | 1) => {
    const next = segments[index + direction];
    if (next) selectAndFocus(next.id);
  };

  const nudge = (event: React.KeyboardEvent<HTMLDivElement>, index: number) => {
    const segment = segments[index];
    if (disabled || event.target !== event.currentTarget) return;
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      event.stopPropagation();
      const neighbor = segments[index + 1] || segments[index - 1];
      deleteDubSegment(segment.id);
      if (neighbor) selectAndFocus(neighbor.id);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      event.stopPropagation();
      setEditMode((active) => !active);
      return;
    }
    if (event.key === 'Escape' && editMode) {
      event.preventDefault();
      event.stopPropagation();
      setEditMode(false);
      return;
    }
    if (event.key.toLowerCase() === 's' && !(event.metaKey || event.ctrlKey || event.altKey)) {
      event.preventDefault();
      event.stopPropagation();
      const adjustEnd = event.shiftKey;
      const onset = nearestOnset(adjustEnd ? segment.end : segment.start, onsets);
      if (onset == null) return;
      const next = clampSegmentEdit(
        segments,
        index,
        adjustEnd ? 'end' : 'start',
        adjustEnd ? { start: segment.start, end: onset } : { start: onset, end: segment.end },
        { duration: editDuration },
      );
      moveResizeDubSegment(segment.id, next, adjustEnd ? 'end' : 'start');
      return;
    }
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    const direction = event.key === 'ArrowLeft' ? -1 : 1;
    if (!editMode) {
      moveFocus(index, direction);
      return;
    }
    const amount = (event.ctrlKey || event.metaKey ? 0.1 : 0.01) * direction;
    const mode = event.altKey ? 'move' : event.shiftKey ? 'end' : 'start';
    const next = clampSegmentEdit(
      segments,
      index,
      mode,
      mode === 'move'
        ? { start: segment.start + amount, end: segment.end + amount }
        : mode === 'end'
          ? { start: segment.start, end: segment.end + amount }
          : { start: segment.start + amount, end: segment.end },
      { duration: editDuration },
    );
    moveResizeDubSegment(segment.id, next, mode);
  };

  return (
    <section
      aria-label={t('segmentEditing.timeline')}
      className="border-b border-border/50 bg-card/30 px-4 py-1.5"
    >
      <div className="flex items-center justify-end gap-1">
        <h2 className="me-auto text-xs font-medium text-muted-foreground">
          {t('segmentEditing.timeline')}
        </h2>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t('trimmer.zoom_out')}
          disabled={zoom <= 1}
          onClick={() => setZoom((z) => Math.max(1, z / 2))}
        >
          <ZoomOutIcon />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t('trimmer.zoom_in')}
          disabled={zoom >= 16}
          onClick={() => setZoom((z) => Math.min(16, z * 2))}
        >
          <ZoomInIcon />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t('trimmer.fit_all')}
          onClick={() => setZoom(1)}
        >
          <MaximizeIcon />
        </Button>
      </div>
      <div ref={viewport} className="overflow-x-auto rounded-lg [scrollbar-width:thin]">
        <div
          ref={host}
          style={{ width: `${zoom * 100}%` }}
          role="listbox"
          aria-label={t('segmentEditing.timeline')}
          aria-orientation="horizontal"
          onClick={(event) => {
            const hit = paintedHit(event);
            if (hit) {
              selectAndFocus(hit.id);
              return;
            }
            if (!canScrub || (event.target as HTMLElement).closest('[data-timeline-segment]')) return;
            const bounds = event.currentTarget.getBoundingClientRect();
            if (bounds.width > 0)
              requestPlaybackSeek(
                playbackSource,
                ((event.clientX - bounds.left) / bounds.width) * duration,
                { track: playbackTrack, mediaSource: playbackMediaSource, deferClamping: true },
              );
          }}
          onDoubleClick={(event) => {
            const hit = paintedHit(event);
            if (hit) playCue(hit);
          }}
          className="relative h-12 touch-none overflow-hidden rounded-lg border border-border/50 bg-muted/20 [background-image:repeating-linear-gradient(90deg,transparent_0,transparent_calc(10%_-_1px),color-mix(in_oklch,var(--border),transparent_55%)_10%)] [@media(max-height:700px)]:h-9"
        >
          <canvas
            ref={onsetCanvas}
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 text-muted-foreground/45"
          />
          <canvas
            ref={segmentCanvas}
            aria-hidden="true"
            data-slot="timeline-painted-cues"
            className="pointer-events-none absolute inset-0"
          />
          <span ref={paletteRef} aria-hidden="true" hidden>
            <span data-tone="cue" className="text-primary/30" />
            <span data-tone="ready" className="text-primary/25" />
            <span data-tone="warning" className="text-warning/60" />
            <span data-tone="error" className="text-destructive/60" />
            <span data-tone="overlap" className="text-destructive/20" />
          </span>
          {playback.duration > 0 && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 z-[1] w-px bg-primary shadow-[0_0_8px_color-mix(in_oklch,var(--primary),transparent_20%)]"
              style={{
                left: `${(Math.min(playback.time, duration) / duration) * 100}%`,
              }}
            />
          )}
          {fitted.map(({ id, start, end }) => (
            <span
              key={id}
              aria-hidden="true"
              data-fitted-cue={id}
              className="pointer-events-none absolute bottom-0 z-[2] h-0.5 rounded-full bg-primary/80"
              style={{ left: `${(start / duration) * 100}%`, width: `${((end - start) / duration) * 100}%` }}
            />
          ))}
          {elementIndexes.map((index) => {
            const segment = effective[index];
            return (
            <div
              key={segment.id}
              ref={(element) => {
                if (element) segmentRefs.current.set(segment.id, element);
                else segmentRefs.current.delete(segment.id);
              }}
              role="option"
              tabIndex={focusId === segment.id || (!focusId && index === 0) ? 0 : -1}
              data-timeline-segment={segment.id}
              aria-label={`${t('clone.text_label')} ${index + 1}, ${formatTime(segment.start)} - ${formatTime(segment.end)}`}
              aria-selected={selectedId === segment.id}
              aria-posinset={index + 1}
              aria-setsize={effective.length}
              onClick={() => selectAndFocus(segment.id)}
              onDoubleClick={() => playCue(segment)}
              onKeyDown={(event) => nudge(event, index)}
              onFocus={() => setFocusId(segment.id)}
              onBlur={(event) => {
                if (!event.currentTarget.parentElement?.contains(event.relatedTarget))
                  setEditMode(false);
              }}
              onPointerDown={(event) => begin(event, index)}
              onPointerMove={move}
              onPointerUp={finish}
              onPointerCancel={(event) => finish(event, false)}
              className={cn(
                'absolute inset-y-1 flex min-w-0 cursor-grab items-center overflow-hidden rounded-sm bg-primary/30 px-0 text-[10px] font-medium text-foreground outline-none transition-[box-shadow,background-color] active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-ring [@media(max-height:700px)]:top-1',
                selectedId === segment.id && 'border-primary/70 bg-primary/35 shadow-sm',
                focusId === segment.id &&
                  editMode &&
                  'ring-2 ring-primary ring-offset-1 ring-offset-background',
                readyIds?.has(segment.id) && 'bg-primary/25',
                issueSeverities?.get(segment.id) === 'warning' && 'bg-warning/60',
                issueSeverities?.get(segment.id) === 'error' && 'bg-destructive/60',
                overlaps.has(segment.id) && 'border-destructive bg-destructive/20',
              )}
              style={{
                left: `${(segment.start / duration) * 100}%`,
                width: `${((segment.end - segment.start) / duration) * 100}%`,
              }}
            >
              {((segment.end - segment.start) / duration) * timelineWidth >= 24 && (
                <span
                  data-edge="start"
                  aria-hidden="true"
                  className="absolute inset-y-0 left-0 w-1.5 cursor-ew-resize bg-foreground/15"
                />
              )}
              {((segment.end - segment.start) / duration) * timelineWidth >= 18 && (
                <span className="pointer-events-none truncate px-1">{index + 1}</span>
              )}
              {selectedId === segment.id &&
                ((segment.end - segment.start) / duration) * timelineWidth > 60 && (
                  <span className="ml-auto flex shrink-0 gap-0.5">
                    {canPlay && cueBounds(segment) && (
                      <button
                        type="button"
                        aria-label={`${t('player.play')} ${index + 1}`}
                        title={t('player.play')}
                        className="flex size-5 items-center justify-center rounded-sm bg-background/75 text-foreground shadow-sm hover:bg-background"
                        onPointerDown={(event) => event.stopPropagation()}
                        onClick={(event) => {
                          event.stopPropagation();
                          playCue(segment);
                        }}
                      >
                        <PlayIcon className="size-3 fill-current" />
                      </button>
                    )}
                    {onPreviewSegment && segment.text.trim() &&
                      (!auditionBlocked || readyIds?.has(segment.id)) &&
                      ((segment.end - segment.start) / duration) * timelineWidth > 100 && (
                        <button
                          type="button"
                          aria-label={t('dub.live_preview')}
                          title={t('dub.live_preview')}
                          disabled={Boolean(previewingId)}
                          className="flex size-5 items-center justify-center rounded-sm bg-background/75 text-foreground shadow-sm hover:bg-background disabled:opacity-50"
                          onPointerDown={(event) => event.stopPropagation()}
                          onClick={(event) => {
                            event.stopPropagation();
                            onPreviewSegment(segment);
                          }}
                        >
                          {previewingId === segment.id ? (
                            <LoaderCircleIcon className="size-3 animate-spin" />
                          ) : (
                            <HeadphonesIcon className="size-3" />
                          )}
                        </button>
                      )}
                  </span>
                )}
              {((segment.end - segment.start) / duration) * timelineWidth >= 24 && (
                <span
                  data-edge="end"
                  aria-hidden="true"
                  className="absolute inset-y-0 right-0 w-1.5 cursor-ew-resize bg-foreground/15"
                />
              )}
            </div>
            );
          })}
        </div>
      </div>
      <div className="mt-1 flex items-center justify-between font-mono text-[10px] text-muted-foreground tabular-nums">
        <span>0:00.0</span>
        {overlaps.size > 0 && (
          <button
            type="button"
            className="flex items-center gap-1 text-destructive text-left"
            onClick={() => {
              const id = [...overlaps][0];
              setZoom(16);
              selectAndFocus(id);
              requestAnimationFrame(() =>
                segmentRefs.current.get(id)?.scrollIntoView({ block: 'nearest', inline: 'center' }),
              );
            }}
          >
            <TriangleAlertIcon className="size-3" />
            {t('segmentEditing.overlap')}
          </button>
        )}
        <span>{formatTime(duration)}</span>
      </div>
    </section>
  );
}
