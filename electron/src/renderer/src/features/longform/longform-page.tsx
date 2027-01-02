import { MissingVoiceLabels } from './missing-voice-label';
import type { MediaPlayerInstance } from '@/components/media-player';
import { NarrationSettings, NarrationReview } from './narration-check';
import type { Verification } from './longform-session';
import { readTextFile } from '@shared/utils/readTextFile';
import { BookOpenTextIcon, ImportIcon, Redo2Icon, Trash2Icon, Undo2Icon } from 'lucide-react';
import { useStoryHistory } from './story-history';
import { AudioLinesIcon } from 'lucide-react';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { PipelineFailure } from '@/components/pipeline-failure';
import { importToText } from '@shared/utils/importStory';
import { cueSheetFor } from './cue-sheet';
import { saveLocalFile } from '@/lib/local-export';
import { StoryEditor } from './story-editor';
import { StorySoundtrack } from './story-soundtrack';
import { StoryCast } from './story-cast';
import { clearedScriptPatch, scriptSize } from './story-clear';
import { ConfirmDialog } from '../clone/confirm-dialog';
import { AudiobookMarkupToolbar } from './audiobook-markup-toolbar';
import { ChapterOutline } from './chapter-outline';
import { storyHasSpeech, storyVoicesReady } from './story-inputs';
import { ProjectSettings } from './project-settings';
import { ProductionSettings } from './production-settings';
import { ChapterPreviews } from './chapter-previews';
import { castVoice } from './cast-map';
import { CastSettings } from './cast-settings';
import {
  parseCastNames,
  scriptStats,
  formatRuntimeClock,
  validateScript,
} from '@shared/utils/audiobookScript';
import { BookSettings } from './book-settings';
import { SettingsSection } from './settings-section';
import { BookBasics, BookFormat } from './book-basics';
import { AudiobookResult, StoriesResultDock } from './longform-result';
import { useStoryTimeline } from './story-timeline-data';
import { placeLine } from './story-timeline-model';
import { IconAction, InfoTip } from './story-chips';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { duplicateWords } from './book-options';
import { useMemo, useRef, useState } from 'react';
import { useEngines } from '@/hooks/use-engines';
import { engineShortName, expressionCaps } from '@/lib/expression';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { SparklesIcon } from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { GeneratePanel } from './generate-panel';
import { LongformResultRecovery } from './result-recovery';
import { generateBlocker, longformReadiness } from './generate-blocker';
import { EngineNotice } from '@/components/engine-notice';
import { ValidationWarnings, type ScriptWarning } from './validation-warnings';
import { useProfiles } from '@/hooks/use-profiles';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { RenderRecovery } from './render-recovery';
import { saveExport } from '@/lib/export-history';
import {
  editLongform,
  dismissLongformError,
  renderLongform,
  getLongformResultState,
  recoverLegacyLongformResult,
  replaceLongformDraft,
  stopLongform,
  useLongformSession,
  storiesImportEpoch,
  type Mode,
} from './longform-session';
import { SaveDiagnosticsButton } from './save-diagnostics-button';
import { SAMPLE_AUDIOBOOK_SCRIPT } from '@shared/data/sampleAudiobook';
import { useTtsReadiness } from '@/hooks/use-tts-readiness';
export function LongformPage({ mode }: { mode: Mode }) {
  const { t } = useTranslation();
  const session = useLongformSession();
  const ttsOperation = mode === 'stories' ? 'longform' : 'audiobook';
  const draft = session.drafts[mode];
  const text =
    mode === 'audiobook' ? draft.script : draft.lines.map((line) => line.text).join('\n');
  const names = useMemo(() => parseCastNames(text), [text]);
  const stats = useMemo(() => scriptStats(text), [text]);
  // Stories lays lines out with their own speeds (and real durations once
  // rendered); the runtime under the script matches the timeline's length.
  const storyTiming = useStoryTimeline(draft);
  const runtimeSec = mode === 'stories' ? storyTiming.total : stats.runtimeSec;
  const voiceList = useProfiles();
  const profiles = voiceList.data ?? [];
  const voicesFailed = !voiceList.data && voiceList.isError;
  const voicesPending = !voiceList.data && voiceList.isPending;
  const voices = voicesFailed
    ? { note: t('pronunciation.voices_error'), retry: () => void voiceList.refetch() }
    : voicesPending
      ? { note: t('common.loading') }
      : undefined;
  const [importing, setImporting] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [warningsDismissed, setWarningsDismissed] = useState(false);
  const [scriptResetRequested, setScriptResetRequested] = useState(false);
  const [scriptCaret, setScriptCaret] = useState(0);
  const audiobookInput = useRef<HTMLTextAreaElement>(null);
  const locked = !!session.active || importing;
  const resetEntryCount = scriptSize(mode, draft);
  const resetIsUnavailable = locked || resetEntryCount < 1;
  const resetMessage =
    mode === 'audiobook'
      ? t('stories.clearConfirmScript')
      : t('stories.clearConfirm', { count: resetEntryCount });
  const set = (value: Parameters<typeof editLongform>[1]) => editLongform(mode, value);
  const history = useStoryHistory(draft, set, mode === 'stories' && !locked);
  const usable = mode === 'audiobook' ? draft.script.trim().length > 0 : storyHasSpeech(draft);
  const castReady = names.every(
    (name) =>
      !castVoice(draft.voiceCast, name) ||
      profiles.some((profile) => profile.id === castVoice(draft.voiceCast, name)),
  );
  const voicesReady =
    castReady &&
    (mode === 'stories'
      ? storyVoicesReady(draft, profiles)
      : profiles.some((profile) => profile.id === draft.voice));
  const { activeTts, data: engines } = useEngines();
  const ttsBlocker = longformReadiness(useTtsReadiness(ttsOperation), activeTts?.id);
  const resultPlayer = useRef<MediaPlayerInstance>(null);
  const [verification, setVerification] = useState<Verification>('off');
  // Name the engine only when it skips [emotion:] (#3422), so the warning can say so.
  const emotionIgnoredBy =
    activeTts && expressionCaps(activeTts).emotion === 'none'
      ? engineShortName(activeTts) || t('engineSidebar.tts')
      : null;
  const warnings = useMemo(
    () =>
      mode === 'audiobook'
        ? (validateScript(draft.script, {
            mappedNames: Object.keys(draft.voiceCast).filter((name) =>
              Boolean(draft.voiceCast[name]),
            ),
            profileIds: profiles.map((profile) => profile.id),
            emotionIgnoredBy,
          }) as ScriptWarning[])
        : [],
    [draft.script, draft.voiceCast, mode, profiles, emotionIgnoredBy],
  );
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const otherModeRendering = session.active !== null && session.active !== mode;
  const blocker = generateBlocker({
    mode,
    busyElsewhere: otherModeRendering,
    importing,
    tts: ttsBlocker,
    usable,
    voicesReady,
    duplicateLexicon: duplicateWords(draft.lexicon),
  });
  const resumeRender = (jobId: string) => void renderLongform(mode, jobId);
  const startRender = () => void renderLongform(mode, undefined, verification);
  // One element, rendered either pinned in the setup pane or, once that is folded away, over the editor.
  const generatePanel = (
    <div className="flex min-h-0 flex-col gap-2">
      <LongformResultRecovery
        state={getLongformResultState(mode)}
        disabled={locked}
        onRecover={() => void recoverLegacyLongformResult(mode)}
      />
      <RenderRecovery
        mode={mode}
        active={session.active !== null}
        disabled={locked || ttsBlocker !== null}
        disabledReason={
          ttsBlocker === 'cloning'
            ? t('convert.cloning_required')
            : ttsBlocker !== null
              ? t('engines.none_ready_title')
              : t('audiobook.recovery_busy')
        }
        onResume={resumeRender}
      />
      <GeneratePanel
        mode={mode}
        session={session}
        blocker={blocker}
        voices={voices}
        onGenerate={startRender}
        onStop={stopLongform}
      />
    </div>
  );
  const importFormats =
    mode === 'stories' ? '.txt,.md,.srt,.vtt,.epub,.pdf' : '.txt,.md,.epub,.pdf';
  const importFile = async (file: File) => {
    const importEpoch = storiesImportEpoch.current;
    setImporting(true);
    setLocalError(null);
    try {
      let text: string;
      if (mode === 'stories' && /\.(txt|md|srt|vtt)$/i.test(file.name))
        text = importToText(file.name, await readTextFile(file));
      else {
        const body = new FormData();
        body.set('file', file);
        const data = await apiJson<{ text: string }>('/audiobook/import', {
          method: 'POST',
          body,
        });
        text = data.text;
      }
      if (mode === 'stories' && importEpoch !== storiesImportEpoch.current) return;
      set(mode === 'audiobook' ? { script: text } : { importText: text });
    } catch (cause) {
      if (mode === 'stories' && importEpoch !== storiesImportEpoch.current) return;
      setLocalError(describeError(cause));
    } finally {
      setImporting(false);
    }
  };
  const download = async () => {
    setExporting(true);
    setLocalError(null);
    try {
      const url = apiPath('/audio/' + encodeURIComponent(draft.output));
      await saveExport(url, draft.output.split('/').pop() || 'audiobook.m4b');
    } catch (cause) {
      setLocalError(describeError(cause));
    } finally {
      setExporting(false);
    }
  };
  const downloadableCues = cueSheetFor(draft.outputChapters, draft.output, (n) =>
    t('audiobook.chapter_n', { n }),
  );
  const saveCueSheet = async () => {
    if (downloadableCues === null) return;
    setLocalError(null);
    const { body, filename } = downloadableCues;
    try {
      const textFile = new Blob([body], { type: 'text/plain;charset=utf-8' });
      await saveLocalFile(textFile, filename);
    } catch (cause) {
      setLocalError(describeError(cause));
    }
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">
          {t(mode === 'stories' ? 'nav.stories' : 'audiobook.title')}
        </h1>
        <Link
          to={mode === 'stories' ? '/audiobook' : '/stories'}
          className={cn(buttonVariants({ variant: 'ghost', size: 'sm' }), 'ms-auto')}
        >
          {mode === 'stories' ? <BookOpenTextIcon /> : <AudioLinesIcon />}
          {t(mode === 'stories' ? 'audiobook.title' : 'nav.stories')}
        </Link>
      </WorkspaceHeader>
      <div className="flex min-h-0 flex-1 @max-[40rem]:flex-col">
        <SecondarySidebar
          tabsInHeader
          title={t('dub.project_setup')}
          icon={mode === 'stories' ? AudioLinesIcon : BookOpenTextIcon}
          size="wide"
          variant="controls"
          footer={generatePanel}
          library={
            <div className="studio-scrollbar min-h-0 flex-1 overflow-y-auto p-3.5 text-[13px]">
              <ProjectSettings
                bare
                mode={mode}
                draft={draft}
                disabled={locked}
                onChange={set}
                onReplace={(draft) => replaceLongformDraft(mode, draft)}
                onBusy={setImporting}
              />
            </div>
          }
          libraryLabel={t('projects.title')}
          onCollapsedChange={setSidebarCollapsed}
          className="space-y-1"
        >
          <BookBasics
            mode={mode}
            draft={draft}
            profiles={profiles}
            disabled={locked}
            onChange={set}
          />
          {mode === 'stories' && (
            <StoryCast draft={draft} profiles={profiles} disabled={locked} onChange={set} />
          )}
          {mode === 'audiobook' && (
            <CastSettings
              names={names}
              cast={draft.voiceCast}
              profiles={profiles}
              disabled={locked}
              onChange={(voiceCast) => set({ voiceCast })}
            />
          )}
          {mode === 'audiobook' && (
            <ChapterPreviews
              draft={draft}
              disabled={locked}
              canPreview={ttsBlocker === null && voicesReady && !duplicateWords(draft.lexicon)}
              onBusy={setImporting}
            />
          )}
          <NarrationSettings
            mode={verification}
            onChange={setVerification}
            disabled={locked}
            remote={engines?.asr?.active === 'openai-compat-asr'}
          />
          {draft.output && (
            <NarrationReview
              key={draft.output}
              disabled={locked || Boolean(blocker)}
              onPreview={() => void resultPlayer.current?.pause()}
              onApply={(takes) => void renderLongform(mode, undefined, 'off', takes)}
              chapters={draft.outputChapters}
              onPlay={(seconds) => {
                const player = resultPlayer.current;
                if (!player) return;
                player.dispatchEvent(new Event('narration-review'));
                player.currentTime = seconds;
                void player.play().catch((error) => setLocalError(describeError(error)));
              }}
            />
          )}
          <SettingsSection
            title={t('exportModal.export_options')}
            meta={t('audiobook.format_' + draft.format)}
          >
            <BookFormat draft={draft} disabled={locked} onChange={set} />
            <ProductionSettings
              value={draft.overrides}
              disabled={locked}
              onChange={(overrides) => set({ overrides })}
            />
            <BookSettings
              draft={draft}
              disabled={locked}
              pronunciation={mode === 'audiobook'}
              onChange={set}
              onBusy={setImporting}
            />
          </SettingsSection>
        </SecondarySidebar>
        <section className="studio-scrollbar @container/manuscript flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto">
          {/* Grows to fill the pane but never shrinks below its content: the
              editor keeps its height and the notes below it stay in normal flow,
              so a short window scrolls the pane instead of stacking them. */}
          <div
            className={cn(
              'mx-auto flex w-full flex-[1_0_auto] flex-col gap-4 px-3 py-4 @min-[33rem]/manuscript:px-6 @min-[33rem]/manuscript:py-5',
              mode === 'stories' ? 'max-w-[112rem]' : 'max-w-6xl',
            )}
          >
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <div className="min-w-0 grow basis-32">
                <h2 className="flex items-center gap-2.5 text-base font-semibold tracking-tight">
                  <span
                    className="grid size-8 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary"
                    aria-hidden="true"
                  >
                    {mode === 'stories' ? (
                      <AudioLinesIcon className="size-4" />
                    ) : (
                      <BookOpenTextIcon className="size-4" />
                    )}
                  </span>
                  {t('clone.script')}
                  <InfoTip
                    text={t(mode === 'stories' ? 'stories.scriptSubtitle' : 'audiobook.subtitle')}
                  />
                </h2>
              </div>
              <div className="flex min-w-0 flex-wrap items-center gap-1 rounded-xl border border-border/50 bg-card/60 p-1">
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <label
                        className={cn(
                          buttonVariants({ variant: 'ghost', size: 'icon-sm' }),
                          'has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring has-[:disabled]:opacity-50',
                        )}
                      />
                    }
                  >
                    <ImportIcon />
                    <input
                      aria-label={t('audiobook.import')}
                      type="file"
                      accept={importFormats}
                      disabled={locked}
                      className="sr-only"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = '';
                        if (file) void importFile(file);
                      }}
                    />
                  </TooltipTrigger>
                  <TooltipContent surface="theme" side="top">
                    {t('audiobook.import')} ·{' '}
                    {importFormats.replaceAll('.', '').replaceAll(',', ', ').toUpperCase()}
                  </TooltipContent>
                </Tooltip>
                {mode === 'stories' && (
                  <>
                    <IconAction
                      size="icon-sm"
                      label={t('segmentEditing.undo')}
                      icon={Undo2Icon}
                      disabled={!history.canUndo}
                      onClick={history.undo}
                    />
                    <IconAction
                      size="icon-sm"
                      label={t('segmentEditing.redo')}
                      icon={Redo2Icon}
                      disabled={!history.canRedo}
                      onClick={history.redo}
                    />
                  </>
                )}
                <IconAction
                  size="icon-sm"
                  label={t('stories.clearScript')}
                  description={t('stories.clearScriptHint')}
                  icon={Trash2Icon}
                  disabled={resetIsUnavailable}
                  onClick={() => setScriptResetRequested(true)}
                />
                <ConfirmDialog
                  open={scriptResetRequested}
                  onOpenChange={(nextOpen) => setScriptResetRequested(nextOpen)}
                  title={t('stories.clearScript')}
                  description={resetMessage}
                  confirmLabel={t('stories.clearScript')}
                  onConfirm={() => set(clearedScriptPatch(mode))}
                />
                {mode === 'audiobook' && !draft.script.trim() && (
                  <Button
                    variant="secondary"
                    size="sm"
                    title={t('audiobook.load_sample_hint')}
                    disabled={locked}
                    onClick={() => set({ script: SAMPLE_AUDIOBOOK_SCRIPT })}
                  >
                    <SparklesIcon />
                    {t('audiobook.load_sample')}
                  </Button>
                )}
              </div>
            </div>
            {mode === 'audiobook' ? (
              <div className="flex min-h-64 flex-1 flex-col rounded-2xl border border-border/60 bg-card/50 transition-colors focus-within:border-primary/45">
                <AudiobookMarkupToolbar
                  textareaRef={audiobookInput}
                  text={draft.script}
                  disabled={locked}
                  setText={(script) => set({ script })}
                />
                <div className="flex min-h-64 flex-1 flex-col-reverse has-[nav]:flex-col @min-[42rem]/manuscript:has-[nav]:flex-row">
                  <ChapterOutline
                    script={draft.script}
                    caret={scriptCaret}
                    textareaRef={audiobookInput}
                    disabled={locked}
                    onJump={setScriptCaret}
                  />
                  <textarea
                    dir="auto"
                    ref={audiobookInput}
                    aria-label={t('clone.script')}
                    className="studio-scrollbar min-h-64 min-w-0 flex-1 resize-none rounded-xl bg-transparent p-4 text-base leading-8 outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/25 @min-[32rem]/manuscript:p-7"
                    value={draft.script}
                    placeholder={t('audiobook.script_placeholder')}
                    disabled={locked}
                    onSelect={(event) => setScriptCaret(event.currentTarget.selectionStart)}
                    onClick={(event) => setScriptCaret(event.currentTarget.selectionStart)}
                    onKeyUp={(event) => setScriptCaret(event.currentTarget.selectionStart)}
                    onChange={(e) => {
                      set({ script: e.target.value });
                      setScriptCaret(e.target.selectionStart);
                      if (warningsDismissed) setWarningsDismissed(false);
                    }}
                  />
                </div>
              </div>
            ) : (
              <StoryEditor
                draft={draft}
                profiles={profiles}
                disabled={locked}
                canSynthesize={ttsBlocker === null}
                onChange={set}
                onBusy={setImporting}
                onImportFile={(file) => void importFile(file)}
              />
            )}
            {draft.output && (
              <StorySoundtrack
                key={draft.output}
                draft={draft}
                mode={mode}
                timeline={storyTiming}
                disabled={locked}
                onBusy={setImporting}
              />
            )}
            <p className="px-1 text-xs text-muted-foreground tabular-nums">
              {t('audiobook.stats', {
                count: stats.chapters,
                words: stats.words,
                runtime: formatRuntimeClock(runtimeSec),
              })}
            </p>
            {!warningsDismissed && warnings.length > 0 && !session.active && (
              <ValidationWarnings
                warnings={warnings}
                onDismiss={() => setWarningsDismissed(true)}
              />
            )}
            {session.error && (
              <PipelineFailure
                failure={session.failure}
                fallback={session.error}
                action={<SaveDiagnosticsButton />}
                onDismiss={dismissLongformError}
              />
            )}
            {localError && (
              <PipelineFailure fallback={localError} onDismiss={() => setLocalError(null)} />
            )}
            <EngineNotice operation={ttsOperation} />
            {session.storageError && (
              <div role="alert" className="text-sm text-destructive">
                {t('common.error')}
                <Link to="/settings/logs" className="ml-3 underline">
                  {t('settings.logs')}
                </Link>
              </div>
            )}
            {(sidebarCollapsed || mode === 'stories') && (
              <div
                className={cn(
                  'sticky bottom-0 z-10 mt-auto shrink-0 space-y-2',
                  mode === 'stories' ? '-mx-6 -mb-5' : '-mx-3',
                )}
              >
                {mode === 'stories' && (
                  <StoriesResultDock
                    playerRef={resultPlayer}
                    draft={draft}
                    canSaveCues={downloadableCues !== null}
                    exporting={exporting}
                    onSaveCues={() => void saveCueSheet()}
                    onDownload={() => void download()}
                    onMoveLine={
                      locked
                        ? undefined
                        : (id, slot) => set({ lines: placeLine(draft.lines, id, slot) })
                    }
                    onChangeLines={locked ? undefined : (lines) => set({ lines })}
                  />
                )}
                {sidebarCollapsed && (
                  <div className="rounded-2xl border border-border/70 bg-background/75 p-3.5 shadow-lg backdrop-blur-lg">
                    {generatePanel}
                  </div>
                )}
              </div>
            )}
            {draft.output && mode === 'audiobook' && (
              <AudiobookResult
                playerRef={resultPlayer}
                draft={draft}
                canSaveCues={downloadableCues !== null}
                exporting={exporting}
                onSaveCues={() => void saveCueSheet()}
                onDownload={() => void download()}
              />
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

export function StoriesPage() {
  return (
    <MissingVoiceLabels key="stories">
      <LongformPage mode="stories" />
    </MissingVoiceLabels>
  );
}
export function AudiobookPage() {
  return (
    <MissingVoiceLabels key="audiobook">
      <LongformPage mode="audiobook" />
    </MissingVoiceLabels>
  );
}
