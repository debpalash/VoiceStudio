import { TriangleAlertIcon, ZoomInIcon, ZoomOutIcon, MaximizeIcon } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  clampSegmentEdit,
  detectOverlaps,
  nearestOnset,
} from '@shared/utils/timeline';
import { Button } from '@/components/ui/button';
import {
  requestPlaybackRange,
  requestPlaybackSeek,
  usePlaybackClock,
} from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { deleteDubSegment, moveResizeDubSegment } from './dub-session';
import type { CueBounds } from './dub-cue-playback';
import { DubTimelineCue } from './dub-timeline-cue';
import { useTimelineDrag } from './use-timeline-drag';
import { cueAtPoint, usePaintedCues, useTimelineWaveform } from './timeline-paint';
import { cueFit, LANE_PX, laneTop, speakerLanes, trackHeight, WAVE_PX, type CueFit } from './timeline-lanes';
import {
  DragReadout,
  FitSummary,
  LaneLabels,
  OverflowMarkers,
  TimelineRuler,
} from './dub-timeline-overlays';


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
  onFixCue,
}: {
  /** Opens a line's fixes from its overflow marker. */
  onFixCue?: (id: string) => void;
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
  const segmentRefs = useRef(new Map<string, HTMLDivElement>());
  const [focusId, setFocusId] = useState<string | null>(selectedId || segments[0]?.id || null);
  const [editMode, setEditMode] = useState(false);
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
  const { live, effective, begin, move, finish } = useTimelineDrag({
    segments,
    disabled,
    duration,
    editDuration,
    timelineWidth,
    host,
    onsets,
    playhead: playback.time,
    onSelect,
  });
  const overlaps = useMemo(() => detectOverlaps(effective), [effective]);
  const speakers = useMemo(() => speakerLanes(segments), [segments]);
  const lanes = useMemo(
    () => ({
      count: speakers.names.length,
      laneOf: speakers.laneOf,
      top: WAVE_PX,
      laneHeight: LANE_PX,
    }),
    [speakers],
  );
  const fits = useMemo(() => {
    const map = new Map<string, CueFit>();
    for (const segment of segments) {
      const fit = cueFit(segment);
      if (fit) map.set(segment.id, fit);
    }
    return map;
  }, [segments]);
  const fitCounts = { fits: 0, tight: 0, over: 0 };
  for (const fit of fits.values()) fitCounts[fit.tone] += 1;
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
    lanes,
  });
  const onsetCanvas = useTimelineWaveform({
    host,
    onsets,
    peaks,
    duration,
    editDuration,
    onWidth: setTimelineWidth,
    band: WAVE_PX,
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
      lanes,
    });
    return index == null ? null : effective[index];
  };

  useEffect(() => {
    if (focusId && segments.some((segment) => segment.id === focusId)) return;
    setFocusId(selectedId || segments[0]?.id || null);
  }, [focusId, segments, selectedId]);

  // While playing zoomed in, the view follows the playhead off either side.
  useEffect(() => {
    const element = viewport.current;
    if (!element || zoom <= 1 || !(duration > 0)) return;
    const x = (Math.min(playback.time, duration) / duration) * element.scrollWidth;
    if (x < element.scrollLeft || x > element.scrollLeft + element.clientWidth)
      element.scrollLeft = Math.max(0, x - element.clientWidth * 0.25);
  }, [duration, playback.time, zoom]);

  /** Zooms in on a cue, selects it and scrolls it to the middle of the view. */
  const reveal = (id: string, level: number) => {
    setZoom((current) => Math.max(current, level));
    selectAndFocus(id);
    requestAnimationFrame(() =>
      segmentRefs.current.get(id)?.scrollIntoView({ block: 'nearest', inline: 'center' }),
    );
  };

  const nextOverflow = () => {
    const over = segments.filter((segment) => fits.get(segment.id)?.tone === 'over');
    const after = segments.findIndex((segment) => segment.id === selectedId);
    const next = over.find((segment) => segments.indexOf(segment) > after) ?? over[0];
    if (next) reveal(next.id, 4);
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
      data-slot="dub-timeline"
      className="border-b border-border/50 bg-card/30 px-4 py-1.5"
    >
      <div data-dock-handle="" className="flex items-center justify-end gap-1">
        <h2 className="me-auto text-xs font-medium text-muted-foreground">
          {t('segmentEditing.timeline')}
        </h2>
        {overlaps.size > 0 && (
          <button
            type="button"
            className="me-2 flex items-center gap-1 text-[11px] text-destructive"
            onClick={() => reveal([...overlaps][0], 16)}
          >
            <TriangleAlertIcon className="size-3" />
            {t('segmentEditing.overlap')}
          </button>
        )}
        <FitSummary counts={fitCounts} onNextOverflow={nextOverflow} />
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
      <div data-slot="timeline-frame" className="relative flex">
      <LaneLabels names={speakers.names} />
      <div
        ref={viewport}
        data-slot="timeline-viewport"
        className="min-w-0 flex-1 overflow-x-auto rounded-lg [scrollbar-width:thin]"
      >
        <div style={{ width: `${zoom * 100}%` }}>
          <TimelineRuler duration={duration} width={timelineWidth} />
        </div>
        <div
          ref={host}
          style={{
            width: `${zoom * 100}%`,
            height: trackHeight(lanes.count),
          }}
          data-lanes={lanes.count}
          role="listbox"
          aria-label={t('segmentEditing.timeline')}
          aria-orientation="horizontal"
          onClick={(event) => {
            const hit = cueAt(event);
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
            const hit = cueAt(event);
            if (hit) playCue(hit);
          }}
          className="relative touch-none overflow-hidden rounded-lg border border-border/50 bg-muted/10"
        >
          {/* The waveform strip, then a band per speaker lane. */}
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 border-b border-border/50 bg-muted/25"
            style={{ height: WAVE_PX }}
          />
          {speakers.names.map((name, lane) =>
            lane % 2 ? (
              <span
                key={`${lane}-${name}`}
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-0 bg-muted/15"
                style={{ top: laneTop(lane), height: LANE_PX }}
              />
            ) : null,
          )}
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
              style={{ left: `${(start / duration) * 100}%`, width: `${((end - start) / duration) * 100}%` }}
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
                canPlay={Boolean(canPlay && cueBounds(segment))}
                canPreview={Boolean(
                  onPreviewSegment &&
                    segment.text.trim() &&
                    (!auditionBlocked || readyIds?.has(segment.id)),
                )}
                previewing={previewingId === segment.id}
                previewBusy={Boolean(previewingId)}
                onSelect={() => selectAndFocus(segment.id)}
                onPlay={() => playCue(segment)}
                onPreview={() => onPreviewSegment?.(segment)}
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
                top={laneTop(lanes.laneOf.get(segment.id) ?? 0) + 3}
                height={LANE_PX - 6}
                fit={fits.get(segment.id)}
              />
            );
          })}
          <OverflowMarkers
            segments={effective}
            fits={fits}
            duration={duration}
            laneOf={lanes.laneOf}
            onFix={(segment) => {
              selectAndFocus(segment.id);
              onFixCue?.(segment.id);
            }}
          />
          <DragReadout live={live} duration={duration} />
        </div>
      </div>
      </div>
    </section>
  );
}
