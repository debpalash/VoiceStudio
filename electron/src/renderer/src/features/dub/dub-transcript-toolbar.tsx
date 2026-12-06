import type { ReactNode } from 'react';
import { LIVE_PREVIEW_KEY, describeMirrorOutcome } from './dub-workspace-helpers';
import { allSegmentsSelected } from './dub-page-helpers';
import { Menu } from '@base-ui/react/menu';
import { TranscriptIssueNavigation } from './transcript-issue-navigation';
import {
  BookOpenIcon,
  CheckCheckIcon,
  ClipboardPasteIcon,
  AudioWaveformIcon,
  HeadphonesIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  MoreHorizontalIcon,
  Redo2Icon,
  RotateCcwIcon,
  ShieldCheckIcon,
  Undo2Icon,
  WandSparklesIcon,
  XIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button, buttonVariants } from '@/components/ui/button';
import { LanguagePicker } from '@/features/clone/language-picker';
import { describeError } from '@/lib/api/client';
import {
  translateDub,
  redoDubEdit,
  dubSession,
  switchDubEditingLanguage,
  undoDubEdit,
  cleanupDubSegments,
  mirrorDubSourceDelivery,
  keepDubSourceText,
  restoreDubSegments,
  skipFailedDubTranslations,
} from './dub-session';
import { cn } from '@/lib/utils';
import { useTranslation } from 'react-i18next';
import type { DubTranscriptProps } from './dub-transcript-props';

export function DubTranscriptToolbar({
  activeTranslationProgress,
  batchTargets,
  busy,
  canRestoreOriginal,
  cancelling,
  clearAuditions,
  code,
  editHistory,
  failedTranslationCount,
  glossaryLabel,
  glossaryOpen,
  livePreviewEnabled,
  narrationPending,
  pasteTranslationOpen,
  provider,
  qcRunning,
  retryTranslationReady,
  selectTranscriptSegment,
  selectedSegmentId,
  selectedSegmentIds,
  session,
  setGlossaryOpen,
  setLivePreviewEnabled,
  setPasteTranslationOpen,
  setSelectedSegmentIds,
  target,
  verificationPublication,
  verifyDub,
  translate,
  navigation,
  findToggle,
}: {
  /** The cue-number jump, beside the title. */
  navigation?: ReactNode;
  /** Opens transcript search, at the start of the actions. */
  findToggle?: ReactNode;
} & Pick<
  DubTranscriptProps,
  | 'activeTranslationProgress'
  | 'batchTargets'
  | 'busy'
  | 'canRestoreOriginal'
  | 'cancelling'
  | 'clearAuditions'
  | 'code'
  | 'editHistory'
  | 'failedTranslationCount'
  | 'glossaryLabel'
  | 'glossaryOpen'
  | 'livePreviewEnabled'
  | 'narrationPending'
  | 'pasteTranslationOpen'
  | 'provider'
  | 'qcRunning'
  | 'retryTranslationReady'
  | 'selectTranscriptSegment'
  | 'selectedSegmentId'
  | 'selectedSegmentIds'
  | 'session'
  | 'setGlossaryOpen'
  | 'setLivePreviewEnabled'
  | 'setPasteTranslationOpen'
  | 'setSelectedSegmentIds'
  | 'target'
  | 'verificationPublication'
  | 'verifyDub'
  | 'translate'
>) {
  const { t } = useTranslation();
  const allSelected = allSegmentsSelected(selectedSegmentIds, session.segments);
  return (
    <div
      data-slot="dub-transcript-toolbar"
      data-dock-handle=""
      className="grid min-h-10 w-full min-w-0 shrink-0 grid-cols-[auto_minmax(0,1fr)] items-center border-b border-border/60 px-3 py-px"
      style={{ backgroundColor: 'var(--background)' }}
    >
      <div className="col-start-1 row-start-1 flex min-w-0 items-center gap-1.5">
        <h2
          className={cn(
            'shrink-0 text-sm font-semibold',
            // A narrow pane gives the title's room to its controls; the panel still names it.
            'sr-only @min-[40rem]/script:not-sr-only',
          )}
        >
          {t('dub.transcript')}
        </h2>
        {batchTargets.length > 1 && (
          <>
            <LanguagePicker
              value={target}
              ariaLabel={t('dub.target_language')}
              options={batchTargets.map((item) => item.lang)}
              disabled={busy || cancelling || Boolean(session.recovery)}
              onValueChange={(language) => {
                const next = batchTargets.find((item) => item.lang === language);
                if (next) switchDubEditingLanguage(next);
              }}
              className="h-8 w-28 min-w-0 shrink bg-muted/30 @min-[32rem]/script:w-32"
            />
            <span
              className="hidden shrink-0 rounded-md bg-muted/40 px-1.5 py-0.5 text-xs tabular-nums text-muted-foreground @min-[32rem]/script:inline"
              title={`${activeTranslationProgress.ready}/${activeTranslationProgress.total}`}
            >
              {activeTranslationProgress.ready}/{activeTranslationProgress.total}
            </span>
          </>
        )}
        <Button
          data-slot="dub-live-preview-toggle"
          size="sm"
          variant={livePreviewEnabled ? 'secondary' : 'ghost'}
          aria-pressed={livePreviewEnabled}
          aria-label={t('dub.live_preview')}
          title={t('dub.live_preview_title')}
          disabled={busy || Boolean(session.recovery)}
          onClick={() => {
            const next = !livePreviewEnabled;
            setLivePreviewEnabled(next);
            clearAuditions();
            try {
              localStorage.setItem(LIVE_PREVIEW_KEY, next ? '1' : '0');
            } catch {
              // The toggle still applies for this session.
            }
          }}
        >
          <HeadphonesIcon />
          <span className="hidden @min-[60rem]/script:inline">{t('dub.live_preview')}</span>
        </Button>
        {navigation}
      </div>
      <div className="col-start-2 row-start-1 flex min-w-0 items-center gap-1 overflow-x-auto ps-2 [scrollbar-width:thin] [&>button:first-child]:ms-auto">
        {findToggle}
        <Button
          size="sm"
          variant="ghost"
          aria-label={t('projects.all')}
          title={t('projects.all')}
          aria-pressed={allSelected}
          onClick={() =>
            setSelectedSegmentIds((current) =>
              allSegmentsSelected(current, session.segments)
                ? new Set()
                : new Set(session.segments.map((segment) => segment.id)),
            )
          }
        >
          <CheckCheckIcon />
          <span className="hidden @min-[44rem]/script:inline">{t('projects.all')}</span>
        </Button>
        <Button
          size="sm"
          variant="ghost"
          aria-label={t('segmentEditing.undo')}
          title={t('segmentEditing.undo')}
          disabled={busy || Boolean(session.recovery) || editHistory.undoDepth === 0}
          onClick={undoDubEdit}
        >
          <Undo2Icon />
          <span className="hidden @min-[66rem]/script:inline">{t('segmentEditing.undo')}</span>
        </Button>
        <Button
          size="sm"
          variant="ghost"
          aria-label={t('segmentEditing.redo')}
          title={t('segmentEditing.redo')}
          disabled={busy || Boolean(session.recovery) || editHistory.redoDepth === 0}
          onClick={redoDubEdit}
        >
          <Redo2Icon />
          <span className="hidden @min-[66rem]/script:inline">{t('segmentEditing.redo')}</span>
        </Button>
        {failedTranslationCount > 0 && code && (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy || Boolean(session.recovery) || !retryTranslationReady}
            onClick={() =>
              void translateDub(code, provider?.id || 'argos', {
                retryFailed: true,
              })
            }
          >
            <RotateCcwIcon />
            {t('dub.retry_failed', {
              count: failedTranslationCount,
            })}
          </Button>
        )}
        <Button
          size="sm"
          variant={pasteTranslationOpen ? 'secondary' : 'ghost'}
          disabled={busy || Boolean(session.recovery) || !code}
          aria-expanded={pasteTranslationOpen}
          aria-label={t('dub.paste_translation_btn')}
          title={t('dub.paste_translation_btn')}
          onClick={() => {
            setPasteTranslationOpen((open) => !open);
            setGlossaryOpen(false);
          }}
        >
          <ClipboardPasteIcon />
          <span className="hidden @min-[47rem]/script:inline">
            {t('dub.paste_translation_btn')}
          </span>
        </Button>
        <Button
          size="sm"
          variant={glossaryOpen ? 'secondary' : 'ghost'}
          disabled={busy || Boolean(session.recovery) || !code || !session.jobId}
          aria-expanded={glossaryOpen}
          aria-label={glossaryLabel}
          title={glossaryLabel}
          onClick={() => {
            setGlossaryOpen((open) => !open);
            setPasteTranslationOpen(false);
          }}
        >
          <BookOpenIcon />
          <span className="hidden @min-[55rem]/script:inline">{glossaryLabel}</span>
        </Button>
        <Menu.Root>
          <Menu.Trigger
            disabled={busy || Boolean(session.recovery)}
            aria-label={t('segmentEditing.more')}
            className={buttonVariants({
              variant: 'ghost',
              size: 'icon-sm',
            })}
          >
            {session.phase === 'cleaning' || session.phase === 'mirroring' ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <MoreHorizontalIcon />
            )}
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Positioner sideOffset={6} align="end" className="z-50">
              <Menu.Popup className="min-w-52 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
                <Menu.Item
                  disabled={!session.jobId || Boolean(session.narration?.enabled)}
                  onClick={() =>
                    void cleanupDubSegments()
                      .then((removed) => {
                        if (removed === null) {
                          toast.error(
                            t('dub_workflow.cleanup_failed', {
                              message: dubSession.state.error || t('common.error'),
                            }),
                          );
                          return;
                        }
                        const valid = new Set(dubSession.state.segments.map((item) => item.id));
                        setSelectedSegmentIds(
                          (current) => new Set([...current].filter((id) => valid.has(id))),
                        );
                        toast.success(
                          removed
                            ? t('dub_workflow.cleaned', {
                                count: removed,
                              })
                            : t('dub_workflow.segments_clean'),
                        );
                      })
                      .catch((error) =>
                        toast.error(
                          t('dub_workflow.cleanup_failed', {
                            message: describeError(error),
                          }),
                        ),
                      )
                  }
                  className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                >
                  <WandSparklesIcon className="size-4" />
                  {t('dub.clean_up')}
                </Menu.Item>
                <Menu.Item
                  disabled={!session.jobId || Boolean(session.narration?.enabled)}
                  onClick={() =>
                    void mirrorDubSourceDelivery()
                      .then((outcome) => {
                        const notice = describeMirrorOutcome(
                          outcome,
                          dubSession.state.error || t('common.error'),
                        );
                        const emit = {
                          error: toast.error,
                          success: toast.success,
                          info: toast.info,
                        }[notice.tone];
                        emit(t(notice.key, notice.params));
                      })
                      .catch((error) =>
                        toast.error(
                          t('dub_workflow.mirror_failed', {
                            message: describeError(error),
                          }),
                        ),
                      )
                  }
                  className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                >
                  <AudioWaveformIcon className="size-4" />
                  {t('dub.mirror_delivery')}
                </Menu.Item>
                <Menu.Item
                  disabled={!session.segments.length}
                  onClick={() => keepDubSourceText(session.sourceLanguage)}
                  className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                >
                  <LanguagesIcon className="size-4" />
                  {t('dub.keep_source_text')}
                </Menu.Item>
                <Menu.Item
                  disabled={!canRestoreOriginal}
                  onClick={restoreDubSegments}
                  className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent"
                >
                  <RotateCcwIcon className="size-4" />
                  {t('dub.restore')}
                </Menu.Item>
                {failedTranslationCount > 0 && code && (
                  <Menu.Item
                    onClick={() => skipFailedDubTranslations(code)}
                    className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                  >
                    <XIcon className="size-4" />
                    {t('dub.skip_failed')}
                  </Menu.Item>
                )}
              </Menu.Popup>
            </Menu.Positioner>
          </Menu.Portal>
        </Menu.Root>
        {session.phase === 'done' && session.tracks.length > 0 && (
          <Button
            size="sm"
            variant="ghost"
            title={t('dub.qc_btn')}
            disabled={
              qcRunning ||
              busy ||
              narrationPending ||
              Boolean(session.recovery) ||
              !verificationPublication
            }
            aria-busy={qcRunning}
            onClick={() => void verifyDub()}
          >
            {qcRunning ? <LoaderCircleIcon className="animate-spin" /> : <ShieldCheckIcon />}
            {t('dub.verify')}
          </Button>
        )}
        {translate}
      </div>
      <TranscriptIssueNavigation
        segments={session.segments}
        language={code}
        selectedId={selectedSegmentId}
        disabled={busy || Boolean(session.recovery)}
        onSelect={selectTranscriptSegment}
      />
    </div>
  );
}
