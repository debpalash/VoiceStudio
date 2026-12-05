import { formatTimestamp } from '@shared/utils/timeFormat';
import { HeadphonesIcon, LoaderCircleIcon, PlayIcon } from 'lucide-react';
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
  canPlay,
  canPreview,
  previewing,
  previewBusy,
  onSelect,
  onPlay,
  onPreview,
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
  canPlay: boolean;
  canPreview: boolean;
  previewing: boolean;
  previewBusy: boolean;
  onSelect: () => void;
  onPlay: () => void;
  onPreview: () => void;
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
      {selected && pixels > 60 && (
        <span className="ml-auto flex shrink-0 gap-0.5">
          {canPlay && (
            <button
              type="button"
              aria-label={`${t('player.play')} ${index + 1}`}
              title={t('player.play')}
              className="flex size-5 items-center justify-center rounded-sm bg-background/75 text-foreground shadow-sm hover:bg-background"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => {
                event.stopPropagation();
                onPlay();
              }}
            >
              <PlayIcon className="size-3 fill-current" />
            </button>
          )}
          {canPreview && pixels > 100 && (
            <button
              type="button"
              aria-label={t('dub.live_preview')}
              title={t('dub.live_preview')}
              disabled={previewBusy}
              className="flex size-5 items-center justify-center rounded-sm bg-background/75 text-foreground shadow-sm hover:bg-background disabled:opacity-50"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => {
                event.stopPropagation();
                onPreview();
              }}
            >
              {previewing ? (
                <LoaderCircleIcon className="size-3 animate-spin" />
              ) : (
                <HeadphonesIcon className="size-3" />
              )}
            </button>
          )}
        </span>
      )}
      {/* Shown only on a tall track (dub-workspace.css): the line's words under its number. */}
      {pixels >= 40 && (
        <span
          data-slot="timeline-cue-text"
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-1.5 top-6 bottom-1 hidden overflow-hidden break-words text-[11px] font-normal leading-snug text-foreground/85"
        >
          {segment.text}
        </span>
      )}
      {edge('end')}
    </div>
  );
}
