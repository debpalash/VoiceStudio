import { hasNarrationSources } from './dub-page-helpers';
import { DubSpeechReady } from './dub-speech-ready';
import { segmentTimeLabel } from './segment-time-label';
import { Menu } from '@base-ui/react/menu';
import { DisabledReason } from '@/components/disabled-reason';
import { getDubTranslationError } from './transcript-issues';
import { HighlightedText } from './segment-highlight';
import { isImeComposing } from '@/lib/ime';
import {
  RefreshCwIcon,
  AlertCircleIcon,
  ChevronDownIcon,
  Clock3Icon,
  HeadphonesIcon,
  LoaderCircleIcon,
  MergeIcon,
  MoreHorizontalIcon,
  PlusIcon,
  ScissorsIcon,
  Trash2Icon,
} from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import {
  deleteDubSegment,
  editDubCueText,
  editDubSegment,
  insertDubSegment,
  mergeDubSegment,
} from './dub-session';
import { useTranslation } from 'react-i18next';
import type { DubSegment } from './dub-session';
import type { DubTranscriptProps } from './dub-transcript-props';

export function DubTranscriptRow({
  busy,
  code,
  compact,
  cursors,
  editingSegmentId,
  expandedSegmentId,
  find,
  inspector,
  issueSeverities,
  livePreview,
  livePreviewEnabled,
  previewDubSegment,
  previewingSegmentId,
  profiles,
  readySpeechIds,
  regenerationBlock,
  seekToSegment,
  segmentVirtualizer,
  selectTranscriptSegment,
  selectedSegmentId,
  selectedSegmentIds,
  session,
  setClipCue,
  setEditingSegmentId,
  setExpandedSegmentId,
  setSelectedSegmentId,
  setSelectedSegmentIds,
  splitAtCursor,
  generateTargets,
  index,
  segment,
}: Pick<
  DubTranscriptProps,
  | 'busy'
  | 'code'
  | 'compact'
  | 'cursors'
  | 'editingSegmentId'
  | 'expandedSegmentId'
  | 'find'
  | 'inspector'
  | 'issueSeverities'
  | 'livePreview'
  | 'livePreviewEnabled'
  | 'previewDubSegment'
  | 'previewingSegmentId'
  | 'profiles'
  | 'readySpeechIds'
  | 'regenerationBlock'
  | 'seekToSegment'
  | 'segmentVirtualizer'
  | 'selectTranscriptSegment'
  | 'selectedSegmentId'
  | 'selectedSegmentIds'
  | 'session'
  | 'setClipCue'
  | 'setEditingSegmentId'
  | 'setExpandedSegmentId'
  | 'setSelectedSegmentId'
  | 'setSelectedSegmentIds'
  | 'splitAtCursor'
  | 'generateTargets'
> & { index: number; segment: DubSegment }) {
  const { t } = useTranslation();
  const translationError = getDubTranslationError(segment, code);
  const speechReady = readySpeechIds.has(segment.id);
  const auditionReason = speechReady ? undefined : regenerationBlock;
  // One line can be re-rendered only into a track that already exists (#4617).
  const canRegenerate = Boolean(
    code &&
    session.tracks.includes(code) &&
    segment.text.trim() &&
    segment.end - segment.start > 0.05,
  );
  const issueSeverity = issueSeverities.get(segment.id);
  return (
    <article
      data-dub-row-id={segment.id}
      aria-current={selectedSegmentId === segment.id ? 'true' : undefined}
      onFocusCapture={() => setSelectedSegmentId(segment.id)}
      className={cn(
        'group/segment relative isolate grid grid-cols-[3.25rem_minmax(0,1fr)] gap-x-2 px-2 py-1.5 transition-[background-color,box-shadow] after:pointer-events-none after:absolute after:right-2 after:bottom-0 after:left-[4.25rem] after:h-px after:bg-gradient-to-r after:from-border/65 after:via-border/35 after:to-transparent after:transition-opacity hover:bg-muted/[0.12] hover:after:opacity-100 focus-within:bg-muted/[0.16] focus-within:after:from-primary/45',
        issueSeverity === 'error' && 'bg-destructive/10 shadow-[inset_3px_0_0_var(--destructive)]',
        issueSeverity === 'warning' && 'bg-warning/10 shadow-[inset_3px_0_0_var(--warning)]',
        selectedSegmentId === segment.id &&
          'bg-primary/[0.05] shadow-[inset_2px_0_0_color-mix(in_oklab,var(--primary)_55%,transparent)] after:from-primary/55 after:via-primary/20',
      )}
    >
      <div
        className={cn(
          'flex items-start gap-1.5 pt-1 font-mono text-[11px] text-muted-foreground/55 transition-colors group-hover/segment:text-muted-foreground/75 group-focus-within/segment:text-muted-foreground',
          selectedSegmentId === segment.id && 'text-muted-foreground/90',
        )}
      >
        <input
          type="checkbox"
          checked={selectedSegmentIds.has(segment.id)}
          disabled={busy || Boolean(session.recovery)}
          aria-label={`${t('modelSettings.select')} ${index + 1}`}
          className="mt-0.5 size-4 accent-primary"
          onChange={() =>
            setSelectedSegmentIds((current) => {
              const next = new Set(current);
              if (next.has(segment.id)) next.delete(segment.id);
              else next.add(segment.id);
              return next;
            })
          }
        />
        <span>{segmentTimeLabel(segment.start)}</span>
      </div>
      <div className="min-w-0">
        <div className="flex min-h-6 min-w-0 items-center gap-1">
          <Button
            id={`dub-cue-trigger-${index}`}
            data-segment-options-trigger
            size="sm"
            variant="ghost"
            className={cn(
              'h-6 min-w-0 max-w-[14rem] justify-start px-1 text-[11px] font-medium tracking-[0.01em] text-muted-foreground hover:text-foreground group-hover/segment:text-foreground group-focus-within/segment:text-foreground/85',
              selectedSegmentId === segment.id && 'text-foreground/85',
            )}
            aria-expanded={expandedSegmentId === segment.id}
            aria-controls={
              expandedSegmentId === segment.id ? `dub-segment-options-${index}` : undefined
            }
            onClick={() => {
              setExpandedSegmentId((current) => (current === segment.id ? null : segment.id));
              requestAnimationFrame(() => segmentVirtualizer.measure());
            }}
          >
            <ChevronDownIcon
              className={cn(
                'size-3.5 transition-transform',
                expandedSegmentId === segment.id && 'rotate-180',
              )}
            />
            <span className="truncate">
              {segment.speaker_id || t('clone.voice_source')} &middot;{' '}
              {profiles.data?.find((profile) => profile.id === segment.profile_id)?.name ||
                (segment.profile_id?.startsWith('auto:') ? t('clone.auto') : segment.profile_id) ||
                t('clone.auto')}
            </span>
          </Button>
          <span className="flex-1" />
          {(translationError ||
            segment.translate_degraded ||
            segment.plan?.status === 'tight' ||
            segment.plan?.status === 'impossible' ||
            segment.fit_status?.status === 'overflows') && (
            <div className="ml-auto flex shrink-0 flex-wrap justify-end gap-1">
              {translationError && (
                <span
                  className="inline-flex items-center gap-1 rounded-full bg-destructive/10 px-1.5 py-0.5 text-[10px] font-medium text-destructive"
                  title={t('segment.translate_error_title', {
                    error: translationError,
                  })}
                >
                  <AlertCircleIcon className="size-3" />
                  {t('common.error')}
                </span>
              )}
              {segment.translate_degraded && (
                <span
                  className="inline-flex items-center gap-1 rounded-full bg-warning/10 px-1.5 py-0.5 text-[10px] font-medium text-warning"
                  title={t('segment.translate_degraded_title', {
                    reason: segment.translate_degraded,
                  })}
                >
                  <AlertCircleIcon className="size-3" />
                  {t('dub.fast_quality')}
                </span>
              )}
              {segment.plan?.status === 'tight' && (
                <span
                  className="inline-flex items-center gap-1 rounded-full bg-warning/10 px-1.5 py-0.5 text-[10px] font-medium text-warning"
                  title={t('segment.plan_tight_title', {
                    est: segment.plan.est_dur_s.toFixed(1),
                    avail: segment.plan.available_s.toFixed(1),
                  })}
                >
                  <Clock3Icon className="size-3" />
                  {t('segment.plan_tight')}
                </span>
              )}
              {segment.plan?.status === 'impossible' && (
                <span
                  className="inline-flex items-center gap-1 rounded-full bg-destructive/10 px-1.5 py-0.5 text-[10px] font-medium text-destructive"
                  title={t('segment.plan_impossible_title', {
                    est: segment.plan.est_dur_s.toFixed(1),
                    avail: segment.plan.available_s.toFixed(1),
                    seconds: segment.plan.est_overrun_s.toFixed(1),
                  })}
                >
                  <AlertCircleIcon className="size-3" />
                  {t('segment.plan_impossible', {
                    seconds: segment.plan.est_overrun_s.toFixed(1),
                  })}
                </span>
              )}
              {segment.fit_status?.status === 'overflows' && (
                <span
                  className="inline-flex items-center gap-1 rounded-full bg-destructive/10 px-1.5 py-0.5 text-[10px] font-medium text-destructive"
                  title={t('segment.fit_overflows_title', {
                    seconds: (segment.fit_status.overflow_s || 0).toFixed(1),
                  })}
                >
                  <ScissorsIcon className="size-3" />
                  {t('segment.fit_overflows', {
                    seconds: (segment.fit_status.overflow_s || 0).toFixed(1),
                  })}
                </span>
              )}
            </div>
          )}
          {issueSeverity && (
            <Button
              size="xs"
              variant="ghost"
              className={issueSeverity === 'error' ? 'text-destructive' : 'text-warning'}
              onClick={() => {
                setExpandedSegmentId(segment.id);
                selectTranscriptSegment(segment.id);
              }}
            >
              <AlertCircleIcon />
              {t(issueSeverity === 'error' ? 'dub.issue_blocking' : 'dub.issue_warning')}
            </Button>
          )}
          {session.narration?.enabled && hasNarrationSources(segment) && (
            <span className="text-[10px] text-muted-foreground">
              {t('dub.narration_sources', {
                count: segment.source_ids?.length ?? 0,
              })}
            </span>
          )}
          {speechReady && (
            <DubSpeechReady
              loading={Boolean(previewingSegmentId)}
              onPlay={() => void previewDubSegment(segment)}
            />
          )}
          {segment.fit_status?.auto_adjusted && (
            <span className="text-[10px] text-muted-foreground">
              {t('dub.speech_auto_adjusted')}
            </span>
          )}
          {segment.qc_flagged && (
            <span
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-warning/10 px-1.5 py-0.5 text-[10px] font-medium text-warning"
              title={segment.qc_recognized || t('dub.qc_btn')}
            >
              <AlertCircleIcon className="size-3" />
              {t('dub.verify')}
            </span>
          )}
          <div className="ml-auto flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover/segment:opacity-100 group-focus-within/segment:opacity-100">
            {canRegenerate && (
              <DisabledReason reason={regenerationBlock}>
                {(describedBy) => (
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    disabled={busy || Boolean(session.recovery || regenerationBlock)}
                    aria-label={t('dub.regen_one')}
                    aria-describedby={describedBy}
                    title={t('dub.regen_one')}
                    onClick={() => generateTargets([segment.id])}
                  >
                    <RefreshCwIcon />
                  </Button>
                )}
              </DisabledReason>
            )}
            <DisabledReason reason={auditionReason}>
              {(describedBy) => (
                <Button
                  size="icon-xs"
                  variant="ghost"
                  disabled={
                    busy ||
                    !segment.text.trim() ||
                    Boolean(session.recovery || auditionReason) ||
                    Boolean(previewingSegmentId)
                  }
                  aria-label={t('dub.live_preview')}
                  aria-describedby={describedBy}
                  aria-busy={
                    previewingSegmentId === segment.id || livePreview.liveSegmentId === segment.id
                  }
                  aria-pressed={livePreview.liveSegmentId === segment.id}
                  className={cn(
                    livePreview.liveSegmentId === segment.id && 'bg-primary/10 text-primary',
                  )}
                  onClick={() => {
                    if (speechReady || !livePreviewEnabled) void previewDubSegment(segment);
                    else if (!auditionReason) livePreview.onToggle(segment);
                  }}
                >
                  {previewingSegmentId === segment.id ||
                  livePreview.liveSegmentId === segment.id ? (
                    <LoaderCircleIcon className="animate-spin" />
                  ) : (
                    <HeadphonesIcon />
                  )}
                </Button>
              )}
            </DisabledReason>
            <Menu.Root>
              <Menu.Trigger
                disabled={busy || Boolean(session.recovery)}
                aria-label={t('segmentEditing.more')}
                className={buttonVariants({
                  variant: 'ghost',
                  size: 'icon-xs',
                })}
              >
                <MoreHorizontalIcon />
              </Menu.Trigger>
              <Menu.Portal>
                <Menu.Positioner sideOffset={6} align="end" className="z-50">
                  <Menu.Popup className="min-w-52 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
                    {session.jobId && code && speechReady && (
                      <Menu.Item
                        onClick={() =>
                          setClipCue({
                            job: session.jobId!,
                            language: code,
                            id: segment.id,
                          })
                        }
                        className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                      >
                        <HeadphonesIcon className="size-4" />
                        {t('dub.clip_takes')}
                      </Menu.Item>
                    )}
                    <Menu.Item
                      disabled={segment.text.trim().length < 2}
                      onClick={() => splitAtCursor(segment.id, segment.text)}
                      className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                    >
                      <ScissorsIcon className="size-4" />
                      {t('segmentEditing.split')}
                    </Menu.Item>
                    <Menu.Item
                      disabled={index === 0}
                      onClick={() => mergeDubSegment(segment.id, 'prev')}
                      className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                    >
                      <MergeIcon className="size-4" />
                      {t('segmentEditing.mergePrevious')}
                    </Menu.Item>
                    <Menu.Item
                      disabled={index === session.segments.length - 1}
                      onClick={() => mergeDubSegment(segment.id)}
                      className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                    >
                      <MergeIcon className="size-4" />
                      {t('segmentEditing.mergeNext')}
                    </Menu.Item>
                    <Menu.Item
                      onClick={() => insertDubSegment(segment.id)}
                      className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                    >
                      <PlusIcon className="size-4" />
                      {t('segmentEditing.insert')}
                    </Menu.Item>
                  </Menu.Popup>
                </Menu.Positioner>
              </Menu.Portal>
            </Menu.Root>
            <Button
              size="icon-xs"
              variant="ghost"
              disabled={busy || Boolean(session.recovery)}
              aria-label={t('common.delete')}
              onClick={() => deleteDubSegment(segment.id)}
            >
              <Trash2Icon />
            </Button>
          </div>
        </div>
        {segment.text_original && segment.text_original !== segment.text && (
          <p dir="auto" className="mx-1.5 text-xs leading-snug text-muted-foreground">
            <HighlightedText
              text={segment.text_original}
              query={find.query}
              {...find.activeRange(segment.id, 'text_original')}
            />
          </p>
        )}
        {editingSegmentId === segment.id ? (
          <textarea
            dir="auto"
            data-segment-id={segment.id}
            aria-label={t('clone.text_label') + ' ' + (index + 1)}
            rows={1}
            autoFocus
            className="min-h-8 max-h-32 w-full resize-y overflow-y-auto rounded-md border border-input bg-background/35 px-2 py-1 text-sm leading-5 outline-none transition-[background-color,border-color,box-shadow] [field-sizing:content] focus-visible:ring-2 focus-visible:ring-ring"
            disabled={busy || Boolean(session.recovery)}
            value={segment.text}
            onBlur={() => setEditingSegmentId(null)}
            onKeyDown={(event) => {
              if (event.key !== 'Escape' || isImeComposing(event)) return;
              event.preventDefault();
              const row = event.currentTarget.closest('[data-dub-row-id]');
              setEditingSegmentId(null);
              requestAnimationFrame(() =>
                row?.querySelector<HTMLButtonElement>('button[data-segment-id]')?.focus(),
              );
            }}
            onSelect={(event) =>
              cursors.current.set(segment.id, event.currentTarget.selectionStart)
            }
            onChange={(event) => {
              const text = event.target.value;
              editDubCueText(segment.id, text);
              livePreview.onEdit(segment, text);
            }}
          />
        ) : (
          <button
            type="button"
            data-segment-id={segment.id}
            aria-label={segment.text.trim() ? undefined : t('clone.text_label') + ' ' + (index + 1)}
            disabled={busy || Boolean(session.recovery)}
            className={cn(
              'block min-h-7 w-full rounded-md bg-transparent px-1.5 py-0.5 text-left text-sm leading-5 text-foreground/90 outline-none transition-[color,background-color,box-shadow] hover:bg-background/25 hover:text-foreground focus-visible:bg-background/35 focus-visible:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60',
              selectedSegmentId === segment.id &&
                'bg-background/25 text-foreground shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--border)_45%,transparent)]',
            )}
            onClick={() => {
              setSelectedSegmentId(segment.id);
              seekToSegment(segment);
              setEditingSegmentId(segment.id);
            }}
          >
            <HighlightedText
              className={find.holdsActive(segment.id, 'text') ? undefined : 'line-clamp-2'}
              dir="auto"
              text={segment.text}
              query={find.query}
              {...find.activeRange(segment.id, 'text')}
            />
          </button>
        )}
        {segment.plan?.suggested_text && (
          <div className="flex items-center gap-2 rounded-md border border-warning/20 bg-warning/5 p-1.5 text-xs">
            <span className="min-w-0 flex-1 truncate text-muted-foreground">
              {segment.plan.suggested_text}
            </span>
            <Button
              size="xs"
              variant="outline"
              disabled={busy || Boolean(session.recovery)}
              title={t('segment.plan_apply_title', {
                text: segment.plan.suggested_text,
              })}
              onClick={() => {
                const text = segment.plan?.suggested_text;
                if (!text) return;
                editDubSegment(
                  segment.id,
                  {
                    text,
                    translations: code
                      ? { ...segment.translations, [code]: text }
                      : segment.translations,
                  },
                  { translationLanguage: code },
                );
              }}
            >
              {t('segment.plan_apply')}
            </Button>
          </div>
        )}
        <div className="text-xs">{!compact && expandedSegmentId === segment.id && inspector}</div>
      </div>
    </article>
  );
}
