import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { TFunction } from 'i18next';
import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { ArgosPackRequest } from './argos-packs';
import type { CatalogueModel } from '@/features/settings/model-catalogue-query';
import type { PublishedCuePlayback } from './dub-cue-playback';
import type { DubGenerationOptions } from './dub-generation-request';
import type { DubGuideStep } from './dub-project-guide';
import type { DubSegment, DubSession } from './dub-session';
import type { MultiLanguageTarget } from '@shared/utils/multiLang';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { Session } from '../longform/longform-session';
import { useDubAuditions } from './use-dub-auditions';
import { useDubVerify } from './use-dub-verify';
import { useDubWorkflowActions } from './use-dub-workflow-actions';
import { useDubFailureRecovery } from './use-dub-failure-recovery';
import { dubInputSelection, clearDubInputFiles } from './dub-input-selection';
import { resetDubSession } from './dub-session';
import { compactSourceLabel } from './dub-source-row';

export interface DubPageWorkflowInput {
  segmentPreviewAbort: RefObject<AbortController | null>;
  sampleDownloadAbort: RefObject<AbortController | null>;
  segmentPreview: { jobId: string; id: string; url: string } | null;
  session: DubSession;
  cancelling: boolean;
  localSource: { name: string; size: number; url?: string } | null;
  busy: boolean;
  setPreview: (track: string) => void;
  setLocalSource: Dispatch<SetStateAction<{ name: string; size: number; url?: string } | null>>;
  livePreview: {
    liveSegmentId: string | null;
    onEdit: (segment: DubSegment, text: string) => void;
    onToggle: (segment: DubSegment) => void;
    stop: () => void;
  };
  setSegmentPreview: Dispatch<SetStateAction<{ jobId: string; id: string; url: string } | null>>;
  setPreviewingSegmentId: Dispatch<SetStateAction<string | null>>;
  target: string;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  qcAbort: RefObject<AbortController | null>;
  setQcRunning: Dispatch<SetStateAction<boolean>>;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  setSelectedSegmentIds: Dispatch<SetStateAction<Set<string>>>;
  setExpandedSegmentId: Dispatch<SetStateAction<string | null>>;
  setEditingSegmentId: Dispatch<SetStateAction<string | null>>;
  cursors: RefObject<Map<string, number>>;
  setGenerationReview: Dispatch<
    SetStateAction<{
      options: DubGenerationOptions;
      segments?: DubSegment[];
      effectiveTts?: string;
    } | null>
  >;
  setGlossaryOpen: Dispatch<SetStateAction<boolean>>;
  setGlossaryCount: Dispatch<SetStateAction<number>>;
  setAudioOnlyPreview: Dispatch<SetStateAction<boolean>>;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  code: string | undefined;
  previewingSegmentId: string | null;
  regenerationBlock: string | undefined;
  seekToSegment: (segment: DubSegment) => void;
  t: TFunction<'translation', undefined>;
  preview: string;
  publishedMixes: PublishedCuePlayback | undefined;
  narrationPending: boolean;
  queryClient: QueryClient;
  publishedPlayback: UseQueryResult<{ mixes: PublishedCuePlayback; sourceVoices: string[] }, Error>;
  publishedPlaybackKey: readonly [
    'dub-published-playback',
    string,
    Record<string, string> | undefined,
  ];
  playbackSource: string;
  switchPreview: (next: string) => void;
  selectedTranslationAgent: RepairAgentInfo | undefined;
  batchTargets: MultiLanguageTarget[];
  provider: TranslationEngine | undefined;
  translationReady: boolean;
  llmAgentReady: boolean;
  missingArgosPacks: { source_lang: string; target_lang: string; installed: boolean }[];
  installingArgosPacks: boolean;
  setInstallingArgosPacks: Dispatch<SetStateAction<boolean>>;
  argosPackRequest: ArgosPackRequest;
  ttsBlocker: 'engine' | 'loading' | null;
  batchTranslationBlock: string | undefined;
  effectiveTts: string;
  setSidebarView: Dispatch<SetStateAction<'controls' | 'library'>>;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setGuideDestination: Dispatch<SetStateAction<DubGuideStep | null>>;
  guideDestination: DubGuideStep | null;
  voiceGuide: RefObject<HTMLDivElement | null>;
  sourceGuide: RefObject<HTMLDivElement | null>;
  languageGuide: RefObject<HTMLDivElement | null>;
  exportGuide: RefObject<HTMLDivElement | null>;
  mainScroll: RefObject<HTMLDivElement | null>;
  sidebarView: 'controls' | 'library';
  sidebarCollapsed: boolean;
  installedAsrModel: CatalogueModel | undefined;
  recoveringAsr: boolean;
  setRecoveringAsr: Dispatch<SetStateAction<boolean>>;
  longform: Session;
  setLaunchControlsCollapsed: Dispatch<SetStateAction<boolean>>;
  setNewProjectOpen: Dispatch<SetStateAction<boolean>>;
  launchControlsCollapsed: boolean;
  expandedSegmentId: string | null;
  hasMonitor: boolean;
  compact: boolean;
}

/** Verification, workflow actions, recovery and project-level derived values. */
export function useDubPageWorkflow({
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
  previewingSegmentId,
  regenerationBlock,
  seekToSegment,
  t,
  preview,
  publishedMixes,
  narrationPending,
  queryClient,
  publishedPlayback,
  publishedPlaybackKey,
  playbackSource,
  switchPreview,
  selectedTranslationAgent,
  batchTargets,
  provider,
  translationReady,
  llmAgentReady,
  missingArgosPacks,
  installingArgosPacks,
  setInstallingArgosPacks,
  argosPackRequest,
  ttsBlocker,
  batchTranslationBlock,
  effectiveTts,
  setSidebarView,
  setSidebarCollapsed,
  setGuideDestination,
  guideDestination,
  voiceGuide,
  sourceGuide,
  languageGuide,
  exportGuide,
  mainScroll,
  sidebarView,
  sidebarCollapsed,
  installedAsrModel,
  recoveringAsr,
  setRecoveringAsr,
  longform,
  setLaunchControlsCollapsed,
  setNewProjectOpen,
  launchControlsCollapsed,
  expandedSegmentId,
  hasMonitor,
  compact,
}: DubPageWorkflowInput) {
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
    hasMonitor,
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
  const actionsInSetup =
    !busy && (guide.audioReady || (hasMonitor && compact && !sidebarCollapsed));
  return {
    sourceRemovable,
    startUpload,
    clearAuditions,
    removeVideo,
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
    openExport,
    selectGuideStep,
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
    inspectorIndex,
    inspectedCue,
    actionsInSetup,
  };
}
