import { LIVE_PREVIEW_KEY } from './dub-workspace-helpers';
import { DubTranscript } from './dub-transcript';
import { useCompactViewport } from '@/components/app-shell/use-workspace-sidebar';
import { DubActionFooter, DEFAULT_TRANSLATION_AGENT_KEY } from './dub-action-footer';
import { DubCueInspector } from './dub-cue-inspector';
import { dubStageKey, dubProgressPercent } from './dub-task-status';
import { PlayInDockButton } from '@/components/now-playing-dock';
import { dubPreservesBackground } from './dub-flow-state';
import { dubListenedKey, recordDubListened } from './dub-session';
import { DubNarrationPanel, useDubNarrationDisclosure } from './dub-narration-panel';
import { dubSegmentIssues, MIN_SPOKEN_CUE_SECONDS } from './dub-issue-state';
import './dub-workspace.css';
import { usePaneResize } from '@/hooks/use-pane-resize';
import { DubMonitorCue } from './dub-monitor-cue';
import { cuePlaybackBounds, dubCueEditDuration, readPublishedCuePlayback } from './dub-cue-playback';
import { languageTagName } from '@/lib/language-variants';
import { DubMediaPreview } from './dub-media-preview';
import { dubErrorRevision } from './dub-issue-state';
import { DubProjectGuide, dubGuideState, type DubGuideStep } from './dub-project-guide';
import { DubGenerationReview } from './dub-generation-review';
import type { DubGenerationOptions } from './dub-generation-request';
import { DubClipTakes } from './dub-clip-takes';
import { segmentAuditionRequest, speechPreviewFor, speechPreviewKey } from './dub-speech-preview';
import {
  clearDubInputFiles,
  dubInputSelection,
  type DubInputOptions,
} from './dub-input-selection';
import { DubSaveProject } from './dub-save-project';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { DubProjects } from './dub-projects';
import { useVirtualizer } from '@tanstack/react-virtual';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { DisabledReason } from '@/components/disabled-reason';
import { getBridge } from '@/components/bridge';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { hasCompleteTranslation, multiLangTargets, translationProgressByCode } from '@shared/utils/multiLang';
import { castSpeakers } from '@shared/utils/segments';
import { DubExportPanel } from './dub-export-panel';
import { DubSourcePanel } from './dub-source-panel';
import { compactSourceLabel } from './dub-source-row';
import { DubTranslationPanel } from './dub-translation-panel';
import { argosPackInstall, argosPackQuery, buildArgosPackRequest } from './argos-packs';
import { DubTimeline } from './dub-timeline';
import { getDubTranslationError } from './transcript-issues';
import { isFindBarTarget, useSegmentFind } from './use-segment-find';
import { CastingBoard } from './casting-board';
import { dubCheckpoint } from './checkpoint-banner';
import { ConfirmDialog } from '../clone/confirm-dialog';
import { useDubOnsets } from './use-dub-onsets';
import { useDubLivePreview } from './use-dub-live-preview';
import { setDubFitOptions, setDubQuality, setDubProduction } from './dub-session';
import { DEFAULT_REPAIR_AGENT_KEY } from '@/lib/repair-agent-events';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { runRendererTask } from '@/lib/global-error-recovery';
import { isImeComposing } from '@/lib/ime';
import { canCreateStoryFromDub, loadDubIntoStories, storiesDraftOccupied } from './dub-to-story';
import { useLongformSession } from '../longform/longform-session';
import { useTranslation } from 'react-i18next';
import {
  ChevronDownIcon,
  Clock3Icon,
  AudioLinesIcon,
  FilmIcon,
  PlusIcon,
  SlidersHorizontalIcon,
  FolderOpenIcon,
  DownloadIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useTranslationEngines } from '@/features/settings/translation-settings';
import { usePerformanceProfile } from '@/hooks/use-performance-profile';
import { agentFitSkillsReady, useLlmSkills } from '@/features/settings/llm-skills';
import { useModelCatalogue } from '@/features/settings/model-catalogue-query';
import { useProfiles } from '@/hooks/use-profiles';
import { useReviewMode } from '@/hooks/use-review-mode';
import { useTtsReadiness } from '@/hooks/use-tts-readiness';
import { apiFetch, apiJson, apiPath, describeError, isAbortError } from '@/lib/api/client';
import { createObjectUrl, revokeObjectUrl } from '@/lib/audio/object-url';
import {
  getAppliedPlaybackSeekId,
  getPlaybackSeekId,
  publishPlaybackClock,
  requestPlaybackRange,
  requestPlaybackSeek,
  resetPlaybackClock,
} from '@/lib/audio/playback-clock';
import { beginAppActivity } from '@/lib/app-activity';
import {
  translationTargetCode,
  translationTargetLabel,
} from '@/lib/translation-targets';
import { cn } from '@/lib/utils';
import {
  useDubSession,
  useDubCancelling,
  uploadDub,
  translateDub,
  translateDubBatch,
  translateDubWithAgent,
  translateDubBatchWithAgent,
  generateDub,
  generateDubBatch,
  mergeDubSegment,
  redoDubEdit,
  resumeDub,
  removeDubSource,
  resetDubSession,
  dubSourceRemovable,
  applyDubQc,
  assignDubSpeakerProfile,
  dubSession,
  DUB_STOP_FAILED,
  DUB_AGENT_UNAVAILABLE,
  switchDubEditingLanguage,
  splitDubSegment,
  undoDubEdit,
  useDubEditHistory,
  importDubSubtitles,
  ingestDubUrl,
  isDubUrl,
  planDubIncremental,
} from './dub-session';

const sentenceEnd = /[.!?\u3002\uff01\uff1f]/;

function bestSplitPoint(text: string) {
  const middle = Math.floor(text.length / 2);
  let best = -1;
  let distance = Number.POSITIVE_INFINITY;
  for (let index = 0; index < text.length; index += 1) {
    if (!sentenceEnd.test(text[index])) continue;
    const current = Math.abs(index + 1 - middle);
    if (current < distance) {
      best = index + 1;
      distance = current;
    }
  }
  if (best > 0 && best < text.length) return best;
  for (let radius = 0; radius < text.length; radius += 1) {
    for (const index of [middle - radius, middle + radius]) {
      if (index > 0 && index < text.length && /\s/.test(text[index])) return index;
    }
  }
  return middle;
}

function fingerprintRevision(values?: Record<string, string>) {
  if (!values) return '';
  let hash = 2166136261;
  for (const [key, value] of Object.entries(values).sort(([left], [right]) =>
    left.localeCompare(right),
  )) {
    const text = `${key}:${value};`;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
  }
  return (hash >>> 0).toString(36);
}

export function DubPage() {
  const { t, i18n } = useTranslation();
  const session = useDubSession();
  const queryClient = useQueryClient();
  const playbackSource = `dub-preview:${session.jobId || 'draft'}:${session.playbackDraftId || 0}`;
  const performance = usePerformanceProfile().data;
  const effectiveTts = JSON.stringify([performance?.effective?.tts, performance?.selections?.tts?.engine]);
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
  const reviewDraftChanged = Boolean(generationReview?.segments && (
    generationReview.segments !== session.segments || generationReview.effectiveTts !== effectiveTts
  ));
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
  const previewPosition = useRef<{ source: string; url: string; time: number; play: boolean }>(null);
  const [audioOnlyPreview, setAudioOnlyPreview] = useState(false);
  const reviewMode = useReviewMode();
  const [dismissedCheckpoints, setDismissedCheckpoints] = useState<Set<string>>(() => new Set());
  const compact = useCompactViewport();
  const [selectedSegmentId, setSelectedSegmentId] = useState<string | null>(null);
  const [selectedSegmentIds, setSelectedSegmentIds] = useState<Set<string>>(() => new Set());
  const [expandedSegmentId, setExpandedSegmentId] = useState<string | null>(null);
  const [editingSegmentId, setEditingSegmentId] = useState<string | null>(null);
  const engines = useTranslationEngines();
  const llmSkills = useLlmSkills();
  const modelCatalogue = useModelCatalogue();
  const profiles = useProfiles();
  const navigate = useNavigate();
  const longform = useLongformSession();
  const [storyOpen, setStoryOpen] = useState(false);
  // A dub already knows who says what: diarisation grouped the segments and the
  // Cast strip gave each speaker a voice. Rebuilding that as a Story by hand
  // means retyping every line, so offer it once there are segments to carry.
  const storyFromDub = canCreateStoryFromDub(session);
  // Loading replaces whatever is in Stories, so ask first — but only when there
  // is something to lose.
  const storyOccupied = storiesDraftOccupied(longform.drafts.stories);
  const createStoryFromDub = () => {
    if (!profiles.isSuccess) return;
    const loaded = loadDubIntoStories(session.segments, {
      profiles: profiles.data,
      unknownSpeakerLabel: t('dubWorkspace.storySpeaker'),
    });
    // Nothing was loaded — a render started while the confirm was open, say.
    // Navigating would show the old script and look like the action worked.
    if (loaded) runRendererTask('Create Story from dub', () => navigate({ to: '/stories' }));
  };
  // The current remote Dubbing producer still prepares a local fallback
  // before dispatch, so do not promise remote-only readiness yet.
  const ttsBlocker = useTtsReadiness('dub');
  const readinessMessage = ttsBlocker
    ? t(ttsBlocker === 'engine' ? 'engines.none_ready_title' : 'capture.model_loading')
    : undefined;
  const llmAgentReady = agentFitSkillsReady(llmSkills.data);
  const availableTranslationAgents = translationAgents.filter((agent) => agent.available);
  const selectedTranslationAgent = availableTranslationAgents.find(
    (agent) => agent.id === translationAgent,
  );
  const busy = !['idle', 'editing', 'done'].includes(session.phase);
  const livePreview = useDubLivePreview({
    enabled: livePreviewEnabled && Boolean(code) && ttsBlocker === null && !busy && !session.recovery,
    language: target,
  });
  const timelineOnsets = useDubOnsets(
    session.jobId,
    !session.subtitleOnly &&
      session.segments.length > 0 &&
      ['editing', 'done'].includes(session.phase),
  );
  const segmentVirtualizer = useVirtualizer({
    count: session.segments.length,
    getScrollElement: () => mainScroll.current,
    estimateSize: () => 88,
    overscan: 12,
    getItemKey: (index) => session.segments[index]?.id ?? index,
    scrollMargin: segmentScrollMargin,
  });
  const previewBounds = (segment: (typeof session.segments)[number]) =>
    cuePlaybackBounds(playbackCuesByLang, preview, segment);
  const seekToSegment = (segment: (typeof session.segments)[number]) => {
    if (!hasMonitor || !canSeekPreview) return;
    const bounds = cueRangeForTrack(preview, segment);
    if (!bounds) return;
    requestPlaybackSeek(playbackSource, bounds.start, {
      track: preview,
      mediaSource: source,
      cue: true,
      deferClamping: true,
    });
  };
  const selectTranscriptSegment = (id: string, seek = true) => {
    const index = session.segments.findIndex((segment) => segment.id === id);
    if (index < 0) return;
    setSelectedSegmentId(id);
    if (seek) seekToSegment(session.segments[index]);
    // CSS smooth scrolling can interrupt distant jumps as virtual rows are measured.
    requestAnimationFrame(() =>
      segmentVirtualizer.scrollToIndex(index, { align: 'center', behavior: 'instant' }),
    );
  };
  const openCueOptions = (id: string) => {
    setExpandedSegmentId(id);
    selectTranscriptSegment(id);
  };
  useLayoutEffect(() => {
    const list = segmentList.current;
    const scroll = mainScroll.current;
    const content = mainScrollContent.current;
    if (!list || !scroll || !content) return;
    // Measure in the virtualizer's scroll context, not an unrelated offset parent.
    const measure = () =>
      setSegmentScrollMargin(
        list.getBoundingClientRect().top - scroll.getBoundingClientRect().top + scroll.scrollTop,
      );
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(scroll);
    // Include recovery/error notices that can move the list without resizing the scrollport.
    observer.observe(content);
    return () => observer.disconnect();
  }, [session.segments.length]);
  const fingerprints = code ? session.fingerprintsByLang?.[code] : undefined;
  const incrementalScope = useMemo(
    () => ({ code, target }),
    [
      code,
      target,
      session.jobId,
      session.phase,
      session.segments,
      fingerprints,
      session.voiceMatch,
      session.speed,
      session.steps,
      session.guidance,
      performance?.effective?.tts,
      performance?.selections?.tts?.engine,
      session.instruct,
      session.narration?.enabled,
    ],
  );
  const incrementalPlan = incrementalResult?.scope === incrementalScope ? incrementalResult : null;
  const guide = dubGuideState(
    session,
    code,
    session.phase === 'done' ? incrementalPlan?.stale : undefined,
  );
  const narrationPending = Boolean(session.narration?.enabled && !guide.completed[3]);
  const previewTracks = narrationPending ? [] : session.tracks;
  const sidebarCollapsed =
    paneChoice?.jobId === session.jobId
      ? paneChoice.collapsed
      : guide.audioReady || (compact && session.segments.length > 0 && !session.subtitleOnly);
  const setSidebarCollapsed = (collapsed: boolean) =>
    setPaneChoice({ jobId: session.jobId, collapsed });
  const defaultTrack =
    code && previewTracks.includes(code) ? code : session.subtitleOnly ? previewTracks[0] : 'original';
  const preferred = previewChoice?.job === session.jobId ? previewChoice.track : undefined;
  const preview =
    preferred &&
    (previewTracks.includes(preferred) || (!session.subtitleOnly && preferred === 'original'))
      ? preferred
      : defaultTrack || 'original';
  const previewLanguage = translationTargetLabel(preview);
  const publishedPlaybackKey = ['dub-published-playback', playbackSource, session.publishedRevisionByLang] as const;
  const publishedPlayback = useQuery({
    queryKey: publishedPlaybackKey,
    enabled: Boolean(session.jobId && (
      session.tracks.length || (!session.subtitleOnly && ['editing', 'done'].includes(session.phase))
    )),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: 1,
    queryFn: async ({ signal }) => {
      const id = encodeURIComponent(session.jobId || '');
      const result = await apiJson<{ tracks: unknown; source_voices?: unknown }>(`/dub/tracks/${id}?playback=true`, {
        signal,
        cache: 'no-store',
      });
      return {
        mixes: readPublishedCuePlayback(result.tracks),
        sourceVoices: Array.isArray(result.source_voices)
          ? result.source_voices.filter((name): name is string => typeof name === 'string')
          : [],
      };
    },
  });
  const publishedMixes = publishedPlayback.data?.mixes;
  const publicationLookupUnavailable =
    publishedPlayback.isError ||
    Boolean(session.tracks.length && publishedPlayback.isPending);
  const canSeekTrack = (track: string) => !publicationLookupUnavailable && (
    Boolean(publishedMixes?.[track]) || !Object.keys(session.cuePlaybackByLang?.[track] ?? {}).length
  );
  const canSeekPreview = preview === 'original' || canSeekTrack(preview);
  const playbackCuesByLang = useMemo(() =>
    Object.fromEntries(Object.entries(publishedMixes ?? {}).map(([track, mix]) => [track, mix.cues])),
  [publishedMixes]);
  const cueRangeForTrack = useCallback((track: string, cue: (typeof session.segments)[number] | undefined) => {
    if (!cue) return undefined;
    const published = publishedMixes?.[track];
    if (published) return Object.hasOwn(published.cues, cue.id) ? published.cues[cue.id] : undefined;
    return cuePlaybackBounds(playbackCuesByLang, track, cue);
  }, [publishedMixes, playbackCuesByLang]);
  const editsDifferentTrack = preview !== 'original' && preview !== code;
  const canEditPreviewCue = !editsDifferentTrack || Boolean(previewLanguage && !session.narration?.enabled);
  const setPreview = (track: string) => setPreviewChoice({ job: session.jobId, track });
  const hasMonitor = Boolean(
    session.jobId &&
    !['idle', 'preparing', 'importing'].includes(session.phase) &&
    (!session.subtitleOnly || previewTracks.length),
  );
  const checkpoint = dubCheckpoint(session, reviewMode, dismissedCheckpoints);
  const speakers = useMemo(() => castSpeakers(session.segments) as string[], [session.segments]);
  const scrollToSegmentRow = useCallback(
    (row: number) => segmentVirtualizer.scrollToIndex(row, { align: 'center' }),
    [segmentVirtualizer],
  );
  const find = useSegmentFind({
    segments: session.segments,
    targetCode: code,
    select: setSelectedSegmentId,
    scrollToRow: scrollToSegmentRow,
  });
  const batchTargets = multiLangTargets(
    target,
    code || '',
    session.narration?.enabled ? [] : session.multiTargets || [],
  );
  const batchNeedsTranslation = batchTargets.length > 1 ? batchTargets.filter(({ code }) =>
    (session.quality === 'agent' && !session.agentCli) || !hasCompleteTranslation(session.segments, code),
  ) : [];
  const batchTranslationsReady = batchTargets.length > 1 && batchNeedsTranslation.length === 0;
  useEffect(() => {
    const repair = getBridge()?.repair;
    if (!repair) {
      setTranslationAgentsLoading(false);
      return;
    }
    void repair
      .list()
      .then((agents) => {
        setTranslationAgents(agents);
        const available = agents.filter((agent) => agent.available);
        let remembered: RepairAgentId | null = null;
        try {
          remembered = (localStorage.getItem(DEFAULT_TRANSLATION_AGENT_KEY) ||
            localStorage.getItem(DEFAULT_REPAIR_AGENT_KEY)) as RepairAgentId | null;
        } catch {
          // Storage can be unavailable in hardened renderer contexts.
        }
        const next = available.find((agent) => agent.id === remembered) || available[0];
        if (next) setTranslationAgent(next.id);
      })
      .catch(() => setTranslationAgents([]))
      .finally(() => setTranslationAgentsLoading(false));
  }, []);
  useEffect(() => {
    if (session.quality !== 'agent') lastEngineQuality.current = session.quality;
  }, [session.quality]);
  const activeTranslationProgress = code
    ? translationProgressByCode(session.segments, [{ lang: target, code }])[code]
    : { ready: 0, total: 0 };
  const provider = engines.data?.engines.find((item) => item.id === engines.data?.active);
  const argosTargets = batchTargets.map((item) => item.code);
  const needsArgosPackCheck = Boolean(
    provider?.id === 'argos' && session.jobId && session.segments.length,
  );
  const argosPackRequest = buildArgosPackRequest(session, argosTargets);
  const argosPacks = useQuery(argosPackQuery(argosPackRequest, needsArgosPackCheck));
  // Argos normalizes language tags itself (for example cmn-Hans becomes zh).
  // Ask for the batch's exact translation scope so the reply needs no tag matching.
  const batchArgosRequest = buildArgosPackRequest(session, batchNeedsTranslation.map(({ code }) => code));
  const batchArgosPacks = useQuery(argosPackQuery(batchArgosRequest, needsArgosPackCheck));
  // Retrying one language's failed cues needs only that language's pack.
  const activeArgosPacks = useQuery(
    argosPackQuery(buildArgosPackRequest(session, code ? [code] : []), needsArgosPackCheck && Boolean(code)),
  );
  const activePackBlocked = Boolean(
    needsArgosPackCheck && code &&
      (activeArgosPacks.isPending || activeArgosPacks.isError ||
        activeArgosPacks.data?.pairs.some((pair) => !pair.installed)),
  );
  const retryTranslationReady = Boolean((provider?.ready ?? provider?.installed) && !activePackBlocked);
  const missingArgosPacks = argosPacks.data?.pairs.filter((pair) => !pair.installed) || [];
  const argosPackBlocked = Boolean(
    needsArgosPackCheck && argosTargets.length &&
      (argosPacks.isPending || argosPacks.isError || missingArgosPacks.length),
  );
  const translationReady = Boolean((provider?.ready ?? provider?.installed) && !argosPackBlocked);
  const batchPackBlocked = needsArgosPackCheck && (
    batchArgosPacks.isPending || batchArgosPacks.isError ||
    batchArgosPacks.data?.pairs.some((pair) => !pair.installed)
  );
  const translationBlock = t('disabledReason.translation_not_ready');
  const batchTranslationBlock =
    batchTargets.length > 1 && !batchTranslationsReady &&
    (!(provider?.ready ?? provider?.installed) || batchPackBlocked)
      ? translationBlock
      : undefined;
  const regenerationBlock = readinessMessage ?? (!code ? t('disabledReason.language_required') : undefined);
  const nextStepBlock = guide.nextStep === 'audio' && batchTargets.length > 1 ? regenerationBlock : undefined;
  const failedTranslationCount = code
    ? session.segments.filter((segment) => getDubTranslationError(segment, code)).length
    : 0;
  const canRestoreOriginal = session.segments.some(
    (segment) =>
      Boolean(segment.text_original && segment.text_original !== segment.text) ||
      Boolean(segment.translate_error || segment.translate_degraded || segment.translation_skipped),
  );
  const installedAsrModel = modelCatalogue.data?.models.find(
    (model) =>
      model.installed &&
      (model.repo_id.startsWith('Systran/faster-') ||
        model.repo_id === 'deepdml/faster-whisper-large-v3-turbo-ct2'),
  );
  const diarisationModel = modelCatalogue.data?.models.find((model) =>
    ['diarisation', 'diarization'].includes(model.role.toLowerCase()),
  );
  const diarisationReady = Boolean(
    diarisationModel?.installed &&
    diarisationModel.supported !== false &&
    !diarisationModel.incomplete,
  );
  const job = encodeURIComponent(session.jobId || '');
  const previewRevision = useMemo(
    () => preview === 'original'
      ? ''
      : session.publishedRevisionByLang?.[preview] || fingerprintRevision(session.fingerprintsByLang?.[preview]),
    [preview, session.fingerprintsByLang, session.publishedRevisionByLang],
  );
  const completeRevision = useMemo(
    () => code
      ? session.publishedRevisionByLang?.[code] || fingerprintRevision(session.fingerprintsByLang?.[code])
      : '',
    [code, session.fingerprintsByLang, session.publishedRevisionByLang],
  );
  const previewPublication = publishedMixes?.[preview]?.revision;
  const completePublication = code ? publishedMixes?.[code]?.revision : undefined;
  const publicationQuery = (publication: string | undefined, revision: string) =>
    publication
      ? `&publication=${encodeURIComponent(publication)}`
      : revision
        ? `&v=${encodeURIComponent(revision)}`
        : '';
  const preservePreviewBg = dubPreservesBackground(session);
  const previewBedLevel = session.exportOptions?.bedLevel ?? 100;
  const previewAudio = session.subtitleOnly || session.inputType === 'audio' || audioOnlyPreview;
  const previewMix = `&preserve_bg=${preservePreviewBg}&bed_level=${Math.max(0, Math.min(400, previewBedLevel)) / 100}`;
  const completedAudioUrl = code
    ? apiPath(
        `/dub/download-audio/${job}?lang=${encodeURIComponent(code)}${previewMix}${publicationQuery(completePublication, completeRevision)}`,
      )
    : '';
  const splitWorkspace = hasMonitor && !previewAudio && session.segments.length > 0;
  const monitorResize = usePaneResize({
    storageKey: 'voicestudio.dub.monitorWidth',
    side: i18n.dir() === 'rtl' ? 'right' : 'left',
    minimum: 320,
    initial: 520,
    initialFraction: 0.52,
    reserve: 360,
    enabled: splitWorkspace,
  });
  const source = apiPath(
    preview === 'original'
      ? `/dub/${previewAudio ? 'audio' : 'media'}/${job}`
      : `/dub/${previewAudio ? 'download-audio' : 'preview-video'}/${job}?lang=${encodeURIComponent(preview)}${previewMix}${publicationQuery(previewPublication, previewRevision)}`,
  );
  useLayoutEffect(() => {
    previewHandoff.current = null;
    pendingCueRange.current = null;
    auditionSource.current = null;
    previewPosition.current = null;
    return () => resetPlaybackClock(playbackSource);
  }, [playbackSource]);
  useLayoutEffect(() => {
    const previous = previewPosition.current;
    if (previous?.source === playbackSource && previous.url !== source && !previewHandoff.current) {
      previewHandoff.current = {
        time: previous.time,
        play: previous.play,
        seekId: getAppliedPlaybackSeekId(playbackSource),
      };
    }
  }, [playbackSource, source]);
  const capturePreviewPosition = (stopAudition = false) => {
    const player = previewPlayer.current;
    if (player && !previewHandoff.current) {
      previewHandoff.current = {
        time: Number.isFinite(player.currentTime) ? player.currentTime : 0,
        play: !player.paused && !(stopAudition && auditionSource.current === source),
        seekId: getAppliedPlaybackSeekId(playbackSource),
      };
    }
  };
  const switchPreview = (next: string) => {
    if (next === preview) return;
    if (pendingCueRange.current?.track !== next) pendingCueRange.current = null;
    capturePreviewPosition(true);
    setPreview(next);
  };
  const restorePreviewPosition = useCallback(() => {
    const player = previewPlayer.current;
    const handoff = previewHandoff.current;
    const range = pendingCueRange.current;
    if (!player) return;
    // Keep a Listen request for this track until seeking is possible.
    if (canSeekPreview || range?.track !== preview) pendingCueRange.current = null;
    const latestSeek = getPlaybackSeekId(playbackSource, preview);
    if (canSeekPreview && range?.track === preview && latestSeek <= range.seekId) {
      const bounds = cueRangeForTrack(preview, session.segments.find((cue) => cue.id === range.cueId));
      if (bounds && (!Number.isFinite(player.duration) || bounds.start < player.duration)) {
        requestPlaybackRange(playbackSource, bounds.start, bounds.end, preview, source);
        return;
      }
    }
    previewHandoff.current = null;
    if (!handoff || latestSeek > handoff.seekId) return;
    const duration = Number.isFinite(player.duration) ? player.duration : handoff.time;
    if (!player.seeking && player.currentTime === 0)
      player.currentTime = Math.max(0, Math.min(handoff.time, duration));
    publishPlaybackClock(playbackSource, player.currentTime, player.duration);
    previewPosition.current = {
      source: playbackSource,
      url: source,
      time: player.currentTime,
      play: handoff.play,
    };
    if (handoff.play) void player.play().catch(() => {});
  }, [canSeekPreview, cueRangeForTrack, playbackSource, preview, session.segments, source]);
  // Metadata/canplay may have fired while seeking was still blocked; apply the
  // retained Listen range as soon as seeking opens up.
  useEffect(() => {
    const player = previewPlayer.current;
    if (canSeekPreview && player && player.readyState >= 1 && pendingCueRange.current?.track === preview)
      restorePreviewPosition();
  }, [canSeekPreview, preview, restorePreviewPosition]);
  const stage = dubStageKey(session);
  const progressPercent = dubProgressPercent(session);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        isImeComposing(event) ||
        event.repeat ||
        !(event.ctrlKey || event.metaKey) ||
        busy ||
        session.recovery
      )
        return;
      const key = event.key.toLowerCase();
      const field = event.target;
      if (key === 'z') {
        // The find and replace inputs keep their own text undo.
        if (isFindBarTarget(field)) return;
        // Other inputs keep their own undo; only segment text shares the transcript history.
        const editing =
          field instanceof HTMLElement &&
          (field.matches('input, textarea') || field.isContentEditable);
        if (editing && !(field instanceof HTMLTextAreaElement && field.dataset.segmentId)) return;
        event.preventDefault();
        if (event.shiftKey) redoDubEdit();
        else undoDubEdit();
        return;
      }
      if (!(field instanceof HTMLTextAreaElement)) return;
      const id = field.dataset.segmentId;
      if (!id) return;
      if (key === 'd') {
        event.preventDefault();
        splitDubSegment(id, field.selectionStart);
      } else if (key === 'm') {
        event.preventDefault();
        mergeDubSegment(id, event.shiftKey ? 'prev' : 'next');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, session.recovery]);
  useEffect(() => {
    if (selectedSegmentId && !session.segments.some((segment) => segment.id === selectedSegmentId))
      setSelectedSegmentId(null);
  }, [selectedSegmentId, session.segments]);
  useEffect(() => {
    setSelectedSegmentIds(
      (current) =>
        new Set([...current].filter((id) => session.segments.some((segment) => segment.id === id))),
    );
  }, [session.segments]);
  useEffect(() => {
    if (
      session.narration?.enabled ||
      session.phase !== 'done' ||
      !code ||
      !fingerprints
    ) {
      return;
    }
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      void planDubIncremental(code, controller.signal, target)
        .then((plan) => {
          if (plan && !controller.signal.aborted)
            setIncrementalResult({ ...plan, scope: incrementalScope });
        })
        .catch((error) => {
          if (!isAbortError(error)) console.warn('Could not plan incremental dub:', error);
        });
    }, 250);
    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [
    code,
    target,
    fingerprints,
    incrementalScope,
    session.phase,
    session.segments,
    session.voiceMatch,
    session.narration?.enabled,
  ]);
  useEffect(() => () => segmentPreviewAbort.current?.abort(), []);
  useLayoutEffect(() => () => sampleDownloadAbort.current?.abort(), []);
  useEffect(() => () => revokeObjectUrl(segmentPreview?.url), [segmentPreview?.url]);

  const sourceRemovable = dubSourceRemovable(session, cancelling);
  useEffect(() => () => revokeObjectUrl(localSource?.url), [localSource]);
  const startUpload = (
    file: File,
    subtitles?: File,
    profileId?: string,
    options?: DubInputOptions,
  ) => {
    if (busy || cancelling || session.recovery) return false;
    setPreview('original');
    setLocalSource({
      name: file.name,
      size: file.size,
      url: file.size > 0 ? createObjectUrl(file) || undefined : undefined,
    });
    return uploadDub(file, subtitles, profileId, options);
  };
  const clearAuditions = useCallback(() => {
    livePreview.stop();
    segmentPreviewAbort.current?.abort();
    segmentPreviewAbort.current = null;
    setSegmentPreview(null);
    setPreviewingSegmentId(null);
  }, [livePreview.stop]);
  const auditionTarget = useRef(target);
  useLayoutEffect(() => {
    if (auditionTarget.current === target) return;
    auditionTarget.current = target;
    clearAuditions();
    setPasteTranslationOpen(false);
  }, [target, clearAuditions]);
  const removeVideo = async () => {
    if (!sourceRemovable || !(await removeDubSource())) return;
    clearAuditions();
    setPreview('original');
    setLocalSource(null);
  };

  const auditionJob = useRef(session.jobId);
  const cancelVerification = useCallback(() => {
    const controller = qcAbort.current;
    if (!controller) return;
    qcAbort.current = null;
    controller.abort();
    setQcRunning(false);
  }, []);
  useEffect(
    () => () => {
      qcAbort.current?.abort();
      qcAbort.current = null;
    },
    [],
  );
  const clearCueSelection = useCallback(() => {
    setSelectedSegmentId(null);
    setSelectedSegmentIds(new Set());
    setExpandedSegmentId(null);
    setEditingSegmentId(null);
    cursors.current.clear();
  }, []);
  useEffect(() => {
    if (auditionJob.current === session.jobId) return;
    auditionJob.current = session.jobId;
    cancelVerification();
    clearCueSelection();
    clearAuditions();
    setGenerationReview(null);
    setPasteTranslationOpen(false);
    setGlossaryOpen(false);
    setGlossaryCount(0);
    setAudioOnlyPreview(false);
  }, [session.jobId, cancelVerification, clearAuditions, clearCueSelection]);

  const segmentIssues = useMemo(() => dubSegmentIssues(session), [session]);
  const issueSeverities = useMemo(
    () => new Map(segmentIssues.map((issue) => [issue.segment.id, issue.severity])),
    [segmentIssues],
  );
  const canFitShortSpeech = Boolean(session.narration?.enabled || (session.subtitleOnly && session.autoFitOverflow));
  const readySpeechIds = useMemo(
    () =>
      new Set(
        session.segments
          .filter((segment) => segment.text.trim() &&
            ((guide.audioReady && (canFitShortSpeech || segment.end - segment.start > MIN_SPOKEN_CUE_SECONDS)) ||
              speechPreviewFor(segment, session, code)))
          .map((segment) => segment.id),
      ),
    [
      session.segments,
      session.speechPreviews,
      session.target,
      session.steps,
      session.guidance,
      session.speed,
      session.instruct,
      session.voiceMatch,
      code,
      guide.audioReady,
      canFitShortSpeech,
    ],
  );

  const previewDubSegment = async (segment: (typeof session.segments)[number]) => {
    if (!session.jobId || previewingSegmentId || !segment.text.trim()) return;
    if (regenerationBlock && !readySpeechIds.has(segment.id)) return;
    segmentPreviewAbort.current?.abort();
    const controller = new AbortController();
    const readyUrl = speechPreviewFor(segment, session, code);
    const inputs = speechPreviewKey(segment, session);
    if (busy && !readyUrl) return;
    livePreview.stop();
    // Saved takes are read back; a line without one is auditioned as before.
    const request = segmentAuditionRequest({
      jobId: session.jobId,
      segment,
      session,
      index: session.segments.findIndex((row) => row.id === segment.id),
      code,
      savedUrl: readyUrl,
      saved: readySpeechIds.has(segment.id),
    });
    const finishActivity = request.synthesizes ? beginAppActivity('synthesis') : () => {};
    segmentPreviewAbort.current = controller;
    setPreviewingSegmentId(segment.id);
    seekToSegment(segment);
    const stillCurrent = () => {
      const current = dubSession.state;
      const cue = current.segments.find((row) => row.id === segment.id);
      return Boolean(cue) && current.jobId === session.jobId &&
        current.playbackDraftId === session.playbackDraftId && current.timingStrategy === session.timingStrategy &&
        cue!.start === segment.start && cue!.end === segment.end && speechPreviewKey(cue!, current) === inputs;
    };
    try {
      const response = await apiFetch(request.path, {
        ...request.init,
        signal: controller.signal,
      });
      const url = createObjectUrl(await response.blob());
      if (!url) throw new Error(t('player.unavailable'));
      if (controller.signal.aborted || !stillCurrent()) {
        revokeObjectUrl(url);
        return;
      }
      setSegmentPreview({ jobId: session.jobId, id: segment.id, url });
    } catch (error) {
      if (!controller.signal.aborted && !isAbortError(error) && stillCurrent())
        toast.error(t('tts_errors.error_prefix', { message: describeError(error) }));
    } finally {
      finishActivity();
      if (segmentPreviewAbort.current === controller) {
        segmentPreviewAbort.current = null;
        setPreviewingSegmentId(null);
      }
    }
  };
  const verificationLanguage = preview === 'original' ? session.tracks[0] : preview;
  const verificationPublication = publishedMixes?.[verificationLanguage]?.revision;
  const verifyDub = async () => {
    const language = verificationLanguage;
    const publication = verificationPublication;
    if (!session.jobId || !language || !publication || qcAbort.current || narrationPending) return;
    const sameTrack = () => {
      const current = dubSession.state;
      return current.jobId === session.jobId &&
        current.playbackDraftId === session.playbackDraftId &&
        current.publishedRevisionByLang?.[language] === session.publishedRevisionByLang?.[language] &&
        current.fingerprintsByLang?.[language] === session.fingerprintsByLang?.[language] &&
        // Another language publishing changes the query key, not this mix.
        queryClient
          .getQueriesData<typeof publishedPlayback.data>({
            queryKey: [publishedPlaybackKey[0], playbackSource],
          })
          .some(([, data]) => data?.mixes[language]?.revision === publication);
    };
    const controller = new AbortController();
    qcAbort.current = controller;
    setQcRunning(true);
    const finishActivity = beginAppActivity('transcription');
    if (preview === 'original') switchPreview(language);
    try {
      const result = await apiJson<{
        segments: Array<{
          seg_id: string;
          drift: number;
          flagged: boolean;
          recognized_text: string;
          measured_start?: number | null;
          measured_end?: number | null;
          input?: { text: string; start: number; end: number } | null;
        }>;
      }>(`/dub/qc/${encodeURIComponent(session.jobId)}?lang=${encodeURIComponent(language)}&publication=${encodeURIComponent(publication)}`, {
        method: 'POST',
        signal: controller.signal,
      });
      if (controller.signal.aborted || !sameTrack()) return;
      const current = dubSession.state;
      const active = translationTargetCode(current.target) === language;
      const byId = new Map(current.segments.map((cue) => [cue.id, cue]));
      const applicable = result.segments.filter(({ seg_id, input }) => {
        const cue = byId.get(String(seg_id));
        if (!cue || !input) return false;
        const text = cue.translations?.[language] ?? (active ? cue.text : cue.text_original);
        return text === input.text && cue.start === input.start && cue.end === input.end;
      });
      applyDubQc(language, applicable);
      const flagged = applicable.filter((cue) => cue.flagged).length;
      const description = applicable.length < result.segments.length ? t('dub.qc_saved_mix') : undefined;
      if (flagged) toast.warning(t('dub.qc_result', { flagged, total: applicable.length }), { description });
      else if (applicable.length) toast.success(t('dub.qc_clean', { total: applicable.length }), { description });
      else if (description) toast.info(description);
    } catch (error) {
      if (!controller.signal.aborted && sameTrack())
        toast.error(t('dub.qc_failed', { message: describeError(error) }));
    } finally {
      finishActivity();
      if (qcAbort.current === controller) {
        qcAbort.current = null;
        setQcRunning(false);
      }
    }
  };
  const translateTargets = async (forceAgent = false) => {
    const agentMode = forceAgent || session.quality === 'agent';
    if (agentMode && selectedTranslationAgent && code) {
      const skipped =
        batchTargets.length <= 1
          ? (await translateDubWithAgent(code, selectedTranslationAgent.id, target))
            ? []
            : [target]
          : await translateDubBatchWithAgent(batchTargets, selectedTranslationAgent.id);
      if (skipped.length) toast.error(t('dub.multi_lang_skipped', { langs: skipped.join(', ') }));
      else
        toast.success(
          t('dub.agent_translation_complete', {
            agent: selectedTranslationAgent.label,
          }),
        );
      return;
    }
    if (!provider || !translationReady || !code) return;
    if (agentMode && !llmAgentReady) return;
    if (forceAgent) setDubQuality('agent');
    if (batchTargets.length <= 1) {
      await translateDub(code, provider.id);
      return;
    }
    const skipped = await translateDubBatch(batchTargets, provider.id);
    if (skipped.length) toast.error(t('dub.multi_lang_skipped', { langs: skipped.join(', ') }));
  };
  const installArgosLanguagePacks = async () => {
    if (!missingArgosPacks.length || installingArgosPacks) return;
    setInstallingArgosPacks(true);
    try {
      await argosPackInstall(argosPackRequest);
      await queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] });
    } catch (error) {
      toast.error(describeError(error));
    } finally {
      setInstallingArgosPacks(false);
    }
  };
  const executeGeneration = async (regenOnly?: string[]) => {
    if (!code || ttsBlocker !== null) return;
    if (batchTargets.length <= 1 || regenOnly?.length) {
      await generateDub(target, code, { regenOnly });
      return;
    }
    if (batchTranslationBlock) return;
    const skipped = await generateDubBatch(batchTargets, provider?.id);
    if (skipped.length) toast.error(t('dub.multi_lang_skipped', { langs: skipped.join(', ') }));
  };

  const generateTargets = (regenOnly?: string[]) => {
    if (!code || ttsBlocker !== null || busy || session.recovery) return;
    setGenerationReview({
      options: { regenOnly },
      segments: regenOnly?.length ? session.segments : undefined,
      effectiveTts: regenOnly?.length ? effectiveTts : undefined,
    });
  };
  const openExport = () => {
    setSidebarView('controls');
    setSidebarCollapsed(false);
    setGuideDestination('export');
  };
  const selectGuideStep = (step: DubGuideStep) => {
    if (step === 'audio' && batchTargets.length > 1) {
      generateTargets();
      return;
    }
    if (step === 'export') {
      openExport();
      return;
    }
    setSidebarView('controls');
    setSidebarCollapsed(false);
    setGuideDestination(step);
  };
  useLayoutEffect(() => {
    if (!guideDestination) return;
    const destination =
      guideDestination === 'voice' && guide.voiceReady && !guide.scriptReady
        ? 'narration'
        : guideDestination;
    const locations = {
      audio:
        document.querySelector<HTMLElement>('[data-slot="dub-generation-plan"]') ||
        voiceGuide.current,
      source: sourceGuide.current,
      voice: voiceGuide.current,
      text: languageGuide.current,
      export: exportGuide.current,
      narration: document.querySelector<HTMLDetailsElement>('[data-slot="dub-narration"]'),
    };
    const element = locations[destination];
    if (destination === 'voice') {
      const details = voiceGuide.current?.querySelector('details');
      if (details) details.open = true;
    }
    if (destination === 'export') {
      const details = element?.querySelector('details');
      if (details) details.open = true;
    }
    if (destination === 'narration' && locations.narration) locations.narration.open = true;
    if (destination === 'text') mainScroll.current?.scrollTo({ top: 0, behavior: 'smooth' });
    element?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    setGuideDestination(null);
  }, [guideDestination, guide.voiceReady, guide.scriptReady, sidebarView, sidebarCollapsed]);

  const splitAtCursor = (id: string, text: string) => {
    const remembered = cursors.current.get(id);
    splitDubSegment(
      id,
      remembered && remembered > 0 && remembered < text.length ? remembered : bestSplitPoint(text),
    );
  };
  const savedGenerationError =
    !busy &&
    session.lastGenerationError?.language === session.target &&
    (!session.lastGenerationError.segment_id ||
      session.lastGenerationError.revision ===
        dubErrorRevision(session, session.lastGenerationError.segment_id, session.target))
      ? session.lastGenerationError
      : undefined;
  const errorMessage = session.asrModelMissing
    ? null
    : session.error === DUB_AGENT_UNAVAILABLE
      ? t('dub_workflow.cinematic_no_llm')
      : session.error === DUB_STOP_FAILED || session.error === 'Cancellation could not be confirmed'
        ? t('dub_workflow.stop_failed')
        : session.error || savedGenerationError?.reason;
  const failedSpeechSegmentId =
    session.event?.type === 'error' &&
    ['dub_speech_missing', 'dub_timing_overflow'].includes(String(session.event.error_code))
      ? session.event.segment_id
      : savedGenerationError?.segment_id;
  const failedSpeechRow =
    typeof failedSpeechSegmentId === 'string'
      ? session.segments.findIndex((segment) => segment.id === failedSpeechSegmentId)
      : -1;
  const recoverWithInstalledAsr = async () => {
    if (!installedAsrModel || recoveringAsr) return;
    setRecoveringAsr(true);
    try {
      await apiJson('/engines/select', {
        method: 'POST',
        body: JSON.stringify({
          family: 'asr',
          backend_id: 'faster-whisper',
          model_id: installedAsrModel.repo_id,
        }),
      });
      await resumeDub();
    } catch (error) {
      toast.error(describeError(error));
    } finally {
      setRecoveringAsr(false);
    }
  };
  useEffect(() => {
    if (errorMessage) mainScroll.current?.scrollTo({ top: 0 });
  }, [errorMessage]);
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
  const actionsInSetup = !busy && (guide.audioReady || (hasMonitor && compact && !sidebarCollapsed));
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
      <div
        data-slot="dub-project-navigation"
        className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border/50 px-4 py-1.5"
      >
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <Button
            ref={switchProjectToggle}
            size="sm"
            variant="ghost"
            className="min-w-0"
            aria-label={t('projectActions.switch')}
            aria-description={projectName || undefined}
            title={t('projectActions.switch')}
            aria-expanded={projectListOpen}
            onClick={() => {
              if (projectListOpen) {
                setSidebarView('controls');
                if (landing) setLaunchControlsCollapsed(true);
                return;
              }
              setSidebarView('library');
              if (landing) setLaunchControlsCollapsed(false);
              else setSidebarCollapsed(false);
            }}
          >
            <FolderOpenIcon />
            {projectName && (
              <span
                title={projectName}
                className="max-w-[clamp(4rem,18vw,18rem)] truncate font-medium"
              >
                {projectName}
              </span>
            )}
            <span className="text-muted-foreground">{t('projectActions.switch')}</span>
            <ChevronDownIcon />
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="shrink-0"
            disabled={projectLocked}
            onClick={() => {
              const staged = dubInputSelection.state;
              if (staged.submitting) return;
              if (session.jobId || staged.media || staged.captions) setNewProjectOpen(true);
              else startNewProject();
            }}
          >
            <PlusIcon />
            {t('projectActions.new')}
          </Button>
        </div>
        {!landing && (
          <Button
            ref={projectSetupToggle}
            size="sm"
            variant={sidebarView === 'controls' && !sidebarCollapsed ? 'secondary' : 'ghost'}
            aria-expanded={sidebarView === 'controls' && !sidebarCollapsed}
            onClick={() => {
              setSidebarCollapsed(sidebarView === 'controls' && !sidebarCollapsed);
              setSidebarView('controls');
            }}
          >
            <SlidersHorizontalIcon />
            {t('dub.project_setup')}
          </Button>
        )}
        {storyFromDub && (
          <Button
            variant="ghost"
            size="sm"
            // editLongform is a no-op while a longform render is running, so the
            // action would navigate to Stories having loaded nothing.
            disabled={Boolean(longform.active) || !profiles.isSuccess}
            title={
              longform.active
                ? t('dubWorkspace.storyBusy')
                : !profiles.isSuccess
                  ? t(profiles.isError ? 'common.error' : 'common.loading')
                  : undefined
            }
            onClick={() => (storyOccupied ? setStoryOpen(true) : createStoryFromDub())}
          >
            <AudioLinesIcon />
            {t('dubWorkspace.createStory')}
          </Button>
        )}
      </div>
      <Dialog
        open={newProjectOpen}
        onOpenChange={(open) => {
          if (!savingBeforeNew) setNewProjectOpen(open);
        }}
      >
        <DialogContent showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>{t('projectActions.new')}</DialogTitle>
            <DialogDescription>{t('projectActions.new_confirm')}</DialogDescription>
          </DialogHeader>
          {session.jobId && (
            <DubSaveProject onSaved={startNewProject} onSavingChange={setSavingBeforeNew} />
          )}
          <DialogFooter>
            <Button
              variant="ghost"
              disabled={savingBeforeNew}
              onClick={() => setNewProjectOpen(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button
              variant="outline"
              disabled={projectLocked || savingBeforeNew}
              onClick={startNewProject}
            >
              {t('projectActions.start_unsaved')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={storyOpen}
        onOpenChange={setStoryOpen}
        title={t('dubWorkspace.createStory')}
        description={t('dubWorkspace.createStoryConfirm')}
        confirmLabel={t('dubWorkspace.createStory')}
        destructive
        onConfirm={createStoryFromDub}
      />
      <div
        className={cn(
          'flex min-h-0 flex-1 @max-[40rem]:flex-col',
          !landing && '[&>[data-collapsed=true]]:hidden',
        )}
      >
        <SecondarySidebar
          title={t('dubWorkspace.title')}
          icon={FilmIcon}
          size="wide"
          variant="controls"
          tabsInHeader
          view={sidebarView}
          onViewChange={(view) => {
            setSidebarView(view);
            if (view === 'library' && !landing) setSidebarCollapsed(false);
          }}
          collapsed={landing ? launchControlsCollapsed : sidebarCollapsed}
          onCollapsedChange={
            landing
              ? setLaunchControlsCollapsed
              : (collapsed) => {
                  if (collapsed) projectSetupToggle.current?.focus();
                  setSidebarCollapsed(collapsed);
                }
          }
          library={(active) => (
            <DubProjects
              active={active}
              onOpened={() => {
                sampleDownloadAbort.current?.abort();
                cancelVerification();
                clearCueSelection();
                clearAuditions();
                setPasteTranslationOpen(false);
                setGlossaryOpen(false);
                setGlossaryCount(0);
                setGenerationReview(null);
                narrationDisclosure.setKeepOpen(false);
                previewHandoff.current = null;
                pendingCueRange.current = null;
                previewPosition.current = null;
                resetPlaybackClock(playbackSource);
                setLocalSource(null);
                setPreviewChoice(undefined);
                setAudioOnlyPreview(false);
                setSidebarView('controls');
                setPaneChoice(undefined);
                requestAnimationFrame(() => switchProjectToggle.current?.focus());
              }}
            />
          )}
          libraryLabel={t('projects.title')}
          className="flex flex-col gap-2"
        >
          {hasMonitor && workflow}
          {!landing && sourcePanel}
          <div ref={languageGuide}>
            <DubTranslationPanel
              session={session}
              locked={busy || Boolean(session.recovery)}
              provider={provider}
              agentLabel={selectedTranslationAgent?.label}
              agentAvailable={Boolean(selectedTranslationAgent) || llmAgentReady}
              engineQuality={lastEngineQuality.current}
              argos={{
                error: argosPacks.isError ? argosPacks.error : null,
                missing: missingArgosPacks,
                installing: installingArgosPacks,
                retry: () => void queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] }),
                install: () => void installArgosLanguagePacks(),
              }}
            />
          </div>
          <div ref={voiceGuide}>
            <CastingBoard
              segments={session.segments}
              profiles={profiles.data || []}
              disabled={busy || Boolean(session.recovery)}
              onAssign={assignDubSpeakerProfile}
            />
          </div>
          {!session.narration?.enabled && (
            <details className="group studio-panel p-3">
              <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
                <Clock3Icon className="size-4 text-muted-foreground" />
                {t('dub.timing_label')}
                <ChevronDownIcon className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180" />
              </summary>
              <div className="mt-3 space-y-3">
                <div className="flex flex-wrap gap-1">
                  {(['concise', 'smart_fit', 'stretch_video', 'strict_slot'] as const).map(
                    (value) => (
                      <Button
                        key={value}
                        size="xs"
                        disabled={busy || Boolean(session.recovery)}
                        aria-pressed={(session.timingStrategy || 'strict_slot') === value}
                        variant={
                          (session.timingStrategy || 'strict_slot') === value
                            ? 'secondary'
                            : 'ghost'
                        }
                        onClick={() => setDubProduction({ timingStrategy: value })}
                      >
                        {t('dub.timing_' + (value === 'strict_slot' ? 'lip_sync' : value))}
                      </Button>
                    ),
                  )}
                </div>
                <label className="flex items-start gap-2 text-xs">
                  <input
                    type="checkbox"
                    className="mt-0.5 accent-primary"
                    checked={session.autoFitOverflow === true}
                    disabled={busy || Boolean(session.recovery)}
                    onChange={(event) =>
                      setDubProduction({ autoFitOverflow: event.target.checked })
                    }
                  />
                  <span>
                    {t('dub.auto_fit_overflow')}
                    <span className="mt-1 block text-muted-foreground">
                      {t('dub.auto_fit_overflow_hint')}
                    </span>
                  </span>
                </label>
                {['smart_fit', 'stretch_video'].includes(session.timingStrategy || '') && (
                  <p className="text-xs text-muted-foreground">{t('exportModal.retime_note')}</p>
                )}
                {session.timingStrategy === 'smart_fit' && (
                  <div className="space-y-2">
                    <p className="text-xs text-muted-foreground">{t('dub.fit_speed_hint')}</p>
                    {(
                      [
                        {
                          key: 'audio_rate_cap',
                          label: 'dub.fit_max_speed',
                          min: 1,
                          max: 2,
                          defaultValue: 1.5,
                        },
                        {
                          key: 'min_audio_rate',
                          label: 'dub.fit_min_speed',
                          min: 0.5,
                          max: 1,
                          defaultValue: 0.85,
                        },
                      ] as const
                    ).map((knob) => {
                      const current = session.fitOptions?.[knob.key] ?? knob.defaultValue;
                      return (
                        <label key={knob.key} className="block space-y-1 text-xs">
                          <span className="flex justify-between">
                            <span>{t(knob.label)}</span>
                            <span className="tabular-nums">{current.toFixed(2)}×</span>
                          </span>
                          <input
                            type="range"
                            className="w-full accent-primary"
                            aria-label={t(knob.label)}
                            min={knob.min}
                            max={knob.max}
                            step={0.05}
                            value={current}
                            disabled={busy || Boolean(session.recovery)}
                            onChange={(event) => {
                              const value = Number(event.target.value);
                              setDubFitOptions({
                                [knob.key]: value === knob.defaultValue ? undefined : value,
                              });
                            }}
                          />
                        </label>
                      );
                    })}
                  </div>
                )}
                <p className="text-xs font-medium text-muted-foreground">{t('dub.voice_match')}</p>
                <p className="text-xs text-muted-foreground">{t('dub.voice_match_title')}</p>
                <div className="flex flex-wrap gap-1">
                  {(['per_line', 'consistent'] as const).map((value) => (
                    <Button
                      key={value}
                      size="xs"
                      disabled={busy || Boolean(session.recovery)}
                      aria-pressed={(session.voiceMatch || 'per_line') === value}
                      variant={(session.voiceMatch || 'per_line') === value ? 'secondary' : 'ghost'}
                      onClick={() => setDubProduction({ voiceMatch: value })}
                    >
                      {t('dub.voice_match_' + value)}
                    </Button>
                  ))}
                </div>
              </div>
            </details>
          )}
          <details className="group studio-panel p-3">
            <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
              <SlidersHorizontalIcon className="size-4 text-muted-foreground" />
              {t('clone.production_overrides')}
              <ChevronDownIcon className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180" />
            </summary>
            <div className="mt-3 space-y-3">
              {(
                [
                  {
                    key: 'steps',
                    label: 'steps',
                    min: 8,
                    max: 64,
                    step: 1,
                    defaultValue: 16,
                  },
                  {
                    key: 'guidance',
                    label: 'cfg',
                    min: 0,
                    max: 4,
                    step: 0.1,
                    defaultValue: 2,
                  },
                  {
                    key: 'speed',
                    label: 'speed',
                    min: 0.5,
                    max: 2,
                    step: 0.05,
                    defaultValue: 1,
                  },
                ] as const
              ).map((knob) => (
                <label key={knob.key} className="block space-y-2 text-xs">
                  <span className="flex justify-between">
                    <span>{t('clone.' + knob.label)}</span>
                    <span className="tabular-nums">{session[knob.key] ?? knob.defaultValue}</span>
                  </span>
                  <input
                    type="range"
                    className="w-full accent-primary"
                    aria-label={t('clone.' + knob.label)}
                    min={knob.min}
                    max={knob.max}
                    step={knob.step}
                    value={session[knob.key] ?? knob.defaultValue}
                    disabled={busy || Boolean(session.recovery)}
                    onChange={(event) =>
                      setDubProduction({
                        [knob.key]: Number(event.target.value),
                      })
                    }
                  />
                </label>
              ))}
              <label className="block space-y-2 text-xs">
                <span>{t('dub.style')}</span>
                <Input
                  value={session.instruct || ''}
                  placeholder={t('dub.style_placeholder')}
                  disabled={busy || Boolean(session.recovery)}
                  onChange={(event) => setDubProduction({ instruct: event.target.value })}
                />
              </label>
              <Button
                size="xs"
                variant="ghost"
                disabled={busy || Boolean(session.recovery)}
                onClick={() =>
                  setDubProduction({
                    steps: undefined,
                    guidance: undefined,
                    speed: undefined,
                    instruct: undefined,
                  })
                }
              >
                {t('dub.reset')}
              </Button>
            </div>
          </details>
          {hasMonitor && session.inputType === 'video' && !session.subtitleOnly && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                capturePreviewPosition(true);
                setAudioOnlyPreview(!audioOnlyPreview);
              }}
            >
              {t(audioOnlyPreview ? 'dub.watch_video' : 'dub.audio_only_view')}
            </Button>
          )}
          <div ref={exportGuide}>
            <DubExportPanel
              key={session.jobId || session.inputType}
              session={session}
              disabled={busy || Boolean(session.recovery)}
            />
          </div>
          {code && guide.audioReady && (
            <div className="flex flex-wrap items-center gap-3 px-2">
              <PlayInDockButton
                src={completedAudioUrl}
                source={`dub-${job}-${code}-${completePublication || completeRevision}-${previewMix}`}
                title={`${session.filename || t('dubWorkspace.title')} · ${code.toUpperCase()}`}
                kind="dub"
                showLabel
              />
              {guide.audioReady && (
                <label className="flex items-start gap-2 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={
                      session.listenedRequestKeys?.[code] === dubListenedKey(session, code)
                    }
                    onChange={(event) => recordDubListened(session, code, event.target.checked)}
                  />
                  {t('dub.flow_listened')}
                </label>
              )}
            </div>
          )}
          {actionsInSetup && actions}
        </SecondarySidebar>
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
                    onLoadError={previewPublication ? () => { void publishedPlayback.refetch(); } : undefined}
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
                    disabled={busy || Boolean(session.recovery) || !canEditPreviewCue || !canSeekPreview}
                    onEdit={(id) => {
                      if (!canEditPreviewCue) return;
                      if (editsDifferentTrack && previewLanguage &&
                          !switchDubEditingLanguage({ lang: previewLanguage, code: preview })) return;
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
