import { CheckIcon, CircleIcon, Repeat1Icon } from 'lucide-react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import type { DubSegment } from './dub-session';
import {
  dubReview,
  estimateSpeechSeconds,
  isReviewed,
  nextUnreviewed,
  reviewedCount,
  setReviewLoop,
  setReviewed,
  stepReviewRate,
} from './dub-review';

/** Loop and speed for the preview, beside the cue it is playing. */
export function DubReviewTransport() {
  const { t } = useTranslation();
  const { rate, loop } = useStore(dubReview, (state) => state);
  return (
    <div data-slot="dub-review-transport" className="flex shrink-0 items-center gap-0.5">
      <Button
        size="icon-xs"
        variant={loop ? 'secondary' : 'ghost'}
        aria-pressed={loop}
        aria-label={t('segmentEditing.review_loop')}
        title={`${t('segmentEditing.review_loop')} (L)`}
        onClick={() => setReviewLoop(!loop)}
      >
        <Repeat1Icon />
      </Button>
      <Button
        size="xs"
        variant={rate === 1 ? 'ghost' : 'secondary'}
        className="min-w-11 tabular-nums"
        aria-label={t('segmentEditing.review_speed', { rate })}
        title={`${t('segmentEditing.review_speed', { rate })} (, .)`}
        onClick={() => stepReviewRate(0)}
      >
        {rate}×
      </Button>
    </div>
  );
}

/** A line's "checked" mark: one click, or R while the line is selected. */
export function DubReviewMark({
  segment,
  scope,
  line,
  className,
}: {
  segment: Pick<DubSegment, 'id' | 'text'>;
  scope: string;
  line: number;
  className?: string;
}) {
  const { t } = useTranslation();
  const done = useStore(dubReview, (state) => isReviewed(state.reviewed, scope, segment));
  if (!scope) return null;
  const label = t(done ? 'segmentEditing.review_marked' : 'segmentEditing.review_mark', { line });
  return (
    <button
      type="button"
      data-slot="dub-review-mark"
      aria-pressed={done}
      aria-label={label}
      title={`${label} (R)`}
      onClick={(event) => {
        event.stopPropagation();
        setReviewed(scope, segment, !done);
      }}
      className={cn(
        'grid size-5 shrink-0 place-items-center rounded-full outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
        done
          ? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
          : 'text-muted-foreground/40 hover:text-muted-foreground',
        className,
      )}
    >
      {done ? <CheckIcon className="size-3" /> : <CircleIcon className="size-3" />}
    </button>
  );
}

/** How many lines are checked; a click goes to the next one that is not. */
export function DubReviewProgress({
  segments,
  scope,
  selectedId,
  onSelect,
}: {
  segments: readonly DubSegment[];
  scope: string;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const reviewed = useStore(dubReview, (state) => state.reviewed);
  if (!scope || !segments.length) return null;
  const done = reviewedCount(reviewed, scope, segments);
  const progress = t('segmentEditing.review_progress', { done, total: segments.length });
  return (
    <Button
      size="xs"
      variant="ghost"
      data-slot="dub-review-progress"
      className="shrink-0 gap-1 tabular-nums text-muted-foreground"
      aria-label={`${progress}. ${t('segmentEditing.review_next')}`}
      title={`${progress}. ${t('segmentEditing.review_next')}`}
      disabled={done >= segments.length}
      onClick={() => {
        const next = nextUnreviewed(reviewed, scope, segments, selectedId);
        if (next) onSelect(next.id);
      }}
    >
      <CheckIcon className={cn(done > 0 && 'text-emerald-600 dark:text-emerald-400')} />
      <span data-slot="dub-review-count">
        {done}/{segments.length}
      </span>
    </Button>
  );
}

/** While a line is edited: about how long its words take against its slot. */
export function DubLengthBudget({
  segment,
  segments,
  code,
}: {
  segment: Pick<DubSegment, 'text' | 'start' | 'end'>;
  segments: readonly Pick<DubSegment, 'text' | 'plan'>[];
  code: string | undefined;
}) {
  const { t } = useTranslation();
  const slot = segment.end - segment.start;
  const estimate = estimateSpeechSeconds(segment.text, code, segments);
  if (!(slot > 0) || !estimate) return null;
  const ratio = estimate / slot;
  return (
    <p
      role="status"
      data-slot="dub-length-budget"
      data-fit={ratio > 1.15 ? 'over' : ratio > 1 ? 'tight' : 'fits'}
      title={t('segmentEditing.budget_title')}
      className={cn(
        'mt-1 flex items-center gap-1.5 px-1.5 text-[11px] tabular-nums',
        ratio > 1.15 ? 'text-destructive' : ratio > 1 ? 'text-warning' : 'text-muted-foreground',
      )}
    >
      <span aria-hidden="true" className="h-1 w-16 overflow-hidden rounded-full bg-muted">
        <span
          className="block h-full rounded-full bg-current"
          style={{ width: `${Math.min(100, ratio * 100)}%` }}
        />
      </span>
      {t('segmentEditing.budget', { estimate: estimate.toFixed(1), slot: slot.toFixed(1) })}
    </p>
  );
}
