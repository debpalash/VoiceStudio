import { formatTimestamp } from '@shared/utils/timeFormat';
import type { FocusEvent, KeyboardEvent, PointerEvent, Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import type { DubSegment } from './dub-session';

const formatTime = (seconds: number) => formatTimestamp(seconds, { decimals: 1 });

/** One cue on the segment timeline that renders as an element (see usePaintedCues). */
export function DubTimelineCue({
  segment,
  index,
  total,
  duration,
  trackWidth,
  cueRef,
  tabbable,
  selected,
  editing,
  ready,
  issue,
  overlap,
  onSelect,
  onPlay,
  onKeyDown,
  onFocus,
  onBlur,
  onPointerDown,
  onPointerMove,
  onPointerUp,
  onPointerCancel,
}: {
  segment: DubSegment;
  index: number;
  total: number;
  duration: number;
  trackWidth: number;
  cueRef: Ref<HTMLDivElement>;
  tabbable: boolean;
  selected: boolean;
  editing: boolean;
  ready: boolean;
  issue?: 'error' | 'warning';
  overlap: boolean;
  onSelect: () => void;
  onPlay: () => void;
  onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
  onFocus: () => void;
  onBlur: (event: FocusEvent<HTMLDivElement>) => void;
  onPointerDown: (event: PointerEvent<HTMLDivElement>) => void;
  onPointerMove: (event: PointerEvent<HTMLDivElement>) => void;
  onPointerUp: (event: PointerEvent<HTMLDivElement>) => void;
  onPointerCancel: (event: PointerEvent<HTMLDivElement>) => void;
}) {
  const { t } = useTranslation();
  const pixels = ((segment.end - segment.start) / duration) * trackWidth;
  const edge = (side: 'start' | 'end') =>
    pixels >= 24 && (
      <span
        data-edge={side}
        aria-hidden="true"
        className={cn(
          'absolute inset-y-0 w-1.5 cursor-ew-resize bg-foreground/15',
          side === 'start' ? 'left-0' : 'right-0',
        )}
      />
    );
  return (
    <div
      ref={cueRef}
      role="option"
      tabIndex={tabbable ? 0 : -1}
      data-timeline-segment={segment.id}
      aria-label={`${t('clone.text_label')} ${index + 1}, ${formatTime(segment.start)} - ${formatTime(segment.end)}`}
      aria-selected={selected}
      aria-posinset={index + 1}
      aria-setsize={total}
      onClick={onSelect}
      onDoubleClick={onPlay}
      onKeyDown={onKeyDown}
      onFocus={onFocus}
      onBlur={onBlur}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      className={cn(
        'absolute inset-y-1 flex min-w-0 cursor-grab items-center overflow-hidden rounded-sm bg-primary/30 px-0 text-[10px] font-medium text-foreground outline-none transition-[box-shadow,background-color] active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-ring [@media(max-height:700px)]:top-1',
        selected && 'border-primary/70 bg-primary/35 shadow-sm',
        editing && 'ring-2 ring-primary ring-offset-1 ring-offset-background',
        ready && 'bg-primary/25',
        issue === 'warning' && 'bg-warning/60',
        issue === 'error' && 'bg-destructive/60',
        overlap && 'border-destructive bg-destructive/20',
      )}
      style={{
        left: `${(segment.start / duration) * 100}%`,
        width: `${((segment.end - segment.start) / duration) * 100}%`,
      }}
    >
      {edge('start')}
      {pixels >= 18 && <span className="pointer-events-none truncate px-1">{index + 1}</span>}
      {edge('end')}
    </div>
  );
}
