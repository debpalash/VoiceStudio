import type { Dispatch, ReactNode, RefObject, SetStateAction } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Virtualizer as ReactVirtualizer } from '@tanstack/react-virtual';
import type { MultiLanguageTarget } from '@shared/utils/multiLang';
import type { Profile } from '@/lib/api/types';
import type { CatalogueModel } from '@/features/settings/model-catalogue-query';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { CheckpointStage } from './checkpoint-banner';
import type { CueBounds } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import type { TextMatch } from './segment-find';
import { LIVE_PREVIEW_KEY, describeMirrorOutcome, targetOptions } from './dub-workspace-helpers';
import { DubIssuesPanel } from './dub-issues';
import { type DubGuideStep } from './dub-project-guide';
import { DubGenerationReview } from './dub-generation-review';
import type { DubGenerationOptions } from './dub-generation-request';
import { DubSpeechReady } from './dub-speech-ready';
import {
  dubInputSelection,
  type DubInputOptions,
} from './dub-input-selection';
import { segmentTimeLabel } from './segment-time-label';
import { Menu } from '@base-ui/react/menu';
import { PipelineFailure } from '@/components/pipeline-failure';
import { EngineNotice } from '@/components/engine-notice';
import { DisabledReason } from '@/components/disabled-reason';
import { AgentFixButton } from '@/components/agent-fix-button';
import { DubEmptyState } from './dub-empty-state';
import { dubSourceLanguage } from './source-language';
import { TranscriptIssueNavigation } from './transcript-issue-navigation';
import { getDubTranslationError } from './transcript-issues';
import { PasteTranslation } from './paste-translation';
import { GlossaryPanel } from './glossary-panel';
import { DubCueJump } from './dub-cue-jump';
import { SegmentFindBar } from './segment-find-bar';
import { HighlightedText } from './segment-highlight';
import { CheckpointBanner } from './checkpoint-banner';
import { DubbingDemo } from './dubbing-demo';
import { Link } from '@tanstack/react-router';
import { isImeComposing } from '@/lib/ime';
import { useTranslation } from 'react-i18next';
import {
  AlertCircleIcon,
  BookOpenIcon,
  CheckCheckIcon,
  ChevronDownIcon,
  ClipboardPasteIcon,
  Clock3Icon,
  AudioWaveformIcon,
  HeadphonesIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  MergeIcon,
  MoreHorizontalIcon,
  PlusIcon,
  Redo2Icon,
  RotateCcwIcon,
  ScissorsIcon,
  ShieldCheckIcon,
  Trash2Icon,
  Undo2Icon,
  WandSparklesIcon,
  XIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button, buttonVariants } from '@/components/ui/button';
import { WaveformPlayer } from '@/components/waveform-player';
import { LanguagePicker } from '@/features/clone/language-picker';
import { EngineLanguagePicker } from '@/features/clone/engine-language-picker';
import { apiFetch, describeError } from '@/lib/api/client';
import {
  getPlaybackSeekId,
  requestPlaybackRange,
} from '@/lib/audio/playback-clock';
import {
  translationTargetCode,
} from '@/lib/translation-targets';
import { cn } from '@/lib/utils';
import {
  translateDub,
  cancelDub,
  deleteDubSegment,
  deleteDubSegments,
  editDubCueText,
  editDubSegment,
  editDubSegments,
  insertDubSegment,
  mergeDubSegment,
  redoDubEdit,
  resumeDub,
  discardDubRecovery,
  dismissDubError,
  applyDubTranslationRows,
  nextDubSpeakerId,
  setDubSegmentsSpeaker,
  dubSession,
  switchDubEditingLanguage,
  undoDubEdit,
  cleanupDubSegments,
  mirrorDubSourceDelivery,
  keepDubSourceText,
  restoreDubSegments,
  skipFailedDubTranslations,
} from './dub-session';

export interface DubTranscriptProps {
  actions: ReactNode;
  actionsInSetup: boolean;
  activeTranslationProgress: { ready: number; total: number; };
  batchTargets: MultiLanguageTarget[];
  batchTranslationBlock: string | undefined;
  busy: boolean;
  canRestoreOriginal: boolean;
  canSeekTrack: (track: string) => boolean;
  cancelling: boolean;
  capturePreviewPosition: (stopAudition?: boolean) => void;
  checkpoint: { stage: CheckpointStage; id: string; } | null;
  clearAuditions: () => void;
  code: string | undefined;
  compact: boolean;
  cueRangeForTrack: (track: string, cue: (DubSegment[])[number] | undefined) => CueBounds | undefined;
  cursors: RefObject<Map<string, number>>;
  demoDismissed: boolean;
  editHistory: { undoDepth: number; redoDepth: number; };
  editingSegmentId: string | null;
  errorMessage: string | null | undefined;
  executeGeneration: (regenOnly?: string[]) => Promise<void>;
  expandedSegmentId: string | null;
  failedSpeechRow: number;
  failedSpeechSegmentId: unknown;
  failedTranslationCount: number;
  find: { query: string; activeRange: (id: string, field: TextMatch['field']) => { activeStart: number; activeEnd: number; } | { activeStart: undefined; activeEnd: undefined; }; holdsActive: (id: string, field: TextMatch['field']) => boolean; bar: { query: string; replacement: string; matchIndex: number; matchCount: number; canReplace: boolean; canReplaceAll: boolean; onQuery: (value: string) => void; onReplacement: Dispatch<SetStateAction<string>>; onPrev: () => void; onNext: () => void; onReplace: () => void; onReplaceAll: () => void; }; };
  generateTargets: (regenOnly?: string[]) => void;
  generationReview: { options: DubGenerationOptions; segments?: DubSegment[] | undefined; effectiveTts?: string | undefined; } | null;
  glossaryLabel: string;
  glossaryOpen: boolean;
  guide: { completed: boolean[]; textReady: boolean; voiceReady: boolean; scriptReady: boolean; audioReady: boolean; allComplete: boolean; next: number; nextStep: DubGuideStep; running: boolean; };
  hasMonitor: boolean;
  input: RefObject<HTMLInputElement | null>;
  inspector: ReactNode;
  installedAsrModel: CatalogueModel | undefined;
  issueSeverities: Map<string, "error" | "warning">;
  job: string;
  landing: boolean;
  livePreview: { liveSegmentId: string | null; onEdit: (segment: DubSegment, text: string) => void; onToggle: (segment: DubSegment) => void; stop: () => void; };
  livePreviewEnabled: boolean;
  localSource: { name: string; size: number; url?: string | undefined; } | null;
  mainScroll: RefObject<HTMLDivElement | null>;
  mainScrollContent: RefObject<HTMLDivElement | null>;
  narrationPending: boolean;
  openCueOptions: (id: string) => void;
  pasteTranslationOpen: boolean;
  pendingCueRange: RefObject<{ cueId: string; track: string; seekId: number; } | null>;
  playbackSource: string;
  preview: string;
  previewDubSegment: (segment: (DubSegment[])[number]) => Promise<void>;
  previewPlayer: RefObject<HTMLMediaElement | null>;
  previewTracks: string[];
  previewingSegmentId: string | null;
  profiles: UseQueryResult<Profile[]>;
  provider: TranslationEngine | undefined;
  qcRunning: boolean;
  readinessMessage: string | undefined;
  readySpeechIds: Set<string>;
  recoverWithInstalledAsr: () => Promise<void>;
  recoveringAsr: boolean;
  regenerationBlock: string | undefined;
  retryTranslationReady: boolean;
  reviewOptions: DubGenerationOptions | null | undefined;
  sampleDownloadAbort: RefObject<AbortController | null>;
  seekToSegment: (segment: (DubSegment[])[number]) => void;
  segmentList: RefObject<HTMLDivElement | null>;
  segmentPreview: { jobId: string; id: string; url: string; } | null;
  segmentScrollMargin: number;
  segmentVirtualizer: ReactVirtualizer<HTMLDivElement, Element>;
  selectTranscriptSegment: (id: string, seek?: boolean) => void;
  selectedSegmentId: string | null;
  selectedSegmentIds: Set<string>;
  session: DubSession;
  setClipCue: Dispatch<SetStateAction<{ job: string; language: string; id: string; } | undefined>>;
  setDemoDismissed: Dispatch<SetStateAction<boolean>>;
  setDismissedCheckpoints: Dispatch<SetStateAction<Set<string>>>;
  setEditingSegmentId: Dispatch<SetStateAction<string | null>>;
  setExpandedSegmentId: Dispatch<SetStateAction<string | null>>;
  setGenerationReview: Dispatch<SetStateAction<{ options: DubGenerationOptions; segments?: DubSegment[] | undefined; effectiveTts?: string | undefined; } | null>>;
  setGlossaryCount: Dispatch<SetStateAction<number>>;
  setGlossaryOpen: Dispatch<SetStateAction<boolean>>;
  setLivePreviewEnabled: Dispatch<SetStateAction<boolean>>;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  setPreview: (track: string) => void;
  setSegmentPreview: Dispatch<SetStateAction<{ jobId: string; id: string; url: string; } | null>>;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  setSelectedSegmentIds: Dispatch<SetStateAction<Set<string>>>;
  source: string;
  sourcePanel: ReactNode;
  speakers: string[];
  splitAtCursor: (id: string, text: string) => void;
  stage: string;
  startUpload: (file: File, subtitles?: File, profileId?: string, options?: DubInputOptions) => false | Promise<boolean>;
  target: string;
  translateTargets: (forceAgent?: boolean) => Promise<void>;
  translationReady: boolean;
  ttsBlocker: "engine" | "loading" | null;
  verificationPublication: string | undefined;
  verifyDub: () => Promise<void>;
  workflow: ReactNode;
}

export function DubTranscript({
  actions,
  actionsInSetup,
  activeTranslationProgress,
  batchTargets,
  batchTranslationBlock,
  busy,
  canRestoreOriginal,
  canSeekTrack,
  cancelling,
  capturePreviewPosition,
  checkpoint,
  clearAuditions,
  code,
  compact,
  cueRangeForTrack,
  cursors,
  demoDismissed,
  editHistory,
  editingSegmentId,
  errorMessage,
  executeGeneration,
  expandedSegmentId,
  failedSpeechRow,
  failedSpeechSegmentId,
  failedTranslationCount,
  find,
  generateTargets,
  generationReview,
  glossaryLabel,
  glossaryOpen,
  guide,
  hasMonitor,
  input,
  inspector,
  installedAsrModel,
  issueSeverities,
  landing,
  livePreview,
  livePreviewEnabled,
  localSource,
  mainScroll,
  mainScrollContent,
  narrationPending,
  openCueOptions,
  pasteTranslationOpen,
  pendingCueRange,
  playbackSource,
  preview,
  previewDubSegment,
  previewPlayer,
  previewTracks,
  previewingSegmentId,
  profiles,
  provider,
  qcRunning,
  readinessMessage,
  readySpeechIds,
  recoverWithInstalledAsr,
  recoveringAsr,
  regenerationBlock,
  retryTranslationReady,
  reviewOptions,
  sampleDownloadAbort,
  seekToSegment,
  segmentList,
  segmentPreview,
  segmentScrollMargin,
  segmentVirtualizer,
  selectTranscriptSegment,
  selectedSegmentId,
  selectedSegmentIds,
  session,
  setClipCue,
  setDemoDismissed,
  setDismissedCheckpoints,
  setEditingSegmentId,
  setExpandedSegmentId,
  setGenerationReview,
  setGlossaryCount,
  setGlossaryOpen,
  setLivePreviewEnabled,
  setPasteTranslationOpen,
  setPreview,
  setSegmentPreview,
  setSelectedSegmentId,
  setSelectedSegmentIds,
  source,
  sourcePanel,
  speakers,
  splitAtCursor,
  startUpload,
  target,
  translateTargets,
  translationReady,
  ttsBlocker,
  verificationPublication,
  verifyDub,
  workflow,
}: DubTranscriptProps) {
  const { t } = useTranslation();
  return (
    <section
      className="@container/script dub-script-pane flex min-w-0 min-h-0 flex-1 flex-col"
      aria-label={t('dub.transcript')}
    >
      {/* The guide and its next-step panels scroll inside one band
      that shrinks first, so a short window keeps the timeline and transcript. */}
      <div
        data-slot="dub-flow-panels"
        className="max-h-[45%] min-h-0 shrink overflow-y-auto"
      >
        {segmentPreview && segmentPreview.jobId === session.jobId && (
          <section className="space-y-2 studio-panel p-3">
            <div className="flex items-center gap-2 text-xs font-medium">
              <HeadphonesIcon className="size-3.5 text-primary" />
              <span className="mr-auto">{t('dub.live_preview')}</span>
              <Button
                size="icon-xs"
                variant="ghost"
                aria-label={t('common.close')}
                onClick={() => setSegmentPreview(null)}
              >
                <XIcon />
              </Button>
            </div>
            <WaveformPlayer
              key={segmentPreview.url}
              src={segmentPreview.url}
              source="dub-segment-preview"
              autoPlay
              compact
            />
          </section>
        )}
        {!hasMonitor && workflow}
      </div>
      <DubGenerationReview
        open={Boolean(reviewOptions)}
        session={session}
        targets={
          reviewOptions?.regenOnly?.length
            ? [{ lang: target, code: code || '' }]
            : batchTargets
        }
        options={reviewOptions || {}}
        readinessMessage={
          readinessMessage ??
          (reviewOptions?.regenOnly?.length ? undefined : batchTranslationBlock)
        }
        onClose={() => setGenerationReview(null)}
        onFix={(id) => {
          setGenerationReview(null);
          openCueOptions(id);
        }}
        onConfirm={() => {
          setGenerationReview(null);
          if (reviewOptions && (!generationReview?.segments || generationReview.segments === dubSession.state.segments))
            void executeGeneration(reviewOptions.regenOnly);
        }}
      />

      {session.segments.length > 0 && (
        <div
          data-slot="dub-transcript-toolbar"
          className="grid min-h-10 w-full min-w-0 shrink-0 grid-cols-[auto_minmax(0,1fr)] items-center border-b border-border/60 px-3 py-1"
          style={{ backgroundColor: 'var(--background)' }}
        >
          <div className="col-start-1 row-start-1 flex min-w-0 items-center gap-1.5">
            <h2 className="shrink-0 text-sm font-semibold">{t('dub.transcript')}</h2>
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
              <span className="hidden @min-[47rem]/script:inline">
                {t('dub.live_preview')}
              </span>
            </Button>
          </div>
          <div className="contents">
            {batchTargets.length > 1 && (
              <div className="col-span-full row-start-2 flex min-w-0 items-center gap-2 py-1">
                <span className="hidden text-xs text-muted-foreground @min-[47rem]/script:inline">
                  {t('dub.target_language')}
                </span>
                <LanguagePicker
                  value={target}
                  ariaLabel={t('dub.target_language')}
                  options={batchTargets.map((item) => item.lang)}
                  disabled={busy || cancelling || Boolean(session.recovery)}
                  onValueChange={(language) => {
                    const next = batchTargets.find((item) => item.lang === language);
                    if (next) switchDubEditingLanguage(next);
                  }}
                  className="w-40 bg-muted/30 sm:w-48"
                />
                <span
                  className="shrink-0 rounded-md bg-muted/40 px-2 py-1 text-xs tabular-nums text-muted-foreground"
                  title={`${activeTranslationProgress.ready}/${activeTranslationProgress.total}`}
                >
                  {activeTranslationProgress.ready}/{activeTranslationProgress.total}
                </span>
              </div>
            )}
          </div>
          <div className="col-start-2 row-start-1 flex min-w-0 items-center gap-1 overflow-x-auto ps-2 [scrollbar-width:thin] [&>button:first-child]:ms-auto">
            <Button
              size="sm"
              variant="ghost"
              aria-label={t('projects.all')}
              title={t('projects.all')}
              aria-pressed={selectedSegmentIds.size === session.segments.length}
              onClick={() =>
                setSelectedSegmentIds((current) =>
                  current.size === session.segments.length
                    ? new Set()
                    : new Set(session.segments.map((segment) => segment.id)),
                )
              }
            >
              <CheckCheckIcon />
              {t('projects.all')}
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
              <span className="hidden @min-[55rem]/script:inline">
                {t('segmentEditing.undo')}
              </span>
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
              <span className="hidden @min-[55rem]/script:inline">
                {t('segmentEditing.redo')}
              </span>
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
                            const valid = new Set(
                              dubSession.state.segments.map((item) => item.id),
                            );
                            setSelectedSegmentIds(
                              (current) =>
                                new Set([...current].filter((id) => valid.has(id))),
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
                disabled={qcRunning || busy || narrationPending || Boolean(session.recovery) || !verificationPublication}
                aria-busy={qcRunning}
                onClick={() => void verifyDub()}
              >
                {qcRunning ? (
                  <LoaderCircleIcon className="animate-spin" />
                ) : (
                  <ShieldCheckIcon />
                )}
                {t('dub.verify')}
              </Button>
            )}
          </div>
          <TranscriptIssueNavigation
            segments={session.segments}
            language={code}
            selectedId={selectedSegmentId}
            disabled={busy || Boolean(session.recovery)}
            onSelect={selectTranscriptSegment}
          />
        </div>
      )}
      {session.segments.length > 0 && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-3 border-y border-border/50 bg-muted/15 px-2 py-1">
          <DubCueJump
            key={session.jobId}
            count={session.segments.length}
            selectedIndex={session.segments.findIndex(
              (segment) => segment.id === selectedSegmentId,
            )}
            onJump={(index) => selectTranscriptSegment(session.segments[index].id)}
          />
          <SegmentFindBar
            {...find.bar}
            canReplace={find.bar.canReplace && !busy && !session.recovery}
            canReplaceAll={find.bar.canReplaceAll && !busy && !session.recovery}
          />
        </div>
      )}
      <div
        ref={mainScroll}
        data-slot="dub-transcript-scroll"
        className={cn(
          // A floor for the segment list: toolbar, timeline and footer never squeeze it away.
          'studio-scrollbar min-h-24 flex-1 overflow-y-auto overscroll-contain pb-4 ps-2 pe-4 @min-[48rem]/script:ps-4 @min-[48rem]/script:pe-8',
          session.segments.length > 0 ? 'pt-3' : 'pt-5',
        )}
      >
        <div ref={mainScrollContent}>
          <DubIssuesPanel
            session={session}
            disabled={busy || Boolean(session.recovery)}
            onFocus={openCueOptions}
            onRegenerate={(id) => generateTargets([id])}
            regenerationBlocked={regenerationBlock}
            canListen={(cue) => Boolean(code && cueRangeForTrack(code, cue))}
            onListen={
              code && guide.audioReady && previewTracks.includes(code) && canSeekTrack(code)
                ? (id) => {
                    if (preview !== code) {
                      capturePreviewPosition();
                      pendingCueRange.current = {
                        cueId: id,
                        seekId: getPlaybackSeekId(playbackSource),
                        track: code,
                      };
                      setPreview(code);
                      return;
                    }
                    const bounds = cueRangeForTrack(code, session.segments.find((cue) => cue.id === id));
                    if (!bounds) return;
                    const player = previewPlayer.current;
                    if (!player?.readyState) {
                      pendingCueRange.current = {
                        cueId: id,
                        seekId: getPlaybackSeekId(playbackSource),
                        track: code,
                      };
                      return;
                    }
                    if (Number.isFinite(player.duration) && bounds.start >= player.duration) return;
                    pendingCueRange.current = null;
                    requestPlaybackRange(playbackSource, bounds.start, bounds.end, preview, source);
                  }
                : undefined
            }
            onMerge={(id, direction) => {
              // Merge previous keeps the earlier row; follow whichever row survives.
              const kept = mergeDubSegment(id, direction) ?? id;
              setExpandedSegmentId(kept);
              selectTranscriptSegment(kept);
            }}
          />
          {session.recovery && !busy && (
            <div className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-warning/20 bg-warning/5 p-3">
              <div className="mr-auto min-w-48">
                <p className="text-sm font-medium">
                  {session.asrModelMissing ? t('asr_missing.message') : t('dub.pipeline')}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {session.asrModelMissing && installedAsrModel
                    ? `${installedAsrModel.label} · ${t('asr_missing.installed')}`
                    : t(
                        session.recovery === 'transcribing'
                          ? 'dub.retry_transcription'
                          : session.recovery === 'generating'
                            ? 'dub_workflow.generating_dub'
                            : 'dub.prep_preparing',
                      )}
                </p>
              </div>
              {session.asrModelMissing ? (
                installedAsrModel ? (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={recoveringAsr}
                    onClick={() => void recoverWithInstalledAsr()}
                  >
                    {recoveringAsr && (
                      <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
                    )}
                    {t('asr_missing.use', {
                      label: installedAsrModel.label,
                    })}
                  </Button>
                ) : (
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to="/settings/models/$family"
                      params={{ family: 'asr' }}
                      className={buttonVariants({
                        variant: 'outline',
                        size: 'sm',
                      })}
                    >
                      {t('asr_missing.choose')}
                    </Link>
                    <AgentFixButton request="Restore local ASR readiness for this Dubbing job. Install and activate the best supported Faster-Whisper model through VoiceStudio's setup interfaces, preserve the prepared media, and leave transcription ready to retry." />
                  </div>
                )
              ) : (
                <Button size="sm" variant="outline" onClick={() => void resumeDub()}>
                  {t(
                    session.recovery === 'transcribing' ? 'common.retry' : 'common.resume',
                  )}
                </Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => void cancelDub()}>
                {t('common.cancel')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  discardDubRecovery();
                  requestAnimationFrame(() => input.current?.click());
                }}
              >
                {t('dub.change_file')}
              </Button>
            </div>
          )}
          {errorMessage &&
            (Number(session.event?.speech_saved) > 0 ||
              Number(session.event?.speech_reused) > 0) && (
              <p role="status" className="mb-2 text-sm text-muted-foreground">
                {t('dub.speech_checkpoint_hint')}
              </p>
            )}
          {errorMessage && (
            <PipelineFailure
              className="mb-4"
              failure={session.failure}
              fallback={errorMessage}
              onDismiss={dismissDubError}
              action={
                typeof failedSpeechSegmentId === 'string' && failedSpeechRow >= 0 ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => openCueOptions(failedSpeechSegmentId)}
                  >
                    {t('batch.seg', {
                      current: failedSpeechRow + 1,
                      total: session.segments.length,
                    })}
                  </Button>
                ) : undefined
              }
            />
          )}
          {!session.segments.length && (!session.recovery || busy) && (
            <DubEmptyState
              preparation={landing ? sourcePanel : undefined}
              session={session}
              busy={busy}
              localPreview={
                localSource?.name === session.filename &&
                ['idle', 'preparing'].includes(session.phase)
                  ? localSource.url
                  : undefined
              }
              onChangeFile={() => input.current?.click()}
              demo={
                !demoDismissed && !busy ? (
                  <DubbingDemo
                    onTry={() => input.current?.click()}
                    onEdit={async ({ path, filename }) => {
                      const current = dubSession.state;
                      const inputSnapshot = dubInputSelection.state;
                      sampleDownloadAbort.current?.abort();
                      const controller = new AbortController();
                      sampleDownloadAbort.current = controller;
                      try {
                        const response = await apiFetch(path, { signal: controller.signal });
                        const blob = await response.blob();
                        if (
                          controller.signal.aborted ||
                          dubSession.state !== current ||
                          dubInputSelection.state !== inputSnapshot
                        ) return;
                        startUpload(
                          new File([blob], filename, {
                            type: blob.type || 'video/mp4',
                          }),
                        );
                      } catch {
                        if (!controller.signal.aborted) toast.error(t('demo.dubbing_download_failed'), {
                          action: {
                            label: t('settings.audio_tools_choose_file'),
                            onClick: () => input.current?.click(),
                          },
                        });
                      } finally {
                        if (sampleDownloadAbort.current === controller)
                          sampleDownloadAbort.current = null;
                      }
                    }}
                    onDismiss={() => {
                      setDemoDismissed(true);
                      try {
                        localStorage.setItem('omnivoice.dubbingDemoDismissed', '1');
                      } catch {
                        // The demo still dismisses for this session when storage is unavailable.
                      }
                    }}
                  />
                ) : undefined
              }
            />
          )}
          <div className="w-full space-y-4">
            <div
              data-slot="dub-transcript-strip"
              className="divide-y divide-border/50 overflow-hidden rounded-lg border border-border/60 bg-muted/15 empty:hidden"
            >
              {checkpoint &&
                (checkpoint.stage !== 'done' ||
                  !guide.audioReady ||
                  session.segments.some((s) => s.fit_status?.status === 'overflows')) && (
                  <CheckpointBanner
                    stage={checkpoint.stage}
                    timingWarnings={
                      session.segments.filter(
                        (segment) => segment.fit_status?.status === 'overflows',
                      ).length
                    }
                    disabled={
                      busy ||
                      Boolean(session.recovery) ||
                      (checkpoint.stage === 'asr'
                        ? !code || !translationReady
                        : checkpoint.stage === 'translate'
                          ? !code || ttsBlocker !== null
                          : false)
                    }
                    onContinue={
                      checkpoint.stage === 'asr'
                        ? () => void translateTargets()
                        : checkpoint.stage === 'translate'
                          ? () => generateTargets()
                          : undefined
                    }
                    onDismiss={() =>
                      setDismissedCheckpoints((current) =>
                        new Set(current).add(checkpoint.id),
                      )
                    }
                  />
                )}
              {!landing && (
                <EngineNotice
                  operation="dub"
                  compact
                  className="rounded-none border-0 bg-transparent"
                />
              )}
            </div>
            {pasteTranslationOpen && code && session.segments.length > 0 && (
              <PasteTranslation
                segments={session.segments}
                disabled={busy || Boolean(session.recovery)}
                onClose={() => setPasteTranslationOpen(false)}
                onApply={(rows) => applyDubTranslationRows(code, rows)}
              />
            )}
            {glossaryOpen && code && session.jobId && session.segments.length > 0 && (
              <GlossaryPanel
                key={code}
                projectId={session.jobId}
                sourceLang={
                  dubSourceLanguage(session.sourceLanguage, session.sourceLang) || 'auto'
                }
                targetLang={code}
                segments={session.segments}
                disabled={busy || Boolean(session.recovery)}
                onCountChange={setGlossaryCount}
                onClose={() => setGlossaryOpen(false)}
              />
            )}
            {selectedSegmentIds.size > 0 && (
              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-primary/20 bg-primary/5 p-2.5">
                <span className="mr-auto flex items-center gap-2 px-1 text-sm font-medium text-primary">
                  <CheckCheckIcon className="size-4" />
                  {t('dub.selected_count', {
                    count: selectedSegmentIds.size,
                  })}
                </span>
                <Menu.Root>
                  <Menu.Trigger
                    disabled={busy || Boolean(session.recovery)}
                    className={buttonVariants({
                      variant: 'outline',
                      size: 'sm',
                    })}
                  >
                    {t('dub.set_voice')}
                    <ChevronDownIcon />
                  </Menu.Trigger>
                  <Menu.Portal>
                    <Menu.Positioner sideOffset={6} align="end" className="z-50">
                      <Menu.Popup className="max-h-72 min-w-52 overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
                        <Menu.Item
                          onClick={() =>
                            editDubSegments(selectedSegmentIds, {
                              profile_id: undefined,
                            })
                          }
                          className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                        >
                          <RotateCcwIcon className="size-4" />
                          {t('dub.clear_voice')}
                        </Menu.Item>
                        {profiles.data?.map((profile) => (
                          <Menu.Item
                            key={profile.id}
                            onClick={() =>
                              editDubSegments(selectedSegmentIds, {
                                profile_id: profile.id,
                              })
                            }
                            className="cursor-default rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                          >
                            {profile.name}
                          </Menu.Item>
                        ))}
                      </Menu.Popup>
                    </Menu.Positioner>
                  </Menu.Portal>
                </Menu.Root>
                <Menu.Root>
                  <Menu.Trigger
                    disabled={busy || Boolean(session.recovery)}
                    className={buttonVariants({
                      variant: 'outline',
                      size: 'sm',
                    })}
                  >
                    {t('dub.set_speaker')}
                    <ChevronDownIcon />
                  </Menu.Trigger>
                  <Menu.Portal>
                    <Menu.Positioner sideOffset={6} align="end" className="z-50">
                      <Menu.Popup className="max-h-72 min-w-52 overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
                        {speakers.map((speaker) => (
                          <Menu.Item
                            key={speaker}
                            onClick={() =>
                              setDubSegmentsSpeaker(selectedSegmentIds, speaker)
                            }
                            className="cursor-default rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                          >
                            {speaker}
                          </Menu.Item>
                        ))}
                        <Menu.Item
                          onClick={() =>
                            setDubSegmentsSpeaker(
                              selectedSegmentIds,
                              nextDubSpeakerId(session.segments),
                            )
                          }
                          className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                        >
                          <PlusIcon className="size-4" />
                          {t('dub.new_speaker')}
                        </Menu.Item>
                      </Menu.Popup>
                    </Menu.Positioner>
                  </Menu.Portal>
                </Menu.Root>
                <EngineLanguagePicker
                  operation="dub"
                  value={t('dub.set_lang')}
                  options={targetOptions}
                  disabled={busy || Boolean(session.recovery)}
                  onValueChange={(language) => {
                    const langCode = translationTargetCode(language);
                    if (langCode)
                      editDubSegments(selectedSegmentIds, {
                        target_lang: langCode,
                      });
                  }}
                />
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || Boolean(session.recovery)}
                  onClick={() =>
                    editDubSegments(selectedSegmentIds, {
                      target_lang: undefined,
                    })
                  }
                >
                  <RotateCcwIcon />
                  {t('dub.default_lang')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || Boolean(session.recovery)}
                  onClick={() => {
                    deleteDubSegments(selectedSegmentIds);
                    setSelectedSegmentIds(new Set());
                  }}
                >
                  <Trash2Icon />
                  {t('dub.delete_selected')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setSelectedSegmentIds(new Set())}
                >
                  <XIcon />
                  {t('dub.clear_selection')}
                </Button>
              </div>
            )}
            {session.segments.length > 0 && (
              <div
                ref={segmentList}
                className="relative w-full"
                style={{ height: segmentVirtualizer.getTotalSize() }}
              >
                {segmentVirtualizer.getVirtualItems().map((row) => {
                  const index = row.index;
                  const segment = session.segments[index];
                  if (!segment) return null;
                  const translationError = getDubTranslationError(segment, code);
                  const speechReady = readySpeechIds.has(segment.id);
                  const auditionReason = speechReady ? undefined : regenerationBlock;
                  const issueSeverity = issueSeverities.get(segment.id);
                  return (
                    <div
                      key={row.key}
                      ref={segmentVirtualizer.measureElement}
                      data-index={row.index}
                      className="absolute top-0 left-0 w-full [contain:layout_style] [will-change:transform]"
                      style={{
                        transform: `translate3d(0, ${row.start - segmentScrollMargin}px, 0)`,
                      }}
                    >
                      <article
                        data-dub-row-id={segment.id}
                        aria-current={selectedSegmentId === segment.id ? 'true' : undefined}
                        onFocusCapture={() => setSelectedSegmentId(segment.id)}
                        className={cn(
                          'group/segment relative isolate grid grid-cols-[3.25rem_minmax(0,1fr)] gap-x-2 px-2 py-3.5 transition-[background-color,box-shadow] after:pointer-events-none after:absolute after:right-2 after:bottom-0 after:left-[4.25rem] after:h-px after:bg-gradient-to-r after:from-border/65 after:via-border/35 after:to-transparent after:transition-opacity hover:bg-muted/[0.12] hover:after:opacity-100 focus-within:bg-muted/[0.16] focus-within:after:from-primary/45',
                          issueSeverity === 'error' &&
                            'bg-destructive/10 shadow-[inset_3px_0_0_var(--destructive)]',
                          issueSeverity === 'warning' &&
                            'bg-warning/10 shadow-[inset_3px_0_0_var(--warning)]',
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
                              aria-controls={expandedSegmentId === segment.id ? `dub-segment-options-${index}` : undefined}
                              onClick={() => {
                                setExpandedSegmentId((current) =>
                                  current === segment.id ? null : segment.id,
                                );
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
                                {profiles.data?.find(
                                  (profile) => profile.id === segment.profile_id,
                                )?.name ||
                                  (segment.profile_id?.startsWith('auto:')
                                    ? t('clone.auto')
                                    : segment.profile_id) ||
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
                                      seconds: (segment.fit_status.overflow_s || 0).toFixed(
                                        1,
                                      ),
                                    })}
                                  >
                                    <ScissorsIcon className="size-3" />
                                    {t('segment.fit_overflows', {
                                      seconds: (segment.fit_status.overflow_s || 0).toFixed(
                                        1,
                                      ),
                                    })}
                                  </span>
                                )}
                              </div>
                            )}
                            {issueSeverity && (
                              <Button
                                size="xs"
                                variant="ghost"
                                className={
                                  issueSeverity === 'error'
                                    ? 'text-destructive'
                                    : 'text-warning'
                                }
                                onClick={() => {
                                  setExpandedSegmentId(segment.id);
                                  selectTranscriptSegment(segment.id);
                                }}
                              >
                                <AlertCircleIcon />
                                {t(
                                  issueSeverity === 'error'
                                    ? 'dub.issue_blocking'
                                    : 'dub.issue_warning',
                                )}
                              </Button>
                            )}
                            {session.narration?.enabled && segment.source_ids?.length && (
                              <span className="text-[10px] text-muted-foreground">
                                {t('dub.narration_sources', {
                                  count: segment.source_ids.length,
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
                                      previewingSegmentId === segment.id ||
                                      livePreview.liveSegmentId === segment.id
                                    }
                                    aria-pressed={livePreview.liveSegmentId === segment.id}
                                    className={cn(
                                      livePreview.liveSegmentId === segment.id &&
                                        'bg-primary/10 text-primary',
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
                                  <Menu.Positioner
                                    sideOffset={6}
                                    align="end"
                                    className="z-50"
                                  >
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
                                        onClick={() =>
                                          splitAtCursor(segment.id, segment.text)
                                        }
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
                          {segment.text_original &&
                            segment.text_original !== segment.text && (
                              <p
                                dir="auto"
                                className="mx-2.5 mt-1 text-xs leading-relaxed text-muted-foreground"
                              >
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
                                cursors.current.set(
                                  segment.id,
                                  event.currentTarget.selectionStart,
                                )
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
                                'block min-h-10 w-full rounded-lg bg-transparent px-2.5 py-1.5 text-left text-[15px] leading-6 text-foreground/90 outline-none transition-[color,background-color,box-shadow] hover:bg-background/25 hover:text-foreground focus-visible:bg-background/35 focus-visible:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60',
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
                                className={
                                  find.holdsActive(segment.id, 'text')
                                    ? undefined
                                    : 'line-clamp-2'
                                }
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
                          <div className="text-xs">
                            {!compact && expandedSegmentId === segment.id && inspector}
                          </div>
                        </div>
                      </article>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
      {compact && inspector}
      {!actionsInSetup && actions}
    </section>
  );
}
