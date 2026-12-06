import { formatTimestamp } from '@shared/utils/timeFormat';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import type { DubSegment } from './dub-session';
import { rulerTicks, type CueFit } from './timeline-lanes';

const formatTime = (seconds: number) => formatTimestamp(seconds, { decimals: 1 });
const percent = (value: number, duration: number) => `${(value / duration) * 100}%`;

/** The fit stripe's colour on a cue, and the dot beside each count. */
export const FIT_TONE: Record<CueFit['tone'], string> = {
  fits: 'bg-success',
  tight: 'bg-warning',
  over: 'bg-destructive',
};

/** Time marks along the track at a round step for the zoomed width. */
export function TimelineRuler({ duration, width }: { duration: number; width: number }) {
  const ticks = rulerTicks(duration, width);
  return (
    <div
      aria-hidden="true"
      data-slot="timeline-ruler"
      className="pointer-events-none relative h-4 font-mono text-[10px] text-muted-foreground tabular-nums"
    >
      {ticks.map((time, index) => (
        <span
          key={time}
          className={cn(
            'absolute top-0 border-l border-border/70 ps-1 leading-4',
            index === ticks.length - 1 && index > 0 && '-translate-x-full border-l-0 border-r pe-1',
          )}
          style={{ left: percent(time, duration) }}
        >
          {formatTimestamp(time, { decimals: time % 1 ? 1 : 0 })}
        </span>
      ))}
    </div>
  );
}

/** Speaker names pinned to the left of each lane while the track scrolls under them. */
export function LaneLabels({ names, scrollLeft }: { names: string[]; scrollLeft: number }) {
  const { t } = useTranslation();
  if (names.length < 2) return null;
  return names.map((name, lane) => (
    <span
      key={`${lane}-${name}`}
      aria-hidden="true"
      data-slot="timeline-lane-label"
      className="pointer-events-none absolute z-[3] max-w-28 truncate rounded-sm bg-background/80 px-1 text-[9px] font-medium leading-3.5 text-muted-foreground"
      style={{ left: scrollLeft + 2, top: `calc(${(lane / names.length) * 100}% + 2px)` }}
    >
      {name || t('clone.voice_source')}
    </span>
  ));
}

/**
 * Where a line's speech runs past its cue: a hatched tail as long as the
 * overrun. Clicking it opens that line's fixes.
 */
export function OverflowMarkers({
  segments,
  fits,
  duration,
  laneOf,
  lanes,
  onFix,
}: {
  segments: readonly DubSegment[];
  fits: ReadonlyMap<string, CueFit>;
  duration: number;
  laneOf: ReadonlyMap<string, number>;
  lanes: number;
  onFix: (segment: DubSegment, index: number) => void;
}) {
  const { t } = useTranslation();
  return segments.map((segment, index) => {
    const fit = fits.get(segment.id);
    if (fit?.tone !== 'over') return null;
    const lane = laneOf.get(segment.id) ?? 0;
    const overrun = Math.max(fit.overrun, duration / 400);
    return (
      <button
        key={segment.id}
        type="button"
        data-overflow-cue={segment.id}
        aria-label={t('segmentEditing.fix_overflow', {
          line: index + 1,
          seconds: fit.overrun.toFixed(1),
        })}
        title={t('segmentEditing.fix_overflow', {
          line: index + 1,
          seconds: fit.overrun.toFixed(1),
        })}
        className="absolute z-[2] min-w-1.5 rounded-e-sm border border-s-0 border-destructive/70 bg-[repeating-linear-gradient(135deg,color-mix(in_oklch,var(--destructive),transparent_45%)_0_3px,transparent_3px_6px)] hover:bg-destructive/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        style={{
          left: percent(segment.end, duration),
          width: percent(overrun, duration),
          top: `calc(${(lane / lanes) * 100}% + 4px)`,
          height: `calc(${100 / lanes}% - 8px)`,
        }}
        onPointerDown={(event) => event.stopPropagation()}
        onClick={(event) => {
          event.stopPropagation();
          onFix(segment, index);
        }}
      />
    );
  });
}

/** Counts of lines that fit, run tight and overflow; the overflow count jumps to the next one. */
export function FitSummary({
  counts,
  onNextOverflow,
}: {
  counts: Record<CueFit['tone'], number>;
  onNextOverflow: () => void;
}) {
  const { t } = useTranslation();
  if (!counts.fits && !counts.tight && !counts.over) return null;
  const chip = (tone: CueFit['tone'], label: string) => (
    <>
      <span aria-hidden="true" className={cn('size-1.5 rounded-full', FIT_TONE[tone])} />
      {label}
    </>
  );
  return (
    <div
      data-slot="timeline-fit-summary"
      className="me-2 flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums"
    >
      <span className="flex items-center gap-1">
        {chip('fits', t('segmentEditing.fit_fits', { count: counts.fits }))}
      </span>
      {counts.tight > 0 && (
        <span className="flex items-center gap-1">
          {chip('tight', t('segmentEditing.fit_tight', { count: counts.tight }))}
        </span>
      )}
      {counts.over > 0 && (
        <button
          type="button"
          data-slot="timeline-next-overflow"
          className="flex items-center gap-1 rounded-sm px-1 font-medium text-destructive hover:bg-destructive/10 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          onClick={onNextOverflow}
        >
          {chip('over', t('segmentEditing.fit_over', { count: counts.over }))}
        </button>
      )}
    </div>
  );
}

/** The start, end and length of a cue while it is dragged. */
export function DragReadout({
  live,
  duration,
}: {
  live: { start: number; end: number } | null;
  duration: number;
}) {
  const { t } = useTranslation();
  if (!live) return null;
  return (
    <span
      role="status"
      data-slot="timeline-drag-readout"
      className="pointer-events-none absolute top-0.5 z-[4] -translate-x-1/2 rounded-sm bg-popover px-1.5 py-0.5 font-mono text-[10px] whitespace-nowrap text-popover-foreground shadow-md ring-1 ring-border tabular-nums"
      style={{ left: percent((live.start + live.end) / 2, duration) }}
    >
      {formatTime(live.start)} – {formatTime(live.end)} ·{' '}
      {t('segmentEditing.span', { seconds: (live.end - live.start).toFixed(1) })}
    </span>
  );
}
