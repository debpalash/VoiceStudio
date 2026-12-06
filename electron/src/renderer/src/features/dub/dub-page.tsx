import { DubProjectNavigation } from './dub-project-navigation';
import { DubSetupSidebar } from './dub-setup-sidebar';
import { DubTranscript } from './dub-transcript';
import './dub-workspace.css';
import { DubClipTakes } from './dub-clip-takes';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { type CSSProperties } from 'react';
import { useDubPageModel } from './use-dub-page-model';
import { useDubReviewKeys } from './use-dub-review-keys';
import { useKeptPageIdentity } from '@/components/app-shell/kept-page';
import { dubSession } from './dub-session';
import { DubMonitor } from './dub-monitor';
import { DubSourcePanelSlot } from './dub-source-panel-slot';
import { DubInspectorSlot } from './dub-inspector-slot';
import { DubWorkflowSlot } from './dub-workflow-slot';
import { DubScriptSlot } from './dub-script-slot';
import { DubActionsSlot, DubTranslateSlot } from './dub-actions-slot';
import { DubDock, DUB_DOCK_QUERY } from './dub-dock';
import { DubCast } from './dub-cast-panel';
import { DubReviewPanel } from './dub-review-panel';
import { DubPanelHeader } from './dub-panel-header';
import { ListChecksIcon, UsersIcon } from 'lucide-react';
import { castSpeakers } from '@shared/utils/segments';
import { useMediaQuery } from '@/hooks/use-media-query';
import { resetForOpenedProject } from './dub-project-opened';

/** The open dub; Dubbing is rebuilt if this changed while you were elsewhere. */
const openDub = () => `${dubSession.state.jobId ?? ''}|${dubSession.state.project?.id ?? ''}`;

export function DubPage() {
  useKeptPageIdentity(openDub);
  const model = useDubPageModel();
  useDubReviewKeys(model);
  const {
    t,
    session,
    queryClient,
    playbackSource,
    cancelling,
    editHistory,
    input,
    newProjectOpen,
    setNewProjectOpen,
    savingBeforeNew,
    setSavingBeforeNew,
    launchControlsCollapsed,
    setLaunchControlsCollapsed,
    languageGuide,
    voiceGuide,
    exportGuide,
    generationReview,
    setGenerationReview,
    reviewOptions,
    cursors,
    mainScroll,
    mainScrollContent,
    segmentList,
    segmentScrollMargin,
    target,
    code,
    localSource,
    segmentPreview,
    setSegmentPreview,
    previewingSegmentId,
    qcRunning,
    pasteTranslationOpen,
    setPasteTranslationOpen,
    glossaryOpen,
    setGlossaryOpen,
    clipCue,
    setClipCue,
    setGlossaryCount,
    glossaryLabel,
    recoveringAsr,
    installingArgosPacks,
    livePreviewEnabled,
    setLivePreviewEnabled,
    demoDismissed,
    setDemoDismissed,
    sampleDownloadAbort,
    projectSetupToggle,
    switchProjectToggle,
    previewPlayer,
    pendingCueRange,
    audioOnlyPreview,
    setAudioOnlyPreview,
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
    profiles,
    navigate,
    longform,
    storyOpen,
    setStoryOpen,
    storyFromDub,
    storyOccupied,
    createStoryFromDub,
    readinessMessage,
    busy,
    livePreview,
    segmentVirtualizer,
    guide,
    narrationPending,
    previewTracks,
    sidebarCollapsed,
    setSidebarCollapsed,
    preview,
    canSeekTrack,
    cueRangeForTrack,
    setPreview,
    hasMonitor,
    checkpoint,
    speakers,
    find,
    batchTargets,
    activeTranslationProgress,
    provider,
    argosPacks,
    retryTranslationReady,
    missingArgosPacks,
    batchTranslationBlock,
    regenerationBlock,
    failedTranslationCount,
    canRestoreOriginal,
    installedAsrModel,
    job,
    completeRevision,
    completePublication,
    previewAudio,
    previewMix,
    completedAudioUrl,
    splitWorkspace,
    monitorResize,
    source,
    seekToSegment,
    selectTranscriptSegment,
    openCueOptions,
    capturePreviewPosition,
    stage,
    startUpload,
    clearAuditions,
    issueSeverities,
    readySpeechIds,
    previewDubSegment,
    verificationPublication,
    verifyDub,
    installArgosLanguagePacks,
    executeGeneration,
    generateTargets,
    splitAtCursor,
    errorMessage,
    failedSpeechSegmentId,
    failedSpeechRow,
    recoverWithInstalledAsr,
    landing,
    projectLocked,
    startNewProject,
    projectName,
    actionsInSetup,
  } = model;
  const docked = useMediaQuery(DUB_DOCK_QUERY) && !landing;
  const setupPanel = (
    <DubSetupSidebar
      docked={docked}
      actions={<DubActionsSlot model={model} />}
      actionsInSetup={actionsInSetup}
      argosPacks={argosPacks}
      audioOnlyPreview={audioOnlyPreview}
      busy={busy}
      capturePreviewPosition={capturePreviewPosition}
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
      launchControlsCollapsed={launchControlsCollapsed}
      missingArgosPacks={missingArgosPacks}
      previewMix={previewMix}
      profiles={profiles}
      provider={provider}
      queryClient={queryClient}
      session={session}
      setAudioOnlyPreview={setAudioOnlyPreview}
      script={<DubScriptSlot model={model} />}
      // Docked, setup is a panel of its own and never steps aside.
      sidebarCollapsed={docked ? false : sidebarCollapsed}
      source={source}
      sourcePanel={<DubSourcePanelSlot model={model} />}
      voiceGuide={voiceGuide}
      workflow={<DubWorkflowSlot model={model} />}
    />
  );
  const transcriptPanel = (
    <DubTranscript
      actions={<DubActionsSlot model={model} />}
      translate={<DubTranslateSlot model={model} />}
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
      inspector={<DubInspectorSlot model={model} />}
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
      sourcePanel={<DubSourcePanelSlot model={model} />}
      speakers={speakers}
      splitAtCursor={splitAtCursor}
      stage={stage}
      startUpload={startUpload}
      target={target}
      verificationPublication={verificationPublication}
      verifyDub={verifyDub}
      workflow={<DubWorkflowSlot model={model} />}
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
        <DubProjectNavigation
          launchControlsCollapsed={launchControlsCollapsed}
          createStoryFromDub={createStoryFromDub}
          landing={landing}
          longform={longform}
          navigate={navigate}
          newProjectOpen={newProjectOpen}
          profiles={profiles}
          onProjectOpened={() => resetForOpenedProject(model)}
          projectLocked={projectLocked}
          projectName={projectName}
          projectSetupToggle={projectSetupToggle}
          savingBeforeNew={savingBeforeNew}
          session={session}
          setLaunchControlsCollapsed={setLaunchControlsCollapsed}
          setNewProjectOpen={setNewProjectOpen}
          setSavingBeforeNew={setSavingBeforeNew}
          setSidebarCollapsed={setSidebarCollapsed}
          setStoryOpen={setStoryOpen}
          sidebarCollapsed={sidebarCollapsed}
          setupToggle={!docked}
          startNewProject={startNewProject}
          storyFromDub={storyFromDub}
          storyOccupied={storyOccupied}
          storyOpen={storyOpen}
          switchProjectToggle={switchProjectToggle}
        />
      </WorkspaceHeader>
      {docked ? (
        <DubDock
          setup={{ content: setupPanel, visible: true }}
          cast={{
            content: (
              <section aria-label={t('dub.cast')} className="flex h-full min-h-0 flex-col">
                <DubPanelHeader icon={UsersIcon} title={t('dub.cast')} />
                <div className="studio-scrollbar min-h-0 flex-1 overflow-y-auto p-3">
                  <DubCast
                    session={session}
                    profiles={profiles.data || []}
                    locked={busy || Boolean(session.recovery)}
                    guideRef={voiceGuide}
                  />
                </div>
              </section>
            ),
            visible: castSpeakers(session.segments).length > 0,
          }}
          preview={{ content: hasMonitor && <DubMonitor model={model} />, visible: hasMonitor }}
          transcript={
            <section
              data-slot="dub-transcript"
              className="@container/editor flex min-h-0 min-w-0 flex-1 flex-col"
            >
              <div className="dub-workspace-layout" data-docked="">
                {transcriptPanel}
              </div>
            </section>
          }
          review={{
            content: (
              <section aria-label={t('dub.review_panel')} className="flex h-full min-h-0 flex-col">
                <DubPanelHeader icon={ListChecksIcon} title={t('dub.review_panel')} />
                <DubReviewPanel
                  session={session}
                  code={code}
                  selectedId={selectedSegmentId}
                  onOpen={openCueOptions}
                />
              </section>
            ),
            visible: session.segments.length > 0,
          }}
        />
      ) : (
        <div className="flex min-h-0 flex-1 @max-[40rem]:flex-col">
          {setupPanel}
          <section
            data-slot="dub-transcript"
            className="@container/editor flex min-h-0 min-w-0 flex-1 flex-col"
          >
            <div
              className="dub-workspace-layout"
              data-split={splitWorkspace || undefined}
              data-audio={(hasMonitor && previewAudio) || undefined}
              data-monitor-custom={monitorResize.custom || undefined}
              style={{ '--dub-monitor-width': monitorResize.width + 'px' } as CSSProperties}
            >
              {hasMonitor && <DubMonitor model={model} />}
              {transcriptPanel}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
