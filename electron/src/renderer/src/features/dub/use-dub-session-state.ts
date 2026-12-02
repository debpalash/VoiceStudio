import type { TFunction } from 'i18next';
import { useDubSession, useDubCancelling, useDubEditHistory } from './dub-session';
import { useQueryClient } from '@tanstack/react-query';
import { usePerformanceProfile } from '@/hooks/use-performance-profile';
import { useRef, useState, useLayoutEffect } from 'react';
import { type DubGuideStep } from './dub-project-guide';
import { type DubGenerationOptions } from './dub-generation-request';
import { useDubNarrationDisclosure } from './dub-narration-panel';
import { translationTargetCode } from '@/lib/translation-targets';
import { type RepairAgentInfo, type RepairAgentId } from '../../../../preload/index.d';
import { LIVE_PREVIEW_KEY } from './dub-workspace-helpers';
import { useReviewMode } from '@/hooks/use-review-mode';
import { useCompactViewport } from '@/components/app-shell/use-workspace-sidebar';

export interface DubSessionStateInput {
  t: TFunction<'translation', undefined>;
}

/** Page-local state, refs and session-derived basics. */
export function useDubSessionState({ t }: DubSessionStateInput) {
  const session = useDubSession();
  const queryClient = useQueryClient();
  const playbackSource = `dub-preview:${session.jobId || 'draft'}:${session.playbackDraftId || 0}`;
  const performance = usePerformanceProfile().data;
  const effectiveTts = JSON.stringify([
    performance?.effective?.tts,
    performance?.selections?.tts?.engine,
  ]);
  const cancelling = useDubCancelling();
  const editHistory = useDubEditHistory();
  const input = useRef<HTMLInputElement>(null);
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [savingBeforeNew, setSavingBeforeNew] = useState(false);
  const [sidebarView, setSidebarView] = useState<'controls' | 'library'>('controls');
  const [paneChoice, setPaneChoice] = useState<{ jobId: string | null; collapsed: boolean }>();
  const [launchControlsCollapsed, setLaunchControlsCollapsed] = useState(true);
  const [guideDestination, setGuideDestination] = useState<DubGuideStep | null>(null);
  const sourceGuide = useRef<HTMLDivElement>(null);
  const languageGuide = useRef<HTMLDivElement>(null);
  const voiceGuide = useRef<HTMLDivElement>(null);
  const exportGuide = useRef<HTMLDivElement>(null);
  const [generationReview, setGenerationReview] = useState<{
    options: DubGenerationOptions;
    segments?: typeof session.segments;
    effectiveTts?: string;
  } | null>(null);
  const reviewDraftChanged = Boolean(
    generationReview?.segments &&
    (generationReview.segments !== session.segments ||
      generationReview.effectiveTts !== effectiveTts),
  );
  const reviewOptions = reviewDraftChanged ? null : generationReview?.options;
  const narrationDisclosure = useDubNarrationDisclosure(playbackSource);
  useLayoutEffect(() => {
    if (reviewDraftChanged) setGenerationReview(null);
  }, [reviewDraftChanged]);
  const cursors = useRef(new Map<string, number>());
  const mainScroll = useRef<HTMLDivElement>(null);
  const mainScrollContent = useRef<HTMLDivElement>(null);
  const segmentList = useRef<HTMLDivElement>(null);
  const [segmentScrollMargin, setSegmentScrollMargin] = useState(0);
  const target = session.target;
  const code = translationTargetCode(target);
  // The file picked in this window: its size for the file row and a local
  // preview while the backend copy is still being prepared.
  const [localSource, setLocalSource] = useState<{
    name: string;
    size: number;
    url?: string;
  } | null>(null);
  const [previewChoice, setPreviewChoice] = useState<{ job: string | null; track: string }>();
  const [segmentPreview, setSegmentPreview] = useState<{
    jobId: string;
    id: string;
    url: string;
  } | null>(null);
  const [previewingSegmentId, setPreviewingSegmentId] = useState<string | null>(null);
  const [qcRunning, setQcRunning] = useState(false);
  const [pasteTranslationOpen, setPasteTranslationOpen] = useState(false);
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [clipCue, setClipCue] = useState<{ job: string; language: string; id: string }>();
  const [glossaryCount, setGlossaryCount] = useState(0);
  const glossaryLabel = glossaryCount
    ? t('dub.glossary_terms', { count: glossaryCount })
    : t('dub.glossary_label');
  const [recoveringAsr, setRecoveringAsr] = useState(false);
  const [installingArgosPacks, setInstallingArgosPacks] = useState(false);
  const [translationAgents, setTranslationAgents] = useState<RepairAgentInfo[]>([]);
  const [translationAgent, setTranslationAgent] = useState<RepairAgentId>('codex');
  const [translationAgentsLoading, setTranslationAgentsLoading] = useState(true);
  const [livePreviewEnabled, setLivePreviewEnabled] = useState(() => {
    try {
      return localStorage.getItem(LIVE_PREVIEW_KEY) === '1';
    } catch {
      return false;
    }
  });
  const lastEngineQuality = useRef<Exclude<typeof session.quality, 'agent'>>(
    session.quality === 'agent' ? 'fast' : session.quality,
  );
  const [incrementalResult, setIncrementalResult] = useState<{
    scope: object;
    stale: string[];
    fresh: string[];
  } | null>(null);
  const [demoDismissed, setDemoDismissed] = useState(() => {
    try {
      return localStorage.getItem('omnivoice.dubbingDemoDismissed') === '1';
    } catch {
      return false;
    }
  });
  const segmentPreviewAbort = useRef<AbortController | null>(null);
  const sampleDownloadAbort = useRef<AbortController | null>(null);
  const qcAbort = useRef<AbortController | null>(null);
  const projectSetupToggle = useRef<HTMLButtonElement>(null);
  const switchProjectToggle = useRef<HTMLButtonElement>(null);
  const previewPlayer = useRef<HTMLMediaElement>(null);
  const previewHandoff = useRef<{
    time: number;
    play: boolean;
    seekId: number;
  } | null>(null);
  const pendingCueRange = useRef<{ cueId: string; track: string; seekId: number } | null>(null);
  const auditionSource = useRef<string | null>(null);
  const previewPosition = useRef<{ source: string; url: string; time: number; play: boolean }>(
    null,
  );
  const [audioOnlyPreview, setAudioOnlyPreview] = useState(false);
  const reviewMode = useReviewMode();
  const [dismissedCheckpoints, setDismissedCheckpoints] = useState<Set<string>>(() => new Set());
  const compact = useCompactViewport();
  const [selectedSegmentId, setSelectedSegmentId] = useState<string | null>(null);
  const [selectedSegmentIds, setSelectedSegmentIds] = useState<Set<string>>(() => new Set());
  const [expandedSegmentId, setExpandedSegmentId] = useState<string | null>(null);
  const [editingSegmentId, setEditingSegmentId] = useState<string | null>(null);
  return {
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
  };
}
