import { useMemo } from 'react';
import { PencilIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { usePlaybackClock } from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import type { CueBounds } from './dub-cue-playback';
import { segmentTimeLabel } from './segment-time-label';

// Subscribe here so advancing the playhead doesn't rerender the virtual transcript.
export function DubMonitorCue({
  segments,
  playbackSource,
  playbackBounds,
  publishedCues,
  disabled,
  onEdit,
}: {
  segments: DubSegment[];
  playbackSource: string;
  playbackBounds: (cue: DubSegment) => CueBounds;
  publishedCues?: Record<string, CueBounds>;
  disabled: boolean;
  onEdit: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { time } = usePlaybackClock(playbackSource);
  const deleted = useMemo(() => {
    const currentIds = new Set(segments.map((segment) => segment.id));
    return Object.entries(publishedCues ?? {})
      .filter(([id]) => !currentIds.has(id))
      .map(([, bounds]) => bounds);
  }, [segments, publishedCues]);
  const rows = useMemo(
    () =>
      segments
        .flatMap((segment, index) => {
          if (publishedCues && !Object.hasOwn(publishedCues, segment.id)) return [];
          const bounds = publishedCues ? publishedCues[segment.id] : playbackBounds(segment);
          return [{ id: segment.id, index, start: bounds.start, end: bounds.end }];
        })
        .sort((a, b) => a.start - b.start),
    [segments, playbackBounds, publishedCues],
  );
  // In a gap, cue the next line. After the credits keep the final line available.
  const cue =
    rows.find(({ start, end }) => start <= time && time < end) ??
    rows.find(({ start }) => start > time) ??
    rows.at(-1);
  if (!cue) return null;
  // Keep the (disabled) Edit button mounted while a deleted cue plays so
  // keyboard focus isn't dropped, but don't announce a cue that isn't heard.
  const playingDeleted = deleted.some(({ start, end }) => start <= time && time < end);
  return (
    <section data-slot="dub-monitor-cue" className="flex flex-1 items-center gap-3">
      <div role="status" aria-atomic="true" className="flex items-center gap-3">
        {playingDeleted ? null : (
          // Keyed by line, so each new line slides in as the picture reaches it.
          <div
            key={cue.id}
            className="flex animate-in items-center gap-3 duration-200 fade-in slide-in-from-bottom-1"
          >
            <h3 className="text-xs font-medium">
              {t('dub.issue_segment', { number: cue.index + 1 })}
            </h3>
            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
              {segmentTimeLabel(cue.start)} – {segmentTimeLabel(cue.end)}
            </span>
          </div>
        )}
      </div>
      <Button
        size="xs"
        variant="ghost"
        className="ms-auto"
        disabled={disabled || playingDeleted}
        onClick={() => onEdit(cue.id)}
      >
        <PencilIcon />
        {t('clone.edit')}
      </Button>
    </section>
  );
}
