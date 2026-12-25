import { formatTimestamp } from '@shared/utils/timeFormat';
import { HeadphonesIcon, LoaderCircleIcon, PlayIcon, TriangleAlertIcon, ZoomInIcon, ZoomOutIcon, MaximizeIcon } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import {
  clampSegmentEdit,
  detectOverlaps,
  nearestOnset,
  snapCandidates,
  snapTime,
} from '@shared/utils/timeline';
import { Button } from '@/components/ui/button';
import {
  requestPlaybackRange,
  requestPlaybackSeek,
  usePlaybackClock,
} from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { deleteDubSegment, moveResizeDubSegment } from './dub-session';
import { LANE_GUTTER } from './dub-lanes';
import type { CueBounds } from './dub-cue-playback';
import { DubTimelineCue } from './dub-timeline-cue';
import { cueAtPoint, usePaintedCues, useTimelineWaveform } from './timeline-paint';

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
  toolbar,
  renderLanes,
}: {
  /** Extra header control, before the zoom buttons. */
  toolbar?: ReactNode;
  /** Rows under the cue track that scroll and zoom with it (#4850). */
  renderLanes?: (view: {
    duration: number;
    width: string;
    viewport: RefObject<HTMLDivElement | null>;
  }) => ReactNode;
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
  const cueBounds = (segment: DubSegment) => (playbackBounds ? playbackBounds(segment) : segment);
  const playCue = (segment: DubSegment) => {
    if (!canPlay) return;
    const bounds = cueBounds(segment);
    if (bounds)
      requestPlaybackRange(
        playbackSource,
        bounds.start,
        bounds.end,
        playbackTrack,
        playbackMediaSource,
      );
  };
  const host = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [timelineWidth, setTimelineWidth] = useState(1000);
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
  const fitted = useMemo(() => {
    if (!canPlay || !playbackBounds) return [];
    return segments.flatMap((segment) => {
      const range = playbackBounds(segment);
      return range &&
        (Math.abs(range.start - segment.start) > 0.05 || Math.abs(range.end - segment.end) > 0.05)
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
  const editDuration =
    Number.isFinite(mediaDuration) && Number(mediaDuration) > 0 ? Number(mediaDuration) : duration;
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
  const painting = usePaintedCues({
    host,
    viewport,
    segments: effective,
    duration,
    trackWidth: timelineWidth,
    keep: [focusId ?? segments[0]?.id, selectedId, live?.id],
    overlaps,
    issues: issueSeverities,
    ready: readyIds,
  });
  const onsetCanvas = useTimelineWaveform({
    host,
    onsets,
    peaks,
    duration,
    editDuration,
    onWidth: setTimelineWidth,
  });

  /** The cue under a click on the track itself; element cues handle their own events. */
  const cueAt = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('[data-timeline-segment]')) return null;
    const bounds = event.currentTarget.getBoundingClientRect();
    const index = cueAtPoint(effective, {
      x: event.clientX - bounds.left,
      y: event.clientY - bounds.top,
      width: bounds.width,
      height: bounds.height,
      duration,
    });
    return index == null ? null : effective[index];
  };

  useEffect(() => {
    if (focusId && segments.some((segment) => segment.id === focusId)) return;
    setFocusId(selectedId || segments[0]?.id || null);
  }, [focusId, segments, selectedId]);

  useEffect(() => {
    const active = gesture.current;
    if (active && (disabled || segments[active.index]?.id !== active.id)) {
      gesture.current = null;
      liveRef.current = null;
      setLive(null);
    }
  }, [disabled, segments]);

  const begin = (event: React.PointerEvent<HTMLDivElement>, index: number) => {
    const width = host.current?.clientWidth;
    if (gesture.current || disabled || event.button !== 0 || !width) return;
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
    if (!active || active.pointerId !== event.pointerId) return;
    if (segments[active.index]?.id !== active.id) return;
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
    if (!active || active.pointerId !== event.pointerId) return;
    gesture.current = null;
    const current = liveRef.current;
    if (commit && !disabled && segments[active.index]?.id === active.id && current?.id === active.id)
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

  const selectAndFocus = (id: string) => {
    setFocusId(id);
    onSelect(id);
    requestAnimationFrame(() => {
      const cue = segmentRefs.current.get(id);
      cue?.focus({ preventScroll: true });
      cue?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    });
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

  const selectedIndex = segments.findIndex((segment) => segment.id === selectedId);
  const selected = segments[selectedIndex];
  return (
    <section
      aria-label={t('stories.timeline')}
      className="border-b border-border/50 bg-card/30 px-4 py-1.5"
    >
      <div className="flex items-center justify-end gap-1">
        <h2 className="me-auto text-xs font-medium text-muted-foreground">
          {t('stories.timeline')}
        </h2>
        {selected && canPlay && cueBounds(selected) && (
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={`${t('player.play')} ${selectedIndex + 1}`}
            title={t('player.play')}
            onClick={() => playCue(selected)}
          >
            <PlayIcon />
          </Button>
        )}
        {selected && onPreviewSegment && selected.text.trim() &&
          (!auditionBlocked || readyIds?.has(selected.id)) && (
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={t('dub.live_preview')}
              title={t('dub.live_preview')}
              disabled={Boolean(previewingId)}
              onClick={() => onPreviewSegment(selected)}
            >
              {previewingId === selected.id ? <LoaderCircleIcon className="animate-spin" /> : <HeadphonesIcon />}
            </Button>
          )}
        {toolbar}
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
          style={
            renderLanes
              ? { width: `calc(${zoom * 100}% - ${LANE_GUTTER})`, marginLeft: LANE_GUTTER }
              : { width: `${zoom * 100}%` }
          }
          role="listbox"
          aria-label={t('stories.timeline')}
          aria-orientation="horizontal"
          onClick={(event) => {
            const hit = cueAt(event);
            if (hit) {
              selectAndFocus(hit.id);
              return;
            }
            if (!canScrub || (event.target as HTMLElement).closest('[data-timeline-segment]'))
              return;
            const bounds = event.currentTarget.getBoundingClientRect();
            if (bounds.width > 0)
              requestPlaybackSeek(
                playbackSource,
                ((event.clientX - bounds.left) / bounds.width) * duration,
                { track: playbackTrack, mediaSource: playbackMediaSource, deferClamping: true },
              );
          }}
          onDoubleClick={(event) => {
            const hit = cueAt(event);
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
            ref={painting.canvas}
            aria-hidden="true"
            data-slot="timeline-painted-cues"
            className="pointer-events-none absolute inset-0"
          />
          <span ref={painting.palette} aria-hidden="true" hidden>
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
              style={{
                left: `${(start / duration) * 100}%`,
                width: `${((end - start) / duration) * 100}%`,
              }}
            />
          ))}
          {painting.elementIndexes.map((index) => {
            const segment = effective[index];
            return (
              <DubTimelineCue
                key={segment.id}
                segment={segment}
                index={index}
                total={effective.length}
                duration={duration}
                trackWidth={timelineWidth}
                cueRef={(element) => {
                  if (element) segmentRefs.current.set(segment.id, element);
                  else segmentRefs.current.delete(segment.id);
                }}
                tabbable={focusId === segment.id || (!focusId && index === 0)}
                selected={selectedId === segment.id}
                editing={focusId === segment.id && editMode}
                ready={Boolean(readyIds?.has(segment.id))}
                issue={issueSeverities?.get(segment.id)}
                overlap={overlaps.has(segment.id)}
                onSelect={() => selectAndFocus(segment.id)}
                onPlay={() => playCue(segment)}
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
              />
            );
          })}
        </div>
        {renderLanes?.({ duration, width: `${zoom * 100}%`, viewport })}
      </div>
      <div
        // With lanes the start time sits under the time axis, which runs left to right.
        dir={renderLanes ? 'ltr' : undefined}
        className="mt-1 flex items-center justify-between font-mono text-[10px] text-muted-foreground tabular-nums"
      >
        <span style={renderLanes ? { marginLeft: LANE_GUTTER } : undefined}>0:00.0</span>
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
