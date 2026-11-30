import { DubProjectNavigation } from './dub-project-navigation';
import { DubSetupSidebar } from './dub-setup-sidebar';
import { DubTranscript } from './dub-transcript';
import { DubActionFooter } from './dub-action-footer';
import { DubCueInspector } from './dub-cue-inspector';
import { DubNarrationPanel } from './dub-narration-panel';
import './dub-workspace.css';
import { DubMonitorCue } from './dub-monitor-cue';
import { dubCueEditDuration } from './dub-cue-playback';
import { languageTagName } from '@/lib/language-variants';
import { DubMediaPreview } from './dub-media-preview';
import { DubProjectGuide } from './dub-project-guide';
import { DubGenerationReview } from './dub-generation-review';
import { DubClipTakes } from './dub-clip-takes';
import { clearDubInputFiles, dubInputSelection } from './dub-input-selection';
import { DisabledReason } from '@/components/disabled-reason';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { DubSourcePanel } from './dub-source-panel';
import { compactSourceLabel } from './dub-source-row';
import { DubTimeline } from './dub-timeline';
import { type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { FilmIcon, DownloadIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { apiPath } from '@/lib/api/client';
import { cn } from '@/lib/utils';
import {
  resetDubSession,
  switchDubEditingLanguage,
  importDubSubtitles,
  ingestDubUrl,
  isDubUrl,
} from './dub-session';
import { useDubSessionState } from './use-dub-session-state';
import { useDubPageData } from './use-dub-page-data';
import { useDubTranscriptRows } from './use-dub-transcript-rows';
import { useDubIncrementalPlan } from './use-dub-incremental-plan';
import { useDubPreviewTrack } from './use-dub-preview-track';
import { useDubBatchProgress } from './use-dub-batch-progress';
import { useDubTranslationReadiness } from './use-dub-translation-readiness';
import { useDubPreviewSource } from './use-dub-preview-source';
import { useDubTranscriptSeek } from './use-dub-transcript-seek';
import { useDubPreviewPlayback } from './use-dub-preview-playback';
import { useDubAuditions } from './use-dub-auditions';
import { useDubVerify } from './use-dub-verify';
import { useDubWorkflowActions } from './use-dub-workflow-actions';
import { useDubFailureRecovery } from './use-dub-failure-recovery';

export function DubPage() {
  const { t, i18n } = useTranslation();
  const {
    session,
    queryClient,
    playbackSource,
    performance,
    effectiveTts,
    cancelling,
    editHistory,
    input,
    newProjectOpen,
    setNewProjectOpen,
    savingBeforeNew,
    setSavingBeforeNew,
    sidebarView,
    setSidebarView,
    paneChoice,
    setPaneChoice,
    launchControlsCollapsed,
    setLaunchControlsCollapsed,
    guideDestination,
    setGuideDestination,
    sourceGuide,
    languageGuide,
    voiceGuide,
    exportGuide,
    generationReview,
    setGenerationReview,
    reviewOptions,
    narrationDisclosure,
    cursors,
    mainScroll,
    mainScrollContent,
    segmentList,
    segmentScrollMargin,
    setSegmentScrollMargin,
    target,
    code,
    localSource,
    setLocalSource,
    previewChoice,
    setPreviewChoice,
    segmentPreview,
    setSegmentPreview,
    previewingSegmentId,
    setPreviewingSegmentId,
    qcRunning,
    setQcRunning,
    pasteTranslationOpen,
    setPasteTranslationOpen,
    glossaryOpen,
    setGlossaryOpen,
    clipCue,
    setClipCue,
    setGlossaryCount,
    glossaryLabel,
    recoveringAsr,
    setRecoveringAsr,
    installingArgosPacks,
    setInstallingArgosPacks,
    translationAgents,
    setTranslationAgents,
    translationAgent,
    setTranslationAgent,
    translationAgentsLoading,
    setTranslationAgentsLoading,
    livePreviewEnabled,
    setLivePreviewEnabled,
    lastEngineQuality,
    incrementalResult,
    setIncrementalResult,
    demoDismissed,
    setDemoDismissed,
    segmentPreviewAbort,
    sampleDownloadAbort,
    qcAbort,
    projectSetupToggle,
    switchProjectToggle,
    previewPlayer,
    previewHandoff,
    pendingCueRange,
    auditionSource,
    previewPosition,
    audioOnlyPreview,
    setAudioOnlyPreview,
    reviewMode,
    dismissedCheckpoints,
    setDismissedCheckpoints,
    compact,
    selectedSegmentId,
    setSelectedSegmentId,
    selectedSegmentIds,
    setSelectedSegmentIds,
    expandedSegmentId,
    setExpandedSegmentId,
    editingSegmentId,
    setEditingSegmentId,
  } = useDubSessionState({ t });
  const {
    engines,
    llmSkills,
    modelCatalogue,
    profiles,
    navigate,
    longform,
    storyOpen,
    setStoryOpen,
    storyFromDub,
    storyOccupied,
    createStoryFromDub,
    ttsBlocker,
    readinessMessage,
    llmAgentReady,
    availableTranslationAgents,
    selectedTranslationAgent,
    busy,
  } = useDubPageData({ session, t, translationAgents, translationAgent });
  const { livePreview, timelineOnsets, segmentVirtualizer } = useDubTranscriptRows({
    livePreviewEnabled,
    code,
    ttsBlocker,
    busy,
    session,
    target,
    mainScroll,
    segmentScrollMargin,
    segmentList,
    mainScrollContent,
    setSegmentScrollMargin,
  });
  const { fingerprints, incrementalScope, incrementalPlan, guide, narrationPending } =
    useDubIncrementalPlan({ code, session, target, performance, incrementalResult });
  const {
    previewTracks,
    sidebarCollapsed,
    setSidebarCollapsed,
    preview,
    previewLanguage,
    publishedPlaybackKey,
    publishedPlayback,
    publishedMixes,
    publicationLookupUnavailable,
    canSeekTrack,
    canSeekPreview,
    playbackCuesByLang,
    cueRangeForTrack,
    editsDifferentTrack,
    canEditPreviewCue,
    setPreview,
    hasMonitor,
  } = useDubPreviewTrack({
    narrationPending,
    session,
    paneChoice,
    guide,
    compact,
    setPaneChoice,
    code,
    previewChoice,
    playbackSource,
    setPreviewChoice,
  });
  const {
    checkpoint,
    speakers,
    find,
    batchTargets,
    batchNeedsTranslation,
    batchTranslationsReady,
    activeTranslationProgress,
  } = useDubBatchProgress({
    session,
    reviewMode,
    dismissedCheckpoints,
    segmentVirtualizer,
    code,
    setSelectedSegmentId,
    target,
    setTranslationAgentsLoading,
    setTranslationAgents,
    setTranslationAgent,
    lastEngineQuality,
  });
  const {
    provider,
    argosPackRequest,
    argosPacks,
    retryTranslationReady,
    missingArgosPacks,
    translationReady,
    translationBlock,
    batchTranslationBlock,
    regenerationBlock,
    nextStepBlock,
    failedTranslationCount,
    canRestoreOriginal,
    installedAsrModel,
    diarisationReady,
  } = useDubTranslationReadiness({
    engines,
    batchTargets,
    session,
    batchNeedsTranslation,
    code,
    t,
    batchTranslationsReady,
    readinessMessage,
    guide,
    modelCatalogue,
  });
  const {
    job,
    completeRevision,
    previewPublication,
    completePublication,
    previewAudio,
    previewMix,
    completedAudioUrl,
    splitWorkspace,
    monitorResize,
    source,
  } = useDubPreviewSource({
    session,
    preview,
    code,
    publishedMixes,
    audioOnlyPreview,
    hasMonitor,
    i18n,
  });
  const { previewBounds, seekToSegment, selectTranscriptSegment, openCueOptions } =
    useDubTranscriptSeek({
      session,
      playbackCuesByLang,
      preview,
      hasMonitor,
      canSeekPreview,
      cueRangeForTrack,
      playbackSource,
      source,
      setSelectedSegmentId,
      segmentVirtualizer,
      setExpandedSegmentId,
    });
  const { capturePreviewPosition, switchPreview, restorePreviewPosition, stage, progressPercent } =
    useDubPreviewPlayback({
      previewHandoff,
      pendingCueRange,
      auditionSource,
      previewPosition,
      playbackSource,
      source,
      previewPlayer,
      preview,
      setPreview,
      canSeekPreview,
      cueRangeForTrack,
      session,
      busy,
      selectedSegmentId,
      setSelectedSegmentId,
      setSelectedSegmentIds,
      code,
      fingerprints,
      target,
      setIncrementalResult,
      incrementalScope,
    });
  const {
    sourceRemovable,
    startUpload,
    clearAuditions,
    removeVideo,
    cancelVerification,
    clearCueSelection,
    issueSeverities,
    readySpeechIds,
  } = useDubAuditions({
    segmentPreviewAbort,
    sampleDownloadAbort,
    segmentPreview,
    session,
    cancelling,
    localSource,
    busy,
    setPreview,
    setLocalSource,
    livePreview,
    setSegmentPreview,
    setPreviewingSegmentId,
    target,
    setPasteTranslationOpen,
    qcAbort,
    setQcRunning,
    setSelectedSegmentId,
    setSelectedSegmentIds,
    setExpandedSegmentId,
    setEditingSegmentId,
    cursors,
    setGenerationReview,
    setGlossaryOpen,
    setGlossaryCount,
    setAudioOnlyPreview,
    guide,
    code,
  });
  const { previewDubSegment, verificationPublication, verifyDub } = useDubVerify({
    session,
    previewingSegmentId,
    regenerationBlock,
    readySpeechIds,
    segmentPreviewAbort,
    code,
    busy,
    livePreview,
    setPreviewingSegmentId,
    seekToSegment,
    t,
    setSegmentPreview,
    preview,
    publishedMixes,
    qcAbort,
    narrationPending,
    queryClient,
    publishedPlayback,
    publishedPlaybackKey,
    playbackSource,
    setQcRunning,
    switchPreview,
  });
  const {
    translateTargets,
    installArgosLanguagePacks,
    executeGeneration,
    generateTargets,
    openExport,
    selectGuideStep,
  } = useDubWorkflowActions({
    session,
    selectedTranslationAgent,
    code,
    batchTargets,
    target,
    t,
    provider,
    translationReady,
    llmAgentReady,
    missingArgosPacks,
    installingArgosPacks,
    setInstallingArgosPacks,
    argosPackRequest,
    queryClient,
    ttsBlocker,
    batchTranslationBlock,
    busy,
    setGenerationReview,
    effectiveTts,
    setSidebarView,
    setSidebarCollapsed,
    setGuideDestination,
    guideDestination,
    guide,
    voiceGuide,
    sourceGuide,
    languageGuide,
    exportGuide,
    mainScroll,
    sidebarView,
    sidebarCollapsed,
  });
  const {
    splitAtCursor,
    errorMessage,
    failedSpeechSegmentId,
    failedSpeechRow,
    recoverWithInstalledAsr,
  } = useDubFailureRecovery({
    cursors,
    busy,
    session,
    t,
    installedAsrModel,
    recoveringAsr,
    setRecoveringAsr,
    mainScroll,
  });
  const landing = !session.jobId && !session.recovery;
  const sourcePanel = (
    <div ref={sourceGuide}>
      <DubSourcePanel
        session={session}
        busy={busy}
        cancelling={cancelling}
        inputRef={input}
        localSize={localSource?.name === session.filename ? localSource.size : undefined}
        removable={sourceRemovable}
        confirmRemove={Boolean(
          session.recovery || session.segments.length > 0 || editHistory.undoDepth > 0,
        )}
        diarisationReady={modelCatalogue.isSuccess ? diarisationReady : undefined}
        onFile={startUpload}
        onUrl={(link, cookieFile, fetchSubs) => {
          if (busy || cancelling || session.recovery || !isDubUrl(link)) return;
          setPreview('original');
          void ingestDubUrl(link, cookieFile, fetchSubs);
          clearDubInputFiles();
        }}
        onSubtitles={(file, profileId, options) => {
          setPreview('original');
          return importDubSubtitles(file, profileId, options);
        }}
        onRemove={() => void removeVideo()}
      />
    </div>
  );
  const projectLocked = busy || cancelling || Boolean(session.recovery) || Boolean(longform.active);
  const startNewProject = () => {
    if (projectLocked || dubInputSelection.state.submitting || !resetDubSession()) return;
    clearDubInputFiles();
    setLocalSource(null);
    setPreview('original');
    setSidebarView('controls');
    setLaunchControlsCollapsed(true);
    setNewProjectOpen(false);
    requestAnimationFrame(() =>
      document.querySelector<HTMLButtonElement>('[data-slot="dub-choose-source"]')?.focus(),
    );
  };
  const projectListOpen =
    sidebarView === 'library' && !(landing ? launchControlsCollapsed : sidebarCollapsed);
  const projectName = session.project?.name || compactSourceLabel(session.filename);
  const inspectorIndex =
    expandedSegmentId === null
      ? -1
      : session.segments.findIndex((cue) => cue.id === expandedSegmentId);
  const inspectedCue = session.segments[inspectorIndex];
  const inspector = inspectedCue && (
    <DubCueInspector
      session={session}
      index={inspectorIndex}
      compact={compact}
      speakers={speakers}
      sourceVoices={publishedPlayback.data?.sourceVoices}
      profiles={profiles.data || []}
      disabled={busy || Boolean(session.recovery)}
      onAudition={
        !busy &&
        !session.recovery &&
        inspectedCue.text.trim() &&
        (readySpeechIds.has(inspectedCue.id) || (code && ttsBlocker === null))
          ? () => void previewDubSegment(inspectedCue)
          : undefined
      }
      previewLoading={Boolean(previewingSegmentId)}
      onClose={() => {
        setExpandedSegmentId(null);
        if (compact) {
          // A distant row can leave the virtual window while the modal holds focus.
          requestAnimationFrame(() => {
            segmentVirtualizer.scrollToIndex(inspectorIndex, {
              align: 'center',
              behavior: 'instant',
            });
            requestAnimationFrame(() =>
              document
                .getElementById(`dub-cue-trigger-${inspectorIndex}`)
                ?.focus({ preventScroll: true }),
            );
          });
        }
      }}
    />
  );
  const workflow = (
    <>
      {!landing && (
        <DubProjectGuide
          session={session}
          code={code}
          disabled={busy || Boolean(session.recovery)}
          audioBlocked={readinessMessage}
          audioActionBlocked={batchTargets.length > 1 && Boolean(readinessMessage)}
          staleIds={session.phase === 'done' ? incrementalPlan?.stale : undefined}
          onSelect={selectGuideStep}
        />
      )}
      <DubNarrationPanel
        key={playbackSource}
        onLocate={openCueOptions}
        onUseCaptions={() => {
          setSidebarView('controls');
          setSidebarCollapsed(false);
        }}
        session={session}
        code={code}
        disabled={busy || Boolean(session.recovery)}
        disclosure={narrationDisclosure}
      />
      {guide.nextStep === 'audio' &&
        code &&
        !busy &&
        !session.recovery &&
        batchTargets.length <= 1 && (
          <DubGenerationReview
            inline
            open
            session={session}
            targets={[{ lang: target, code }]}
            options={{}}
            readinessMessage={readinessMessage}
            onClose={() => {}}
            onFix={openCueOptions}
            onConfirm={() => void executeGeneration()}
          />
        )}
    </>
  );
  const actionsInSetup =
    !busy && (guide.audioReady || (hasMonitor && compact && !sidebarCollapsed));
  const actions = (busy || session.segments.length > 0) && (
    <DubActionFooter
      session={session}
      busy={busy}
      code={code}
      stage={stage}
      progressPercent={progressPercent}
      incrementalPlan={incrementalPlan}
      translationReady={translationReady}
      translationBlock={translationBlock}
      selectedTranslationAgent={selectedTranslationAgent}
      availableTranslationAgents={availableTranslationAgents}
      translationAgent={translationAgent}
      setTranslationAgent={setTranslationAgent}
      translationAgentsLoading={translationAgentsLoading}
      llmSkillsPending={llmSkills.isPending}
      llmAgentReady={llmAgentReady}
      translateTargets={translateTargets}
      generateTargets={generateTargets}
      batchTargetCount={batchTargets.length}
      ttsBlocker={ttsBlocker}
      batchTranslationBlock={batchTranslationBlock}
      batchTranslationsReady={batchTranslationsReady}
      textReady={guide.textReady}
    />
  );
  return (
    <div className="flex h-full min-h-0 flex-col">
      {clipCue && clipCue.job === session.jobId && clipCue.language === code && (
        <DubClipTakes
          job={clipCue.job}
          language={clipCue.language}
          cue={clipCue.id}
          close={() => setClipCue(undefined)}
        />
      )}
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('dubWorkspace.title')}</h1>
      </WorkspaceHeader>
      <DubProjectNavigation
        createStoryFromDub={createStoryFromDub}
        landing={landing}
        longform={longform}
        navigate={navigate}
        newProjectOpen={newProjectOpen}
        profiles={profiles}
        projectListOpen={projectListOpen}
        projectLocked={projectLocked}
        projectName={projectName}
        projectSetupToggle={projectSetupToggle}
        savingBeforeNew={savingBeforeNew}
        session={session}
        setLaunchControlsCollapsed={setLaunchControlsCollapsed}
        setNewProjectOpen={setNewProjectOpen}
        setSavingBeforeNew={setSavingBeforeNew}
        setSidebarCollapsed={setSidebarCollapsed}
        setSidebarView={setSidebarView}
        setStoryOpen={setStoryOpen}
        sidebarCollapsed={sidebarCollapsed}
        sidebarView={sidebarView}
        startNewProject={startNewProject}
        storyFromDub={storyFromDub}
        storyOccupied={storyOccupied}
        storyOpen={storyOpen}
        switchProjectToggle={switchProjectToggle}
      />
      <div
        className={cn(
          'flex min-h-0 flex-1 @max-[40rem]:flex-col',
          !landing && '[&>[data-collapsed=true]]:hidden',
        )}
      >
        <DubSetupSidebar
          actions={actions}
          actionsInSetup={actionsInSetup}
          argosPacks={argosPacks}
          audioOnlyPreview={audioOnlyPreview}
          busy={busy}
          cancelVerification={cancelVerification}
          capturePreviewPosition={capturePreviewPosition}
          clearAuditions={clearAuditions}
          clearCueSelection={clearCueSelection}
          code={code}
          completePublication={completePublication}
          completeRevision={completeRevision}
          completedAudioUrl={completedAudioUrl}
          exportGuide={exportGuide}
          guide={guide}
          hasMonitor={hasMonitor}
          input={input}
          installArgosLanguagePacks={installArgosLanguagePacks}
          installingArgosPacks={installingArgosPacks}
          job={job}
          landing={landing}
          languageGuide={languageGuide}
          lastEngineQuality={lastEngineQuality}
          launchControlsCollapsed={launchControlsCollapsed}
          llmAgentReady={llmAgentReady}
          missingArgosPacks={missingArgosPacks}
          narrationDisclosure={narrationDisclosure}
          pendingCueRange={pendingCueRange}
          playbackSource={playbackSource}
          previewHandoff={previewHandoff}
          previewMix={previewMix}
          previewPosition={previewPosition}
          profiles={profiles}
          projectSetupToggle={projectSetupToggle}
          provider={provider}
          queryClient={queryClient}
          sampleDownloadAbort={sampleDownloadAbort}
          selectedTranslationAgent={selectedTranslationAgent}
          session={session}
          setAudioOnlyPreview={setAudioOnlyPreview}
          setGenerationReview={setGenerationReview}
          setGlossaryCount={setGlossaryCount}
          setGlossaryOpen={setGlossaryOpen}
          setLaunchControlsCollapsed={setLaunchControlsCollapsed}
          setLocalSource={setLocalSource}
          setPaneChoice={setPaneChoice}
          setPasteTranslationOpen={setPasteTranslationOpen}
          setPreviewChoice={setPreviewChoice}
          setSidebarCollapsed={setSidebarCollapsed}
          setSidebarView={setSidebarView}
          sidebarCollapsed={sidebarCollapsed}
          sidebarView={sidebarView}
          source={source}
          sourcePanel={sourcePanel}
          switchProjectToggle={switchProjectToggle}
          voiceGuide={voiceGuide}
          workflow={workflow}
        />
        <section
          data-slot="dub-transcript"
          className="@container/editor flex min-h-0 min-w-0 flex-1 flex-col"
        >
          <div
            className="dub-workspace-layout"
            data-split={splitWorkspace || undefined}
            data-audio={(hasMonitor && previewAudio) || undefined}
            style={{ '--dub-monitor-width': monitorResize.width + 'px' } as CSSProperties}
          >
            {hasMonitor && (
              <section
                ref={monitorResize.host}
                data-slot="dub-monitor"
                aria-label={t('dub.preview')}
                className="relative flex min-h-0 min-w-0 shrink-0 flex-col border-b border-border/60"
              >
                <header className="flex min-h-10 items-center gap-2 border-b border-border/50 bg-card/50 px-3 py-1">
                  <h2 className="me-auto flex items-center gap-2 text-sm font-semibold">
                    <FilmIcon className="size-4 text-muted-foreground" />
                    {t('dub.preview')}
                  </h2>
                  <div
                    className="flex min-w-0 items-center gap-1 overflow-x-auto rounded-md bg-muted/40 p-0.5"
                    aria-label={t('dub.preview')}
                    role="group"
                  >
                    {(session.subtitleOnly ? previewTracks : ['original', ...previewTracks]).map(
                      (track) => (
                        <Button
                          key={track}
                          size="xs"
                          className="shrink-0"
                          variant={preview === track ? 'secondary' : 'ghost'}
                          aria-pressed={preview === track}
                          onClick={() => switchPreview(track)}
                        >
                          {track === 'original'
                            ? t('dub.original_audio')
                            : languageTagName(track, i18n.language)}
                        </Button>
                      ),
                    )}
                  </div>
                  <Button
                    size="sm"
                    disabled={busy || Boolean(session.recovery)}
                    onClick={openExport}
                  >
                    <DownloadIcon />
                    {t('dub.export')}
                  </Button>
                </header>
                <div
                  data-slot="dub-monitor-picture"
                  className={cn(
                    'relative grid min-w-0 items-center bg-black',
                    previewAudio && 'px-5 py-2',
                  )}
                >
                  <DubMediaPreview
                    key={playbackSource}
                    sourceKey={playbackSource}
                    track={preview}
                    src={source}
                    allowCueSeeks={canSeekPreview}
                    kind={previewAudio ? 'audio' : 'video'}
                    poster={apiPath(`/dub/thumb/${job}`)}
                    playerRef={previewPlayer}
                    onMetadata={restorePreviewPosition}
                    onCanPlay={restorePreviewPosition}
                    onLoadError={
                      previewPublication
                        ? () => {
                            void publishedPlayback.refetch();
                          }
                        : undefined
                    }
                    onPlaybackPosition={(media, appliedSeek) => {
                      if (!Number.isFinite(media.currentTime)) return;
                      if (appliedSeek) {
                        auditionSource.current = appliedSeek.end === undefined ? null : source;
                      } else if (media.paused || media.ended) {
                        auditionSource.current = null;
                      }
                      const handoff = previewHandoff.current;
                      if (appliedSeek && handoff && appliedSeek.id > handoff.seekId) {
                        previewHandoff.current = null;
                        if (handoff.play && !appliedSeek.play && media.paused)
                          void media.play().catch(() => {});
                      }
                      previewPosition.current = {
                        source: playbackSource,
                        url: source,
                        time: media.currentTime,
                        play: !media.paused && !media.ended,
                      };
                    }}
                  />
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-2 border-t border-border/50 bg-card/45 px-3 py-1">
                  {!(publicationLookupUnavailable && preview !== 'original') && (
                    <DubMonitorCue
                      playbackSource={playbackSource}
                      segments={session.segments}
                      playbackBounds={previewBounds}
                      publishedCues={publishedMixes?.[preview]?.cues}
                      disabled={
                        busy || Boolean(session.recovery) || !canEditPreviewCue || !canSeekPreview
                      }
                      onEdit={(id) => {
                        if (!canEditPreviewCue) return;
                        if (
                          editsDifferentTrack &&
                          previewLanguage &&
                          !switchDubEditingLanguage({ lang: previewLanguage, code: preview })
                        )
                          return;
                        selectTranscriptSegment(id, false);
                        setEditingSegmentId(id);
                      }}
                    />
                  )}
                  {sidebarCollapsed && !guide.audioReady && !busy && (
                    <DisabledReason reason={nextStepBlock}>
                      {(describedBy) => (
                        <Button
                          size="xs"
                          variant="secondary"
                          disabled={Boolean(session.recovery || nextStepBlock)}
                          aria-describedby={describedBy}
                          onClick={() => selectGuideStep(guide.nextStep)}
                        >
                          {t('dub.guide_next')} {t('dub.guide_' + guide.nextStep)}
                        </Button>
                      )}
                    </DisabledReason>
                  )}
                </div>
                {splitWorkspace && (
                  <div
                    {...monitorResize.separatorProps}
                    aria-label={t('dub.preview')}
                    className="dub-monitor-divider workspace-resize-handle absolute inset-y-0 -end-1.5 z-20 hidden w-3 cursor-col-resize touch-none outline-none"
                  />
                )}
              </section>
            )}
            {session.segments.length > 0 && (
              <div className="dub-workspace-timeline shrink-0">
                <DubTimeline
                  playbackSource={playbackSource}
                  playbackTrack={preview}
                  playbackMediaSource={source}
                  canPlay={hasMonitor && canSeekPreview}
                  canScrub={Boolean(hasMonitor && source)}
                  segments={session.segments}
                  disabled={busy || Boolean(session.recovery)}
                  mediaDuration={dubCueEditDuration(session)}
                  onsets={timelineOnsets.onsets}
                  peaks={timelineOnsets.peaks}
                  previewingId={previewingSegmentId}
                  selectedId={selectedSegmentId}
                  onSelect={selectTranscriptSegment}
                  playbackBounds={(segment) => cueRangeForTrack(preview, segment)}
                  readyIds={readySpeechIds}
                  auditionBlocked={regenerationBlock}
                  issueSeverities={issueSeverities}
                  onPreviewSegment={(segment) => void previewDubSegment(segment)}
                />
              </div>
            )}
            <DubTranscript
              actions={actions}
              actionsInSetup={actionsInSetup}
              activeTranslationProgress={activeTranslationProgress}
              batchTargets={batchTargets}
              batchTranslationBlock={batchTranslationBlock}
              busy={busy}
              canRestoreOriginal={canRestoreOriginal}
              canSeekTrack={canSeekTrack}
              cancelling={cancelling}
              capturePreviewPosition={capturePreviewPosition}
              checkpoint={checkpoint}
              clearAuditions={clearAuditions}
              code={code}
              compact={compact}
              cueRangeForTrack={cueRangeForTrack}
              cursors={cursors}
              demoDismissed={demoDismissed}
              editHistory={editHistory}
              editingSegmentId={editingSegmentId}
              errorMessage={errorMessage}
              executeGeneration={executeGeneration}
              expandedSegmentId={expandedSegmentId}
              failedSpeechRow={failedSpeechRow}
              failedSpeechSegmentId={failedSpeechSegmentId}
              failedTranslationCount={failedTranslationCount}
              find={find}
              generateTargets={generateTargets}
              generationReview={generationReview}
              glossaryLabel={glossaryLabel}
              glossaryOpen={glossaryOpen}
              guide={guide}
              hasMonitor={hasMonitor}
              input={input}
              inspector={inspector}
              installedAsrModel={installedAsrModel}
              issueSeverities={issueSeverities}
              job={job}
              landing={landing}
              livePreview={livePreview}
              livePreviewEnabled={livePreviewEnabled}
              localSource={localSource}
              mainScroll={mainScroll}
              mainScrollContent={mainScrollContent}
              narrationPending={narrationPending}
              openCueOptions={openCueOptions}
              pasteTranslationOpen={pasteTranslationOpen}
              pendingCueRange={pendingCueRange}
              playbackSource={playbackSource}
              preview={preview}
              previewDubSegment={previewDubSegment}
              previewPlayer={previewPlayer}
              previewTracks={previewTracks}
              previewingSegmentId={previewingSegmentId}
              profiles={profiles}
              provider={provider}
              qcRunning={qcRunning}
              readinessMessage={readinessMessage}
              readySpeechIds={readySpeechIds}
              recoverWithInstalledAsr={recoverWithInstalledAsr}
              recoveringAsr={recoveringAsr}
              regenerationBlock={regenerationBlock}
              retryTranslationReady={retryTranslationReady}
              reviewOptions={reviewOptions}
              sampleDownloadAbort={sampleDownloadAbort}
              seekToSegment={seekToSegment}
              segmentList={segmentList}
              segmentPreview={segmentPreview}
              segmentScrollMargin={segmentScrollMargin}
              segmentVirtualizer={segmentVirtualizer}
              selectTranscriptSegment={selectTranscriptSegment}
              selectedSegmentId={selectedSegmentId}
              selectedSegmentIds={selectedSegmentIds}
              session={session}
              setClipCue={setClipCue}
              setDemoDismissed={setDemoDismissed}
              setDismissedCheckpoints={setDismissedCheckpoints}
              setEditingSegmentId={setEditingSegmentId}
              setExpandedSegmentId={setExpandedSegmentId}
              setGenerationReview={setGenerationReview}
              setGlossaryCount={setGlossaryCount}
              setGlossaryOpen={setGlossaryOpen}
              setLivePreviewEnabled={setLivePreviewEnabled}
              setPasteTranslationOpen={setPasteTranslationOpen}
              setPreview={setPreview}
              setSegmentPreview={setSegmentPreview}
              setSelectedSegmentId={setSelectedSegmentId}
              setSelectedSegmentIds={setSelectedSegmentIds}
              source={source}
              sourcePanel={sourcePanel}
              speakers={speakers}
              splitAtCursor={splitAtCursor}
              stage={stage}
              startUpload={startUpload}
              target={target}
              translateTargets={translateTargets}
              translationReady={translationReady}
              ttsBlocker={ttsBlocker}
              verificationPublication={verificationPublication}
              verifyDub={verifyDub}
              workflow={workflow}
            />
          </div>
        </section>
      </div>
    </div>
  );
}
