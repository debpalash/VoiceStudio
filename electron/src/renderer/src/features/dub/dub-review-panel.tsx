import { useMemo, useRef, useState } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import {
  AlertTriangleIcon,
  CircleCheckBigIcon,
  CircleDashedIcon,
  LanguagesIcon,
  ListChecksIcon,
  type LucideIcon,
} from 'lucide-react';
import { formatTimestamp } from '@shared/utils/timeFormat';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import { VirtualList } from '@/components/virtual-list';
import { cn } from '@/lib/utils';
import type { DubSegment, DubSession } from './dub-session';
import { dubSegmentIssues } from './dub-issue-state';
import { leftUntranslated } from './dub-left-untranslated';
import { dubReview, isReviewed, reviewScope } from './dub-review';
import { DubPanelHeader } from './dub-panel-header';
import { dubSourceLanguage } from './source-language';

export type ReviewFilter = 'issues' | 'untranslated' | 'unchecked';
const FILTERS: ReviewFilter[] = ['issues', 'untranslated', 'unchecked'];

export interface ReviewItem {
  segment: DubSegment;
  index: number;
  /** For issues: the `dub.issue_*` kind, and whether it blocks the track. */
  kind?: string;
  severity?: 'error' | 'warning';
}

type ReviewSession = DubSession;

/**
 * What is left to do on the open dub, one list per kind: lines with a
 * problem (as the transcript's notice names them), lines without a
 * translation in the target language, and lines not yet marked as checked.
 */
export function reviewItems(
  session: ReviewSession,
  code: string | undefined,
  reviewed: Record<string, string[]>,
): Record<ReviewFilter, ReviewItem[]> {
  const issues = dubSegmentIssues(session).map(({ segment, index, kind, severity }) => ({
    segment,
    index,
    kind,
    severity,
  }));
  // After a target-language subtitle import the lines already hold that language.
  const written = session.subtitleTargetLang
    ? [session.subtitleTargetLang]
    : [session.sourceLanguage, session.sourceLang];
  const translating = Boolean(code && !written.includes(code));
  const scope = reviewScope(session.jobId, code);
  const untranslated: ReviewItem[] = [];
  const unchecked: ReviewItem[] = [];
  session.segments.forEach((segment, index) => {
    if (!segment.text.trim()) return;
    if (
      translating &&
      code &&
      (!hasCompleteTranslation([segment], code) ||
        leftUntranslated(
          segment.text_original ?? '',
          segment.translations?.[code] ?? segment.text,
          dubSourceLanguage(session.sourceLanguage, session.sourceLang),
          code,
        ))
    )
      untranslated.push({ segment, index });
    if (scope && !isReviewed(reviewed, scope, segment)) unchecked.push({ segment, index });
  });
  return { issues, untranslated, unchecked };
}

const FILTER_ICON: Record<ReviewFilter, LucideIcon> = {
  issues: AlertTriangleIcon,
  untranslated: LanguagesIcon,
  unchecked: CircleDashedIcon,
};
const FILTER_TONE: Record<ReviewFilter, string> = {
  issues: 'text-warning',
  untranslated: 'text-sky-600 dark:text-sky-400',
  unchecked: 'text-muted-foreground',
};

/**
 * The Review panel: a checked-progress bar, one icon chip per list with its
 * count, and the chosen list's lines. Choosing a line opens it in the
 * transcript and moves the playhead there.
 */
export function DubReviewPanel({
  session,
  code,
  selectedId,
  onOpen,
}: {
  session: ReviewSession;
  code: string | undefined;
  selectedId: string | null;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation();
  const reviewed = useStore(dubReview, (state) => state.reviewed);
  const lists = useMemo(() => reviewItems(session, code, reviewed), [session, code, reviewed]);
  const [chosen, setChosen] = useState<ReviewFilter | null>(null);
  // Until the user picks a list, show the first one with something in it.
  const filter = chosen ?? FILTERS.find((name) => lists[name].length) ?? 'issues';
  const items = lists[filter];
  const spoken = session.segments.filter((segment) => segment.text.trim()).length;
  const done = Math.max(0, spoken - lists.unchecked.length);
  const scroller = useRef<HTMLDivElement>(null);
  const progress = t('segmentEditing.review_progress', { done, total: spoken });
  return (
    <div data-slot="dub-review" className="@container/review flex min-h-0 flex-1 flex-col">
      {/* The name and the checked progress share the header row. */}
      <DubPanelHeader icon={ListChecksIcon} title={t('dub.review_panel')}>
        <div className="flex min-w-0 flex-1 items-center gap-2 ps-2" title={progress}>
          <span
            role="progressbar"
            aria-label={progress}
            aria-valuemin={0}
            aria-valuemax={spoken}
            aria-valuenow={done}
            className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted"
          >
            <span
              className="block h-full rounded-full bg-success transition-[width] duration-500 ease-out"
              style={{ width: spoken ? `${(done / spoken) * 100}%` : 0 }}
            />
          </span>
          <span className="shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums">
            {done}/{spoken}
          </span>
        </div>
      </DubPanelHeader>
      <div className="shrink-0 border-b border-border/45 p-2">
        <div
          role="radiogroup"
          aria-label={t('dub.review_panel')}
          className="grid grid-cols-1 gap-1 @min-[20rem]/review:grid-cols-3"
        >
          {FILTERS.map((name, index) => {
            const Icon = FILTER_ICON[name];
            const count = lists[name].length;
            const label = t(`dub.review_${name}`);
            return (
              <button
                key={name}
                type="button"
                role="radio"
                aria-checked={filter === name}
                aria-label={`${label} · ${count}`}
                title={label}
                data-review-filter={name}
                tabIndex={filter === name ? 0 : -1}
                onKeyDown={(event) => {
                  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
                  const previous = event.key === 'ArrowUp' || event.key === 'ArrowLeft';
                  if (!previous && event.key !== 'ArrowDown' && event.key !== 'ArrowRight') return;
                  event.preventDefault();
                  event.stopPropagation();
                  const next =
                    FILTERS[(index + (previous ? -1 : 1) + FILTERS.length) % FILTERS.length];
                  setChosen(next);
                  event.currentTarget.parentElement
                    ?.querySelector<HTMLButtonElement>(`[data-review-filter="${next}"]`)
                    ?.focus();
                }}
                onClick={() => setChosen(name)}
                className={cn(
                  'flex min-h-8 min-w-0 items-center gap-2 rounded-lg px-2 py-1 text-start @min-[20rem]/review:flex-col @min-[20rem]/review:justify-center @min-[20rem]/review:gap-1 @min-[20rem]/review:text-center outline-none transition-[background-color,box-shadow,scale] duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.97]',
                  filter === name && 'bg-primary/12 text-primary ring-1 ring-primary/40',
                )}
              >
                <span className="flex shrink-0 items-center gap-1.5">
                  <Icon
                    aria-hidden="true"
                    className={cn(
                      'size-3.5',
                      count ? FILTER_TONE[name] : 'text-muted-foreground/60',
                    )}
                  />
                  <span className="text-sm font-semibold tabular-nums">{count}</span>
                </span>
                <span className="min-w-0 text-xs leading-tight [overflow-wrap:anywhere]">
                  {label}
                </span>
              </button>
            );
          })}
        </div>
      </div>
      <div ref={scroller} className="scroll-reveal min-h-0 flex-1 overflow-y-auto p-1">
        {items.length ? (
          <VirtualList
            // A new list fades in instead of swapping in place.
            key={filter}
            className="motion-safe:animate-in motion-safe:duration-200 motion-safe:fade-in"
            items={items}
            scrollRef={scroller}
            getKey={(item) => item.segment.id}
            activeKey={selectedId ?? undefined}
            estimateSize={32}
            aria-label={t(`dub.review_${filter}`)}
            renderRow={(item) => (
              <ReviewRow
                item={item}
                filter={filter}
                active={item.segment.id === selectedId}
                onOpen={onOpen}
              />
            )}
          />
        ) : (
          <div className="flex h-full min-h-24 flex-col items-center justify-center gap-1.5 text-muted-foreground">
            <CircleCheckBigIcon aria-hidden="true" className="size-6 text-success" />
            <span className="text-xs">{t('dub.review_clear')}</span>
          </div>
        )}
      </div>
    </div>
  );
}

function ReviewRow({
  item,
  filter,
  active,
  onOpen,
}: {
  item: ReviewItem;
  filter: ReviewFilter;
  active: boolean;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation();
  const Icon = FILTER_ICON[filter];
  const tone =
    filter === 'issues'
      ? item.severity === 'error'
        ? 'text-destructive'
        : 'text-warning'
      : FILTER_TONE[filter];
  const problem = item.kind ? t(`dub.issue_${item.kind}`) : undefined;
  return (
    <button
      type="button"
      data-review-line={item.segment.id}
      aria-current={active ? 'true' : undefined}
      aria-label={`${t('dub.issue_segment', { number: item.index + 1 })} · ${problem ?? item.segment.text} · ${formatTimestamp(item.segment.start, { decimals: 1 })}`}
      title={problem ?? item.segment.text}
      onClick={() => onOpen(item.segment.id)}
      className={cn(
        'flex w-full min-w-0 items-center gap-2 min-h-8 rounded-md px-2 py-1 text-start shadow-[inset_2px_0_0_transparent] outline-none transition-[background-color,box-shadow,scale] duration-200 hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.985]',
        active && 'bg-accent shadow-[inset_2px_0_0_var(--primary)]',
      )}
    >
      {/* One line per item: its number, what it says, when. The chosen list already
          names the kind, so only problems, which differ in severity, carry an icon. */}
      {filter === 'issues' && <Icon aria-hidden="true" className={cn('size-3.5 shrink-0', tone)} />}
      <span className="w-6 shrink-0 text-end font-mono text-[10.5px] text-muted-foreground tabular-nums">
        {item.index + 1}
      </span>
      <span className="min-w-0 flex-1 truncate text-xs">{problem ?? item.segment.text}</span>
      <span className="shrink-0 font-mono text-[10.5px] text-muted-foreground tabular-nums">
        {formatTimestamp(item.segment.start, { decimals: 1 })}
      </span>
    </button>
  );
}
