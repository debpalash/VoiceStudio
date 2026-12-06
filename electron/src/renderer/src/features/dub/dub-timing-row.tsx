import { useState, type PointerEvent } from 'react';
import { GripVerticalIcon, TriangleAlertIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { clampSegmentEdit } from '@shared/utils/timeline';
import { usePlaybackValue } from '@/lib/audio/playback-clock';
import { cn } from '@/lib/utils';
import type { DubSegment } from './dub-session';
import { moveResizeDubSegment } from './dub-session';
import { DubSpeechReady } from './dub-speech-ready';
import type { DubTranscriptProps } from './dub-transcript-props';
import { HighlightedText } from './segment-highlight';
import { segmentTimeLabel } from './segment-time-label';
import { DubReviewMark } from './dub-review-controls';
import { reviewScope } from './dub-review';
import { useSpeakerLabel } from './dub-speaker-names';
import { TimingWave } from './timing-wave';
import { cueFit, FIT_TONE } from './cue-fit';

/** Timeline view geometry: time runs down the transcript at this scale. */
export const TIMING_PX_PER_SECOND = 14;
const MIN_BLOCK_PX = 30;
const MAX_BLOCK_PX = 240;
const MAX_GAP_PX = 56;
/** Silences shorter than this are not worth a row of their own. */
const MIN_GAP_S = 0.3;
const LINE_PX = 20;

export const timingBlockHeight = (start: number, end: number) =>
  Math.round(Math.min(MAX_BLOCK_PX, Math.max(MIN_BLOCK_PX, (end - start) * TIMING_PX_PER_SECOND)));

/** The silence (positive) or overlap (negative) between a line and the one before it. */
export const timingGap = (segment: DubSegment, previous: DubSegment | undefined) =>
  previous ? segment.start - previous.end : segment.start;

type Edge = 'start' | 'end' | 'move';

/** The playhead inside the line it is passing through; nothing renders elsewhere. */
function TimingPlayhead({ source, start, end }: { source: string; start: number; end: number }) {
  const at = usePlaybackValue(source, (clock) =>
    clock.duration > 0 && clock.time >= start && clock.time < end
      ? Math.round(((clock.time - start) / (end - start)) * 200) / 2
      : -1,
  );
  if (at < 0) return null;
  return (
    <span
      aria-hidden="true"
      data-slot="timing-playhead"
      className="pointer-events-none absolute inset-x-0 z-[1] h-px bg-primary shadow-[0_0_6px_var(--primary)]"
      style={{ top: `${at}%` }}
    />
  );
}

/**
 * One transcript line drawn as a timeline block: as tall as it is long, with
 * the silence before it shown to scale, and edges that drag to retime it.
 */
export function DubTimingRow({
  busy,
  code,
  peaks,
  mediaDuration,
  playbackRange,
  find,
  index,
  issueSeverities,
  onEdit,
  playbackSource,
  previewDubSegment,
  previewingSegmentId,
  readySpeechIds,
  seekToSegment,
  segment,
  selectedSegmentId,
  session,
  setSelectedSegmentId,
}: Pick<
  DubTranscriptProps,
  | 'busy'
  | 'code'
  | 'find'
  | 'issueSeverities'
  | 'playbackSource'
  | 'previewDubSegment'
  | 'previewingSegmentId'
  | 'readySpeechIds'
  | 'seekToSegment'
  | 'selectedSegmentId'
  | 'session'
  | 'setSelectedSegmentId'
> & {
  index: number;
  /** The source audio's loudness over `mediaDuration`, when it is known. */
  peaks?: readonly number[];
  mediaDuration?: number;
  /** Where the previewed track plays this line, if it does. */
  playbackRange?: { start: number; end: number };
  segment: DubSegment;
  /** Opens this line's text for editing in the list view. */
  onEdit: (id: string) => void;
}) {
  const { t } = useTranslation();
  const locked = busy || Boolean(session.recovery);
  // An edge being dragged previews here and is committed once, on release.
  const [drag, setDrag] = useState<{
    edge: Edge;
    pointerY: number;
    start: number;
    end: number;
  } | null>(null);
  const start = drag?.start ?? segment.start;
  const end = drag?.end ?? segment.end;
  const previous = session.segments[index - 1];
  const gap = timingGap({ ...segment, start }, previous);
  const height = timingBlockHeight(start, end);
  const lines = Math.max(1, Math.floor((height - 10) / LINE_PX));
  const fit = cueFit(segment);
  const issue = issueSeverities.get(segment.id);
  const selected = selectedSegmentId === segment.id;
  const speaker = segment.speaker_id || '';
  const showSpeaker = Boolean(speaker) && speaker !== (previous?.speaker_id || '');
  const seconds = (value: number) => t('segmentEditing.span', { seconds: value.toFixed(1) });

  const speakerName = useSpeakerLabel(session.jobId, speaker);
  const select = () => {
    setSelectedSegmentId(segment.id);
    seekToSegment(segment);
  };

  const beginDrag = (event: PointerEvent<HTMLSpanElement>, edge: Edge) => {
    if (locked || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setSelectedSegmentId(segment.id);
    setDrag({ edge, pointerY: event.clientY, start: segment.start, end: segment.end });
  };
  const moveDrag = (event: PointerEvent<HTMLSpanElement>) => {
    if (!drag) return;
    const delta = (event.clientY - drag.pointerY) / TIMING_PX_PER_SECOND;
    const next = clampSegmentEdit(
      session.segments,
      index,
      drag.edge,
      {
        start: segment.start + (drag.edge === 'end' ? 0 : delta),
        end: segment.end + (drag.edge === 'start' ? 0 : delta),
      },
      { duration: mediaDuration || undefined },
    );
    setDrag({ ...drag, start: next.start, end: next.end });
  };
  const endDrag = (commit: boolean) => {
    if (!drag) return;
    if (commit) moveResizeDubSegment(segment.id, { start: drag.start, end: drag.end }, drag.edge);
    setDrag(null);
  };
  const handle = (edge: Edge) =>
    !locked && (
      <span
        role="separator"
        aria-orientation="horizontal"
        aria-label={t(edge === 'start' ? 'segmentEditing.drag_start' : 'segmentEditing.drag_end')}
        title={t(edge === 'start' ? 'segmentEditing.drag_start' : 'segmentEditing.drag_end')}
        data-timing-edge={edge}
        onPointerDown={(event) => beginDrag(event, edge)}
        onPointerMove={moveDrag}
        onPointerUp={() => endDrag(true)}
        onPointerCancel={() => endDrag(false)}
        className={cn(
          'absolute inset-x-0 z-[2] h-1.5 cursor-ns-resize touch-none opacity-0 transition-opacity group-hover/timing:opacity-100',
          'after:absolute after:inset-x-1/3 after:top-1/2 after:h-0.5 after:-translate-y-1/2 after:rounded-full after:bg-foreground/45',
          edge === 'start' ? 'top-0' : 'bottom-0',
          (selected || drag?.edge === edge) && 'opacity-100',
        )}
      />
    );

  return (
    <article
      data-dub-row-id={segment.id}
      data-slot="dub-timing-row"
      aria-current={selected ? 'true' : undefined}
      className="grid grid-cols-[3.75rem_minmax(0,1fr)] gap-x-2 px-2"
    >
      {gap >= MIN_GAP_S && (
        <div
          data-slot="timing-gap"
          className="col-span-2 grid grid-cols-subgrid items-center text-[10px] text-muted-foreground/70"
          style={{
            height: Math.round(Math.min(MAX_GAP_PX, Math.max(16, gap * TIMING_PX_PER_SECOND))),
          }}
        >
          <span />
          <span className="flex h-full items-center gap-2 border-s border-dashed border-border ps-2">
            {t('segmentEditing.pause', { seconds: gap.toFixed(1) })}
          </span>
        </div>
      )}
      {gap < -0.02 && (
        <div
          data-slot="timing-overlap"
          className="col-span-2 grid grid-cols-subgrid py-0.5 text-[10px] font-medium text-destructive"
        >
          <span />
          <span className="flex items-center gap-1">
            <TriangleAlertIcon className="size-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{t('segmentEditing.overlap')}</span>
          </span>
        </div>
      )}
      <div
        className={cn(
          'flex flex-col justify-between py-1 text-end font-mono text-[11px] tabular-nums text-muted-foreground/60',
          selected && 'text-muted-foreground',
        )}
      >
        <span>{segmentTimeLabel(start)}</span>
        {(height >= 48 || drag) && <span>{segmentTimeLabel(end)}</span>}
      </div>
      <div
        data-slot="timing-block"
        data-fit={fit?.tone}
        className={cn(
          'group/timing relative mb-px flex min-w-0 overflow-hidden rounded-md border border-primary/15 bg-primary/[0.07] transition-[background-color,border-color] hover:bg-primary/[0.12]',
          issue === 'warning' && 'border-warning/40 bg-warning/10 hover:bg-warning/15',
          issue === 'error' && 'border-destructive/40 bg-destructive/10 hover:bg-destructive/15',
          selected && 'border-primary/60 bg-primary/[0.16] hover:bg-primary/[0.16]',
        )}
        style={{ height }}
      >
        <span
          aria-hidden="true"
          className={cn('w-1 shrink-0', fit ? FIT_TONE[fit.tone] : 'bg-primary/35')}
        />
        {peaks && mediaDuration ? (
          <TimingWave peaks={peaks} start={start} end={end} duration={mediaDuration} />
        ) : null}
        {/* The playhead follows the line where the previewed track plays it (a
            fitted dub moves lines); a line that track lacks shows none. */}
        {playbackRange && (
          <TimingPlayhead
            source={playbackSource}
            start={playbackRange.start}
            end={playbackRange.end}
          />
        )}
        <button
          type="button"
          data-segment-id={segment.id}
          aria-label={`${t('clone.text_label')} ${index + 1}, ${segmentTimeLabel(start)} - ${segmentTimeLabel(end)}${fit ? `, ${t(`segmentEditing.fit_${fit.tone}_cue`)}` : ''}`}
          title={t('clone.edit')}
          className="min-w-0 flex-1 self-stretch px-2 py-1 text-start text-sm leading-5 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          onClick={select}
          onDoubleClick={() => onEdit(segment.id)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return;
            event.preventDefault();
            onEdit(segment.id);
          }}
        >
          <span
            className="overflow-hidden"
            style={{ display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: lines }}
          >
            {segment.text.trim() ? (
              <HighlightedText
                dir="auto"
                text={segment.text}
                query={find.query}
                {...find.activeRange(segment.id, 'text')}
              />
            ) : (
              <span dir="auto" className="text-muted-foreground">
                {segment.text_original || '—'}
              </span>
            )}
          </span>
        </button>
        <div className="flex shrink-0 items-start gap-2 px-2 py-1 text-[10px] leading-5 text-muted-foreground tabular-nums">
          {showSpeaker && <span className="max-w-28 truncate font-medium">{speakerName}</span>}
          {readySpeechIds.has(segment.id) && height >= 44 && (
            <DubSpeechReady
              loading={Boolean(previewingSegmentId)}
              onPlay={() => void previewDubSegment(segment)}
            />
          )}
          {fit?.tone === 'over' && (
            <span className="font-medium text-destructive">+{seconds(fit.overrun)}</span>
          )}
          <span>{seconds(end - start)}</span>
          <DubReviewMark
            segment={segment}
            scope={reviewScope(session.jobId, code)}
            line={index + 1}
          />
        </div>
        {handle('start')}
        {handle('end')}
        {!locked && (
          <span
            role="separator"
            aria-orientation="horizontal"
            aria-label={t('segmentEditing.drag_move')}
            title={t('segmentEditing.drag_move')}
            data-timing-edge="move"
            onPointerDown={(event) => beginDrag(event, 'move')}
            onPointerMove={moveDrag}
            onPointerUp={() => endDrag(true)}
            onPointerCancel={() => endDrag(false)}
            className={cn(
              'absolute inset-y-1.5 start-1 z-[2] flex w-4 cursor-grab touch-none items-center justify-center rounded-sm bg-background/80 text-muted-foreground opacity-0 shadow-sm transition-opacity group-hover/timing:opacity-100 active:cursor-grabbing',
              drag?.edge === 'move' && 'opacity-100',
            )}
          >
            <GripVerticalIcon className="size-3" aria-hidden="true" />
          </span>
        )}
      </div>
    </article>
  );
}
