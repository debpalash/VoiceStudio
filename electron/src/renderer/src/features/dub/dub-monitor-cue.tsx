import { PencilIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { usePlaybackClock } from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { segmentTimeLabel } from './segment-time-label';

// Subscribe here so advancing the playhead doesn't rerender the virtual transcript.
export function DubMonitorCue({
  segments,
  dubbed,
  disabled,
  onEdit,
}: {
  segments: DubSegment[];
  dubbed: boolean;
  disabled: boolean;
  onEdit: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { time } = usePlaybackClock('dub-preview');
  const start = (s: DubSegment) => (dubbed ? s.fit_status?.placed_start : undefined) ?? s.start;
  const end = (s: DubSegment) => (dubbed ? s.fit_status?.placed_end : undefined) ?? s.end;
  // In a gap, cue the next line. After the credits keep the final line available.
  let index = segments.findIndex((s) => start(s) <= time && time < end(s));
  if (index < 0) index = segments.findIndex((s) => start(s) > time);
  if (index < 0) index = segments.length - 1;
  const cue = segments[index];
  if (!cue) return null;
  return (
    <section data-slot="dub-monitor-cue" className="flex flex-1 items-center gap-3">
      <h3 className="text-xs font-medium">{t('dub.issue_segment', { number: index + 1 })}</h3>
      <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
        {segmentTimeLabel(start(cue))} – {segmentTimeLabel(end(cue))}
      </span>
      <Button
        size="xs"
        variant="ghost"
        className="ms-auto"
        disabled={disabled}
        onClick={() => onEdit(cue.id)}
      >
        <PencilIcon />
        {t('clone.edit')}
      </Button>
    </section>
  );
}
