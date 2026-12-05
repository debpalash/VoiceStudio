import { DubProjectNavigation } from './dub-project-navigation';
import { DubSetupSidebar } from './dub-setup-sidebar';
import { DubTranscript } from './dub-transcript';
import './dub-workspace.css';
import { dubCueEditDuration } from './dub-cue-playback';
import { DubClipTakes } from './dub-clip-takes';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { DubTimeline } from './dub-timeline';
import { type CSSProperties } from 'react';
import { cn } from '@/lib/utils';
import { useDubPageModel } from './use-dub-page-model';
import { useKeptPageIdentity } from '@/components/app-shell/kept-page';
import { dubSession } from './dub-session';
import { DubMonitor } from './dub-monitor';
import { DubSourcePanelSlot } from './dub-source-panel-slot';
import { DubInspectorSlot } from './dub-inspector-slot';
import { DubWorkflowSlot } from './dub-workflow-slot';
import { DubActionsSlot } from './dub-actions-slot';

/** The open dub; Dubbing is rebuilt if this changed while you were elsewhere. */
const openDub = () => `${dubSession.state.jobId ?? ''}|${dubSession.state.project?.id ?? ''}`;

export function DubPage() {
  useKeptPageIdentity(openDub);
  const model = useDubPageModel();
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
    sidebarView,
    setSidebarView,
    setPaneChoice,
    launchControlsCollapsed,
    setLaunchControlsCollapsed,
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
    target,
    code,
    localSource,
    setLocalSource,
    setPreviewChoice,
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
    lastEngineQuality,
    demoDismissed,
    setDemoDismissed,
    sampleDownloadAbort,
    projectSetupToggle,
    switchProjectToggle,
    previewPlayer,
    previewHandoff,
    pendingCueRange,
    previewPosition,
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
    ttsBlocker,
    readinessMessage,
    llmAgentReady,
    selectedTranslationAgent,
    busy,
    livePreview,
    timelineOnsets,
    segmentVirtualizer,
    guide,
    narrationPending,
    previewTracks,
    sidebarCollapsed,
    setSidebarCollapsed,
    preview,
    canSeekTrack,
    canSeekPreview,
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
    translationReady,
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
    cancelVerification,
    clearCueSelection,
    issueSeverities,
    readySpeechIds,
    previewDubSegment,
    verificationPublication,
    verifyDub,
    translateTargets,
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
    projectListOpen,
    projectName,
    actionsInSetup,
  } = model;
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
      </WorkspaceHeader>
      <div
        className={cn(
          'flex min-h-0 flex-1 @max-[40rem]:flex-col',
          !landing && '[&>[data-collapsed=true]]:hidden',
        )}
      >
        <DubSetupSidebar
          actions={<DubActionsSlot model={model} />}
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
          sourcePanel={<DubSourcePanelSlot model={model} />}
          switchProjectToggle={switchProjectToggle}
          voiceGuide={voiceGuide}
          workflow={<DubWorkflowSlot model={model} />}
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
            {hasMonitor && <DubMonitor model={model} />}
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
              actions={<DubActionsSlot model={model} />}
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
              translateTargets={translateTargets}
              translationReady={translationReady}
              ttsBlocker={ttsBlocker}
              verificationPublication={verificationPublication}
              verifyDub={verifyDub}
              workflow={<DubWorkflowSlot model={model} />}
            />
          </div>
        </section>
      </div>
    </div>
  );
}
