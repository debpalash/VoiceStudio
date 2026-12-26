import {
  compareNarration,
  consolidateDubCaptions,
  narrationSourceKey,
  type DubNarration,
} from './dub-narration';
import { dubErrorRevision } from './dub-issue-state';
import {
  dubGenerationRequest,
  dubGenerationKey,
  dubExportRevision,
  dubTextForLanguage,
} from './dub-generation-request';
import { speechPreviewKey } from './dub-speech-preview';
import { LANG_CODES } from '@shared/utils/languages';
import { clearDubInputFiles, dubInputSelection, type DubInputOptions } from './dub-input-selection';
import { readCuePlayback, type CuePlaybackByLanguage } from './dub-cue-playback';
import { dubSourceLanguage } from './source-language';
import {
  startTranslationRun,
  appendTranslationLog,
  updateTranslationRun,
  finishTranslationRun,
} from './translation-activity';
import { AGENT_CONTEXT, AGENT_CONTEXT_CHARS, agentBatches } from './agent-batches';
import type { DubExportPreferences } from './dub-export';
import { MAX_COOKIE_EXPORT_BYTES, _cookieTransportAllowed } from '@shared/utils/cookieExport';
import { projectSession, type DubProject } from '../projects/project-format';
import { DUB_DRAFT_KEY, restoreDubDraft } from './dub-draft';
import { dubInputIssue, type DubInputIssue } from './dub-input-issue';
import { toast } from 'sonner';
import { announceSpeechReview } from '@/lib/speech-review';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { apiJson, ApiError } from '@/lib/api/client';
import { ASR_DISABLED } from '@/lib/speech-to-text';
import { queryClient } from '@/lib/query';
import { cachedTtsLanguagesSupported } from '@/lib/language-options';
import { tr } from '@/lib/i18n-text';
import { describeDubTranslationError } from './translation-error';
import { beginAppActivity } from '@/lib/app-activity';
import { recordActionBreadcrumb } from '@/lib/report-breadcrumb';
import {
  captureDiagnosticException,
  prepareDiagnosticException,
  capturePreparedDiagnostic,
  observeDiagnosticConsent,
  diagnosticConsentStillCurrent,
  type DiagnosticConsentObservation,
} from '@/lib/diagnostic-reports';
import { parseSSELine } from '@shared/utils/sseParse';
import diagnosticPolicy from '../../../../../../config/diagnostics.json';
import { dialectWasIgnored } from '@shared/api/dialects';
import {
  consumeTaskStream,
  IncompleteTaskStreamError,
  type TaskEvent,
} from '@/lib/api/event-stream';
import { publicFailureFromEvent, type PublicFailure } from '@/lib/api/failure';
import {
  assignSpeakerProfile,
  applySpeakerCloneDefaults,
  autoProfileId,
  castParts,
  castSpeakers,
  segmentGenInputs,
  settleCueSources,
  withOriginalCueSource,
  withoutCueSource,
} from '@shared/utils/segments';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import {
  ATTRIBUTION_FIELDS,
  applyAttribution,
  attributionAt,
  clipParts,
  insertionSlot,
  keepParts,
  mergedOriginalParts,
  mergedParts,
  nextSegmentId,
  partsFor,
  type SegmentPart,
} from '@shared/utils/segmentParts';
import { commitMoveResize } from '@shared/utils/timeline';
import type { PasteTranslationRow } from '@shared/utils/pasteTranslations';
import { setDubNewProjectOpen } from './dub-new-project';
import { getDubTranslationError } from './transcript-issues';
import { TRANSLATION_TARGETS, translationTargetCode } from '@/lib/translation-targets';
import type {
  DubAgentTranslationRequest,
  DubAgentTranslationResult,
  RepairAgentId,
} from '../../../../preload/index.d';
interface DubQcMark {
  qc_drift?: number;
  qc_flagged?: boolean;
  qc_recognized?: string;
  qc_measured_start?: number;
  qc_measured_end?: number;
}

export interface DubSegment extends DubQcMark {
  source_ids?: string[];
  gain?: number;
  speed?: number;
  direction?: string;
  effect_preset?: string;
  id: string;
  start: number;
  end: number;
  text: string;
  text_original: string;
  speaker_id?: string;
  profile_id?: string;
  instruct?: string;
  target_lang?: string;
  translations?: Record<string, string>;
  silentTranslationLanguages?: string[];
  /** The cue a caption import wrote, kept for unchanged exports. */
  webvtt_source?: { id?: string; text: string; cue: string };
  srt_source?: { id?: string; text: string; cue: string };
  /** Set while `text` is still that import's words; cleared by any other write. */
  cue_source_id?: string;
  merge_parts?: SegmentPart[];
  merge_parts_original?: SegmentPart[];
  original_duration?: number;
  qcByLang?: Record<string, DubQcMark>;
  translate_error?: string;
  translate_errors?: Record<string, string>;
  translation_skipped?: boolean;
  translate_degraded?: string;
  translate_literal?: string;
  translate_critique?: string;
  rate_ratio?: number;
  rate_error?: string;
  plan?: {
    status: 'fits' | 'tight' | 'impossible';
    est_dur_s: number;
    available_s: number;
    est_overrun_s: number;
    calibrated?: boolean;
    suggested_text?: string;
    suggested_est_dur_s?: number;
  };
  sync_ratio?: number;
  fit_status?: {
    status: 'fits' | 'overflows' | 'video_stretched' | 'audio_slowed';
    overflow_s?: number;
    stretch_ratio?: number;
    audio_rate?: number;
    auto_adjusted?: boolean;
    placed_start?: number;
    placed_end?: number;
    drift_s?: number;
    timing_version?: number;
    window_start?: number;
    window_end?: number;
  };
  /** Set only on untouched Agent translations; direct edits clear it. */
  agent_generated_lang?: string;
  /** Every stored translation that still contains untouched Agent output. */
  agent_generated_langs?: string[];
}
export type DubTiming = 'concise' | 'smart_fit' | 'stretch_video' | 'strict_slot';
export interface AsrModelMissing {
  error: 'asr_model_missing' | typeof ASR_DISABLED;
  detail?: string;
  missing_repo_id?: string;
  recommended?: { repo_id: string; label?: string; size_gb?: number };
}
/** The opened project: its job, and which open of it (`openDubProject` bumps the draft id). */
export const dubProjectKey = (session: Pick<DubSession, 'jobId' | 'playbackDraftId'>) =>
  `${session.jobId || ''}:${session.playbackDraftId ?? ''}`;

export interface DubSession {
  narrationWanted?: boolean;
  playbackDraftId?: number;
  listenedRequestKeys?: Record<string, string>;
  narration?: DubNarration;
  subtitleOnly?: boolean;
  skipTranscription?: boolean;
  separateBackground?: boolean;
  subtitleTargetLang?: string;
  exportOptions?: DubExportPreferences;
  fitOptions?: {
    max_audio_only_rate?: number;
    audio_rate_cap?: number;
    video_slow_cap?: number;
    gap_guard_s?: number;
    allow_video_retime?: boolean;
    min_audio_rate?: number;
  };
  steps?: number;
  guidance?: number;
  speed?: number;
  instruct?: string;
  sourceLanguage?: string;
  numSpeakers?: number;
  verifySpeech?: boolean;
  autoFitOverflow?: boolean;
  /** Immutable generated takes, independent of final-track publication. */
  speechPreviews?: Record<string, Record<string, { url: string; key: string }>>;
  timingStrategy?: DubTiming;
  voiceMatch?: 'per_line' | 'consistent' | 'source_slice';
  generatedTiming?: DubTiming;
  pendingTiming?: DubTiming;
  lastGenerationError?: {
    segment_id?: string;
    code: string;
    reason: string;
    language: string;
    revision: string;
    /** Lines without their own source clip: segment id to its revision. */
    lines?: Record<string, string>;
  };
  lastExport?: { path: string; savedAt: number };
  exportedRequestKeys?: Record<string, string>;
  generatedRequestKeys?: Record<string, string>;
  pendingRequestKey?: string;
  fingerprintsByLang?: Record<string, Record<string, string>>;
  publishedRevisionByLang?: Record<string, string>;
  cuePlaybackByLang?: CuePlaybackByLanguage;
  project?: DubProject;
  translationFallback?: boolean;
  /** The dialect was requested but the engine could not honour it (#2752). */
  dialectIgnored?: boolean;
  /** The variant the engine wrote instead, when it said (#3143). */
  dialectUsed?: string;
  subtitleImport?: { file: string; stats: Record<string, number> };
  recovery: 'preparing' | 'generating' | 'transcribing' | null;
  target: string;
  multiTargets?: Array<{ lang: string; code: string }>;
  batchProgress?: {
    current: number;
    total: number;
    language: string;
    languages?: string[];
    /** Languages of this run that failed or could not be produced. */
    skipped?: string[];
  };
  quality: 'fast' | 'autofit' | 'cinematic' | 'agent';
  agentCli?: RepairAgentId;
  agentPass?: {
    stage: 'measuring' | 'adapting' | 'rerendering';
    pass: number;
    remaining: number;
  };
  autoGlossary?: boolean;
  reflectPass?: boolean;
  condenseSuggest?: boolean;
  dialect?: string;
  translationInstructions?: string;
  jobId: string | null;
  taskId: string | null;
  filename: string;
  duration?: number;
  inputType: 'audio' | 'video';
  phase:
    | 'idle'
    | 'preparing'
    | 'transcribing'
    | 'editing'
    | 'translating'
    | 'generating'
    | 'done'
    | 'importing'
    | 'cleaning'
    | 'mirroring';
  segments: DubSegment[];
  sourceLang: string;
  tracks: string[];
  event: TaskEvent | null;
  error: string | null;
  failedPhase?: DubSession['phase'];
  failure?: PublicFailure | null;
  /** A source the user can fix by choosing another file (shown on the file row). */
  inputIssue?: DubInputIssue | null;
  asrModelMissing?: AsrModelMissing | null;
}
const initial: DubSession = {
  recovery: null,
  target: 'Spanish',
  multiTargets: [],
  quality: 'fast',
  autoGlossary: true,
  reflectPass: true,
  condenseSuggest: false,
  timingStrategy: 'strict_slot',
  autoFitOverflow: false,
  voiceMatch: 'per_line',
  fingerprintsByLang: {},
  jobId: null,
  taskId: null,
  filename: '',
  duration: 0,
  inputType: 'video',
  phase: 'idle',
  segments: [],
  sourceLang: '',
  tracks: [],
  event: null,
  error: null,
  failure: null,
  inputIssue: null,
  asrModelMissing: null,
};
export const DUB_STOP_FAILED = 'DUB_STOP_FAILED';
export const DUB_AGENT_UNAVAILABLE = 'DUB_AGENT_UNAVAILABLE';
const AGENT_FIT_BLOCKING_ERRORS = new Set(['no-llm', 'fit-provider-failed']);
class DubLocalValidationError extends Error {}
class DubAsrModelMissingError extends Error {
  constructor(readonly payload: AsrModelMissing) {
    super(payload.detail || payload.error);
    this.name = 'DubAsrModelMissingError';
  }
}
function readDraft() {
  try {
    return restoreDubDraft(localStorage.getItem(DUB_DRAFT_KEY), initial);
  } catch {
    return initial;
  }
}
export const dubSession = new Store<DubSession>(readDraft());
let latestPlaybackDraftId = 0;
let persistTimer: ReturnType<typeof setTimeout> | null = null;
let persistenceSuspended = false;
const persist = () => {
  if (persistenceSuspended) return;
  if (persistTimer) clearTimeout(persistTimer);
  persistTimer = null;
  try {
    localStorage.setItem(
      DUB_DRAFT_KEY,
      JSON.stringify({
        ...dubSession.state,
        playbackDraftId: undefined,
        event: null,
        speechPreviews: undefined,
        error: null,
        failure: null,
        asrModelMissing: null,
        // The saved file's absolute path can hold the user's home folder:
        // it stays in memory for Show in folder, never in the draft or project.
        lastExport: undefined,
      }),
    );
  } catch {
    /* Current work remains available in memory. */
  }
};

export function flushDubDraft(): void {
  persist();
}

/** Stop the current store and pagehide handler from recreating a confirmed reset draft. */
export function clearDubDraftForReset(): void {
  persistenceSuspended = true;
  if (persistTimer) clearTimeout(persistTimer);
  persistTimer = null;
  localStorage.removeItem(DUB_DRAFT_KEY);
}
let previousDraft = dubSession.state;
const unsubscribeDraft = dubSession.subscribe(() => {
  const current = dubSession.state;
  if (
    current.phase !== previousDraft.phase ||
    current.taskId !== previousDraft.taskId ||
    current.recovery !== previousDraft.recovery
  )
    persist();
  else if (
    current.segments !== previousDraft.segments ||
    current.target !== previousDraft.target ||
    current.multiTargets !== previousDraft.multiTargets ||
    current.quality !== previousDraft.quality ||
    current.autoGlossary !== previousDraft.autoGlossary ||
    current.reflectPass !== previousDraft.reflectPass ||
    current.condenseSuggest !== previousDraft.condenseSuggest ||
    current.dialect !== previousDraft.dialect ||
    current.translationInstructions !== previousDraft.translationInstructions ||
    current.exportOptions !== previousDraft.exportOptions ||
    current.timingStrategy !== previousDraft.timingStrategy ||
    current.verifySpeech !== previousDraft.verifySpeech ||
    current.autoFitOverflow !== previousDraft.autoFitOverflow ||
    current.generatedRequestKeys !== previousDraft.generatedRequestKeys ||
    current.publishedRevisionByLang !== previousDraft.publishedRevisionByLang ||
    current.cuePlaybackByLang !== previousDraft.cuePlaybackByLang ||
    current.exportedRequestKeys !== previousDraft.exportedRequestKeys ||
    current.narration !== previousDraft.narration ||
    current.narrationWanted !== previousDraft.narrationWanted ||
    current.listenedRequestKeys !== previousDraft.listenedRequestKeys ||
    current.lastGenerationError !== previousDraft.lastGenerationError ||
    current.voiceMatch !== previousDraft.voiceMatch ||
    current.sourceLanguage !== previousDraft.sourceLanguage ||
    current.numSpeakers !== previousDraft.numSpeakers ||
    current.steps !== previousDraft.steps ||
    current.guidance !== previousDraft.guidance ||
    current.speed !== previousDraft.speed ||
    current.instruct !== previousDraft.instruct ||
    current.duration !== previousDraft.duration ||
    current.tracks !== previousDraft.tracks
  ) {
    if (persistTimer) clearTimeout(persistTimer);
    persistTimer = setTimeout(persist, 250);
  }
  previousDraft = current;
});
if (typeof window !== 'undefined') window.addEventListener('pagehide', persist);
if (import.meta.hot)
  import.meta.hot.dispose(() => {
    persist();
    unsubscribeDraft.unsubscribe();
    window.removeEventListener('pagehide', persist);
  });
export function setDubNarrationEnabled(enabled: boolean): boolean {
  if (!editingAllowed()) return false;
  const current = dubSession.state;
  if (enabled === Boolean(current.narration?.enabled)) return true;
  // Turning narration off restores the captions; it needs no language.
  if (!enabled && current.narration) {
    clearDubEditHistory();
    patch({
      narrationWanted: false,
      segments: cloneSegments(current.narration.captions),
      narration: { ...current.narration, enabled: false, blocks: cloneSegments(current.segments) },
      timingStrategy: (current.narration.previousTiming || 'strict_slot') as DubTiming,
    });
    return true;
  }
  const language = LANG_CODES.find((item) => item.label === current.target)?.code;
  if (!enabled || !language || !current.segments.length) return false;
  clearDubEditHistory();
  const captions = cloneSegments(current.segments);
  const sourceKey = narrationSourceKey(captions, language);
  const blocks =
    current.narration?.sourceKey === sourceKey
      ? cloneSegments(current.narration.blocks)
      : consolidateDubCaptions(captions, language);
  if (!blocks.length) return false;
  patch({
    segments: blocks,
    narrationWanted: true,
    narration: {
      enabled: true,
      language,
      captions,
      blocks,
      sourceKey,
      previousTiming: current.timingStrategy,
    },
    timingStrategy: 'concise',
    phase: 'editing',
    lastGenerationError: undefined,
  });
  return true;
}

/** Restore only the intended windows; saved audio and subtitle cues stay untouched. */
export function restoreDubNarrationWindows() {
  const current = dubSession.state;
  if (!editingAllowed() || !current.narration?.enabled) return false;
  const rows = compareNarration(current.narration.captions, current.segments);
  if (rows.some((row) => row.start === undefined || row.end === undefined)) return false;
  return commitSegmentEdit(rows.map((row) => ({ ...row.block, start: row.start!, end: row.end! })));
}

/** Native save confirmation is the only source of a destination, never a suggested filename. */
export function recordDubSavedFile(snapshot: DubSession, path: string) {
  if (dubSession.state.jobId !== snapshot.jobId || !path) return;
  patch({ lastExport: { path, savedAt: Date.now() } });
}
/** Called only after a native save reports a written file, never after Cancel. */
export function recordDubExport(snapshot: DubSession, code: string) {
  const current = dubSession.state;
  const key = dubExportRevision(snapshot, code);
  if (current.jobId !== snapshot.jobId || dubExportRevision(current, code) !== key) return;
  patch({ exportedRequestKeys: { ...current.exportedRequestKeys, [code]: key } });
}

/** A listen counts for one generation and the mix published from it. */
export const dubListenedKey = (snapshot: DubSession, code: string) =>
  `${dubGenerationKey(snapshot, snapshot.target, code)}@${snapshot.publishedRevisionByLang?.[code] ?? ''}`;

export function recordDubListened(snapshot: DubSession, code: string, listened: boolean) {
  const current = dubSession.state;
  const key = dubListenedKey(snapshot, code);
  if (current.jobId !== snapshot.jobId || dubListenedKey(current, code) !== key) return;
  patch({ listenedRequestKeys: { ...current.listenedRequestKeys, [code]: listened ? key : '' } });
}

export const setDubProduction = (
  value: Pick<
    DubSession,
    | 'timingStrategy'
    | 'verifySpeech'
    | 'autoFitOverflow'
    | 'voiceMatch'
    | 'narrationWanted'
    | 'sourceLanguage'
    | 'numSpeakers'
    | 'steps'
    | 'guidance'
    | 'speed'
    | 'instruct'
  >,
) => {
  if (['idle', 'editing', 'done'].includes(dubSession.state.phase) && !dubSession.state.recovery)
    patch(value);
};
/** Smart Fit speed limits. An undefined value restores the server default. */
export const setDubFitOptions = (
  value: Partial<Pick<NonNullable<DubSession['fitOptions']>, 'audio_rate_cap' | 'min_audio_rate'>>,
) => {
  if (!['idle', 'editing', 'done'].includes(dubSession.state.phase) || dubSession.state.recovery)
    return;
  const next = { ...dubSession.state.fitOptions, ...value };
  for (const key of Object.keys(value) as (keyof typeof value)[])
    if (value[key] === undefined) delete next[key];
  patch({ fitOptions: Object.keys(next).length ? next : undefined });
};
export const setDubExportPreferences = (value: Partial<DubExportPreferences>) => {
  if (!controller && !cancelling && !dubSession.state.recovery)
    patch({ exportOptions: { ...dubSession.state.exportOptions, ...value } });
};
export const setDubQuality = (quality: DubSession['quality']) => {
  if (['idle', 'editing', 'done'].includes(dubSession.state.phase) && !dubSession.state.recovery)
    patch({ quality, ...(quality === 'agent' ? {} : { agentCli: undefined }) });
};
export const setDubTranslationOptions = (
  value: Pick<
    Partial<DubSession>,
    'autoGlossary' | 'reflectPass' | 'condenseSuggest' | 'dialect' | 'translationInstructions'
  >,
) => {
  if (['idle', 'editing', 'done'].includes(dubSession.state.phase) && !dubSession.state.recovery)
    patch(value);
};
function segmentsForDubTarget(
  segments: DubSegment[],
  code: string | undefined,
  switched: boolean,
  previousCode?: string,
) {
  if (!code && !switched) return segments;
  return segments.map((segment) => {
    const scoped = switched ? withoutActiveQc(segment) : segment;
    if (switched) {
      // Legacy sessions kept one top-level QC mark; keep it with its language.
      if (
        previousCode &&
        !segment.qcByLang?.[previousCode] &&
        Object.keys(QC_MARK_FIELDS(segment)).length
      )
        scoped.qcByLang = { ...segment.qcByLang, [previousCode]: QC_MARK_FIELDS(segment) };
      if (!scoped.translate_errors && scoped.translate_error && previousCode)
        scoped.translate_errors = { [previousCode]: scoped.translate_error };
      scoped.translate_error = code ? scoped.translate_errors?.[code] : undefined;
    }
    const mark = switched && code ? segment.qcByLang?.[code] : undefined;
    if (mark) {
      scoped.qc_flagged = mark.qc_flagged === true;
      if (typeof mark.qc_recognized === 'string') scoped.qc_recognized = mark.qc_recognized;
      if (Number.isFinite(mark.qc_drift)) scoped.qc_drift = mark.qc_drift;
      if (Number.isFinite(mark.qc_measured_start))
        scoped.qc_measured_start = mark.qc_measured_start;
      if (Number.isFinite(mark.qc_measured_end)) scoped.qc_measured_end = mark.qc_measured_end;
    }
    if (!code) return scoped;
    const translated = segment.translations?.[code];
    const next = {
      ...scoped,
      text: dubTextForLanguage(segment, code),
      agent_generated_lang: segment.agent_generated_langs?.includes(code) ? code : undefined,
    };
    // Untouched source words regain their imported caption markup (#2295).
    return typeof translated === 'string' ? withoutCueSource(next) : withOriginalCueSource(next);
  });
}

export const setDubTarget = (target: string, code?: string) => {
  // Narration belongs to its language: keep the old target if it cannot end.
  if (
    dubSession.state.narration?.enabled &&
    target !== dubSession.state.target &&
    !setDubNarrationEnabled(false)
  )
    return;
  return dubSession.setState((current) => ({
    ...current,
    target,
    segments: segmentsForDubTarget(
      current.segments,
      code,
      target !== current.target,
      translationTargetCode(current.target),
    ),
  }));
};
export const setDubMultiTargets = (multiTargets: Array<{ lang: string; code: string }>) => {
  if (!['idle', 'editing', 'done'].includes(dubSession.state.phase) || dubSession.state.recovery)
    return;
  patch({
    multiTargets: multiTargets.filter(
      (item, index, all) =>
        /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)?$/.test(item.code) &&
        item.lang.trim().length > 0 &&
        all.findIndex((candidate) => candidate.code === item.code) === index,
    ),
  });
};
export const useDubSession = () => useStore(dubSession);
/** Reactive mirror of the module-level cancel-in-flight flag. Ephemeral by
 * design: never persisted, so a reload can never wedge the UI disabled. */
export const dubCancelling = new Store(false);
export const useDubCancelling = () => useStore(dubCancelling);
const editHistory = new Store({ undoDepth: 0, redoDepth: 0 });
type CueEditSnapshot = { target: string; segments: DubSegment[] };
const undoStack: CueEditSnapshot[] = [];
const redoStack: CueEditSnapshot[] = [];
const MAX_EDIT_HISTORY = 50;
const EDIT_HISTORY_COALESCE_MS = 800;
let lastHistoryGroup: string | null = null;
let lastHistoryEditAt = 0;
const MERGE_PART_FIELDS = new Set<string>(['text', ...ATTRIBUTION_FIELDS]);
const ATTRIBUTION_FIELD_NAMES = new Set<string>(ATTRIBUTION_FIELDS);
const TRANSLATION_PLAN_INVALIDATING_FIELDS = new Set([
  'text',
  'start',
  'end',
  'speed',
  'target_lang',
]);

const cloneSegments = (segments: DubSegment[]) =>
  segments.map((segment) => ({
    ...segment,
    translations: segment.translations ? { ...segment.translations } : undefined,
    silentTranslationLanguages: segment.silentTranslationLanguages?.slice(),
    agent_generated_langs: segment.agent_generated_langs
      ? [...segment.agent_generated_langs]
      : undefined,
    merge_parts: segment.merge_parts?.map((part) => ({ ...part })),
    merge_parts_original: segment.merge_parts_original?.map((part) => ({
      ...part,
    })),
  }));
const saveCueEdit = (): CueEditSnapshot => {
  const { target, segments } = dubSession.state;
  return { target, segments: cloneSegments(segments) };
};
const restoreCueEdit = (snapshot: CueEditSnapshot) => {
  const { target, segments } = dubSession.state;
  const language = translationTargetCode(target);
  const currentById = new Map(segments.map((segment) => [segment.id, segment]));
  const sharedInputs = [...QC_INVALIDATING_FIELDS].filter((field) => field !== 'text') as Array<
    keyof DubSegment
  >;
  const restored =
    snapshot.target === target
      ? snapshot.segments
      : segmentsForDubTarget(
          snapshot.segments,
          language,
          true,
          translationTargetCode(snapshot.target),
        );
  patch({
    segments: restored.map((segment) => {
      const current = currentById.get(segment.id);
      const next = invalidateQc(segment);
      if (!current?.qcByLang || sharedInputs.some((field) => current[field] !== segment[field]))
        return next;
      const retained = Object.fromEntries(
        Object.entries(current.qcByLang).filter(([code]) => {
          const currentText =
            current.translations?.[code] ??
            (code === language ? current.text : current.text_original);
          const restoredText =
            segment.translations?.[code] ??
            (code === language ? segment.text : segment.text_original);
          return currentText === restoredText;
        }),
      );
      return {
        ...next,
        ...(language ? retained[language] : undefined),
        qcByLang: Object.keys(retained).length ? retained : undefined,
      };
    }),
  });
};
const publishEditHistory = () =>
  editHistory.setState(() => ({
    undoDepth: undoStack.length,
    redoDepth: redoStack.length,
  }));
const editingAllowed = () =>
  !controller &&
  !cancelling &&
  !dubSession.state.recovery &&
  ['editing', 'done'].includes(dubSession.state.phase);

export function switchDubEditingLanguage(next: { lang: string; code: string }): boolean {
  if (!editingAllowed()) return false;
  const { target, multiTargets } = dubSession.state;
  const current = translationTargetCode(target);
  if (next.code === current) return true;
  setDubMultiTargets([
    ...(multiTargets ?? []).filter((item) => item.code !== next.code),
    ...(current ? [{ lang: target, code: current }] : []),
  ]);
  setDubTarget(next.lang, next.code);
  return dubSession.state.target === next.lang;
}
const resetHistoryGroup = () => {
  lastHistoryGroup = null;
  lastHistoryEditAt = 0;
};
const commitSegmentEdit = (next: DubSegment[], historyGroup?: string) => {
  if (!editingAllowed() || next === dubSession.state.segments) return false;
  const now = Date.now();
  const coalesces = Boolean(
    historyGroup &&
    historyGroup === lastHistoryGroup &&
    now - lastHistoryEditAt <= EDIT_HISTORY_COALESCE_MS &&
    undoStack.length,
  );
  if (!coalesces) {
    undoStack.push(saveCueEdit());
    if (undoStack.length > MAX_EDIT_HISTORY) undoStack.shift();
  }
  lastHistoryGroup = historyGroup || null;
  lastHistoryEditAt = historyGroup ? now : 0;
  redoStack.length = 0;
  patch({ segments: next });
  publishEditHistory();
  return true;
};

export const useDubEditHistory = () => useStore(editHistory);
export function clearDubEditHistory() {
  undoStack.length = 0;
  redoStack.length = 0;
  resetHistoryGroup();
  publishEditHistory();
}
export function undoDubEdit() {
  if (!editingAllowed()) return;
  resetHistoryGroup();
  const previous = undoStack.pop();
  if (!previous) return;
  redoStack.push(saveCueEdit());
  restoreCueEdit(previous);
  publishEditHistory();
}
export function redoDubEdit() {
  if (!editingAllowed()) return;
  resetHistoryGroup();
  const next = redoStack.pop();
  if (!next) return;
  undoStack.push(saveCueEdit());
  restoreCueEdit(next);
  publishEditHistory();
}
let controller: AbortController | null = null;
let cancelling = false;
let batchRunId = 0;
const patch = (value: Partial<DubSession>) =>
  dubSession.setState((current) => ({
    ...current,
    ...value,
    // An imported cue whose text no longer matches is dropped for good, so
    // no writer can revive it by landing on equal text later (#2295).
    ...(value.segments
      ? {
          segments: settleCueSources(value.segments).map((segment) => {
            const languages = segment.silentTranslationLanguages;
            if (!languages) return segment;
            const silent = languages.filter((language) => segment.translations?.[language] === '');
            return silent.length === languages.length
              ? segment
              : { ...segment, silentTranslationLanguages: silent.length ? silent : undefined };
          }),
        }
      : {}),
  }));
const QC_INVALIDATING_FIELDS = new Set([
  'text',
  'profile_id',
  'instruct',
  'speed',
  'gain',
  'target_lang',
  'direction',
  'start',
  'end',
]);
const QC_MARK_FIELDS = (segment: DubSegment): DubQcMark => {
  const { qc_drift, qc_flagged, qc_recognized, qc_measured_start, qc_measured_end } = segment;
  const mark: DubQcMark = {
    qc_drift,
    qc_flagged,
    qc_recognized,
    qc_measured_start,
    qc_measured_end,
  };
  for (const key of Object.keys(mark) as (keyof DubQcMark)[])
    if (mark[key] === undefined) delete mark[key];
  return mark;
};
const withoutActiveQc = (segment: DubSegment): DubSegment => {
  const next = { ...segment };
  delete next.qc_drift;
  delete next.qc_flagged;
  delete next.qc_recognized;
  delete next.qc_measured_start;
  delete next.qc_measured_end;
  return next;
};
const invalidateQc = (
  segment: DubSegment,
  language?: string,
  activeLanguage?: string,
): DubSegment => {
  const next = !language || language === activeLanguage ? withoutActiveQc(segment) : { ...segment };
  if (!language) delete next.qcByLang;
  else if (next.qcByLang && Object.hasOwn(next.qcByLang, language)) {
    next.qcByLang = { ...next.qcByLang };
    delete next.qcByLang[language];
  }
  return next;
};
const patchSegment = (
  segment: DubSegment,
  value: Partial<DubSegment>,
  translationLanguage?: string,
) => {
  const fields = Object.keys(value);
  // Any text write (edit, paste) replaces the import's words, even when equal.
  // One that only adds or removes edge space leaves the words, and their cue.
  const edgeSpaceOnly =
    typeof value.text === 'string' &&
    value.text !== segment.text &&
    value.text.trim() === segment.text.trim();
  const base = 'text' in value && !edgeSpaceOnly ? withoutCueSource(segment) : segment;
  const qcFields = fields.filter((field) => QC_INVALIDATING_FIELDS.has(field));
  const qcLanguage = qcFields.every((field) => field === 'text') ? translationLanguage : undefined;
  const activeLanguage = qcLanguage ? translationTargetCode(dubSession.state.target) : undefined;
  const next = qcFields.length
    ? { ...invalidateQc(base, qcLanguage, activeLanguage), ...value, id: segment.id }
    : { ...base, ...value, id: segment.id };
  if (value.translations && next.translate_errors) {
    const errors = { ...next.translate_errors };
    for (const [language, text] of Object.entries(value.translations)) {
      if (text !== segment.translations?.[language]) delete errors[language];
    }
    next.translate_errors = Object.keys(errors).length ? errors : undefined;
    // Removing the last saved failure must not revive the legacy fallback.
    if (!next.translate_errors) delete next.translate_error;
  }
  if (segment.merge_parts && fields.some((field) => MERGE_PART_FIELDS.has(field))) {
    next.merge_parts = undefined;
  }
  // Also after a text edit, which leaves only the original parts.
  if (fields.some((field) => ATTRIBUTION_FIELD_NAMES.has(field)))
    next.merge_parts_original = undefined;
  if (fields.some((field) => TRANSLATION_PLAN_INVALIDATING_FIELDS.has(field))) {
    delete next.plan;
    delete next.rate_ratio;
    delete next.rate_error;
    delete next.translate_error;
    delete next.translate_degraded;
    delete next.translate_literal;
    delete next.translate_critique;
    if (segment.agent_generated_lang && next.agent_generated_langs) {
      const untouched = next.agent_generated_langs.filter(
        (language) => language !== segment.agent_generated_lang,
      );
      next.agent_generated_langs = untouched.length ? untouched : undefined;
    }
    delete next.agent_generated_lang;
  }
  if (fields.some((field) => QC_INVALIDATING_FIELDS.has(field))) {
    delete next.sync_ratio;
    delete next.fit_status;
  }
  return next;
};

export const editDubSegment = (
  id: string,
  value: Partial<DubSegment>,
  options?: { historyGroup?: string; translationLanguage?: string },
) => {
  const current = dubSession.state.segments.find((segment) => segment.id === id);
  if (
    !current ||
    !Object.entries(value).some(([key, item]) => current[key as keyof DubSegment] !== item)
  )
    return;
  commitSegmentEdit(
    dubSession.state.segments.map((segment) =>
      segment.id === id ? patchSegment(segment, value, options?.translationLanguage) : segment,
    ),
    options?.historyGroup,
  );
};

function editingDubTranslation(session: DubSession, code?: string): boolean {
  if (!code) return false;
  const source = (
    session.subtitleTargetLang || dubSourceLanguage(session.sourceLanguage, session.sourceLang)
  )?.toLowerCase();
  // A fresh transcript shows editable source text even with a default target selected.
  return (
    code !== source &&
    (session.tracks.includes(code) ||
      session.segments.some(
        (item) =>
          Object.keys(item.translations ?? {}).length > 0 ||
          Boolean(getDubTranslationError(item, code)),
      ))
  );
}

function dubCueTextPatch(cue: DubSegment, text: string, code?: string, translation = false) {
  if (code && translation) {
    const silent = new Set(cue.silentTranslationLanguages);
    if (text === '') silent.add(code);
    else silent.delete(code);
    const agentLanguages = cue.agent_generated_langs?.filter((language) => language !== code);
    return {
      text,
      translations: { ...cue.translations, [code]: text },
      silentTranslationLanguages: silent.size ? [...silent] : undefined,
      agent_generated_lang:
        cue.agent_generated_lang === code ? undefined : cue.agent_generated_lang,
      agent_generated_langs: agentLanguages?.length ? agentLanguages : undefined,
    };
  }
  return {
    text,
    text_original: text,
    translations: undefined,
    silentTranslationLanguages: undefined,
    agent_generated_lang: undefined,
    agent_generated_langs: undefined,
    translate_error: undefined,
    translate_errors: undefined,
    translation_skipped: undefined,
    translate_degraded: undefined,
    translate_literal: undefined,
    translate_critique: undefined,
  };
}

export function editDubCueText(id: string, text: string) {
  const session = dubSession.state;
  const cue = session.segments.find((item) => item.id === id);
  if (!cue || cue.text === text) return;
  const code = translationTargetCode(session.target);
  const value = dubCueTextPatch(cue, text, code, editingDubTranslation(session, code));
  const translationLanguage = value.translations ? code : undefined;
  editDubSegment(id, value, {
    historyGroup: `text:${translationLanguage || 'source'}:${id}`,
    translationLanguage,
  });
}

export function editDubSegments(ids: ReadonlySet<string>, value: Partial<DubSegment>) {
  if (!ids.size) return;
  const next = dubSession.state.segments.map((segment) =>
    ids.has(segment.id) ? patchSegment(segment, value) : segment,
  );
  if (
    !next.some((segment, index) =>
      Object.keys(value).some(
        (key) =>
          segment[key as keyof DubSegment] !==
          dubSession.state.segments[index][key as keyof DubSegment],
      ),
    )
  )
    return;
  commitSegmentEdit(next);
}

/**
 * Folds one detected speaker into another, for a voice the detection split in
 * two. The moved lines take the other speaker's voice; only lines whose voice
 * changed lose their takes.
 */
export function mergeDubSpeakers(from: string, into: string) {
  if (!from || !into || from === into) return;
  const current = dubSession.state.segments;
  // The kept speaker's voice, Default ('') included: merged lines take it, so
  // one speaker never speaks in two voices. Unknown only if it has no lines.
  const voiceOf = (items: { speaker_id?: string; profile_id?: string }[] | undefined) =>
    items?.find((item) => item.speaker_id === into);
  const target =
    voiceOf(current) ?? current.map((segment) => voiceOf(segment.merge_parts)).find(Boolean);
  const voice = target ? target.profile_id || '' : undefined;
  let changed = false;
  // A merged line keeps who said which part, in its edited and original
  // parts alike; both move to the kept speaker and take its voice, so a later
  // split or edit never brings the removed speaker back.
  const moveParts = (parts: SegmentPart[] | undefined) =>
    parts?.some((part) => part.speaker_id === from)
      ? parts.map((part) =>
          part.speaker_id === from
            ? { ...part, speaker_id: into, ...(voice !== undefined ? { profile_id: voice } : {}) }
            : part,
        )
      : parts;
  const next = current.map((segment) => {
    const parts = moveParts(segment.merge_parts);
    const originalParts = moveParts(segment.merge_parts_original);
    const moves = segment.speaker_id === from;
    if (!moves && parts === segment.merge_parts && originalParts === segment.merge_parts_original)
      return segment;
    changed = true;
    const moved: DubSegment = {
      ...segment,
      merge_parts: parts,
      merge_parts_original: originalParts,
    };
    if (!moves) return moved;
    moved.speaker_id = into;
    if (voice === undefined || voice === (segment.profile_id || '')) return moved;
    const recast = invalidateQc({ ...moved, profile_id: voice });
    delete recast.sync_ratio;
    delete recast.fit_status;
    return recast;
  });
  if (changed) commitSegmentEdit(next);
}

export function assignDubSpeakerProfile(speakerId: string, profileId: string) {
  const current = dubSession.state.segments;
  const assigned = assignSpeakerProfile(current, speakerId, profileId) as DubSegment[];
  let changed = false;
  const next = assigned.map((segment, index) => {
    if (segment === current[index]) return segment;
    changed = true;
    const invalidated = invalidateQc(segment);
    delete invalidated.sync_ratio;
    delete invalidated.fit_status;
    return invalidated;
  });
  if (changed) commitSegmentEdit(next);
}

/** The next unused `Speaker N` label, matching the backend's default
 *  speaker naming (`Speaker 1` when diarization found no one). */
export function nextDubSpeakerId(segments: DubSegment[]): string {
  const taken = new Set(castSpeakers(segments) as string[]);
  let n = taken.size + 1;
  while (taken.has(`Speaker ${n}`)) n += 1;
  return `Speaker ${n}`;
}

/**
 * Move lines to another speaker (#3515, #3419). A line that followed its old
 * speaker's voice (no explicit voice, that speaker's `auto:` clone, or the
 * voice the old speaker is cast with) follows the new speaker's voice; a voice
 * the user picked for that line on purpose stays. Mirrors the backend's
 * re-analysis rebind rule so manual and automatic speaker fixes agree.
 */
export function setDubSegmentsSpeaker(ids: ReadonlySet<string>, speakerId: string) {
  const speaker = speakerId.trim();
  if (!ids.size || !speaker) return;
  const current = dubSession.state.segments;
  // A speaker's cast voice is read the way the casting board shows it (its
  // first row), over every row: excluding the moved rows would lose the cast
  // voice when a whole speaker is selected.
  const castVoice = (name: string) => {
    const row = current.find((segment) => segment.speaker_id === name);
    if (row) return row.profile_id || '';
    const part = current
      .flatMap(
        (segment) => castParts(segment) as Array<{ speaker_id?: string; profile_id?: string }>,
      )
      .find((item) => item.speaker_id === name);
    return part ? part.profile_id || '' : undefined;
  };
  const targetVoice = castVoice(speaker) ?? '';
  let changed = false;
  const next = current.map((segment) => {
    if (!ids.has(segment.id) || segment.speaker_id === speaker) return segment;
    changed = true;
    const oldSpeaker = segment.speaker_id || 'Speaker 1';
    const voice = segment.profile_id || '';
    const followsSpeaker =
      !voice || voice === autoProfileId(oldSpeaker) || voice === castVoice(oldSpeaker);
    return patchSegment(segment, {
      speaker_id: speaker,
      ...(followsSpeaker ? { profile_id: targetVoice || undefined } : {}),
    });
  });
  if (changed) commitSegmentEdit(next);
}

export function replaceDubSegmentTexts(
  updates: ReadonlyArray<{ id: string; text: string }>,
  targetCode?: string,
) {
  if (!updates.length) return 0;
  const session = dubSession.state;
  const byId = new Map(updates.map((update) => [String(update.id), update.text]));
  const translation = editingDubTranslation(session, targetCode);
  let changed = 0;
  const next = session.segments.map((segment) => {
    const text = byId.get(String(segment.id));
    if (text === undefined || text === segment.text) return segment;
    changed += 1;
    const value = dubCueTextPatch(segment, text, targetCode, translation);
    return patchSegment(segment, value, value.translations ? targetCode : undefined);
  });
  if (!changed) return 0;
  return commitSegmentEdit(next) ? changed : 0;
}

export function applyDubTranslationRows(targetCode: string, rows: PasteTranslationRow[]) {
  if (!targetCode || !rows.length) return false;
  const mapped = new Map(
    rows
      .filter((row) => row.matched && typeof row.after === 'string' && row.after.trim())
      .map((row) => [row.id, row.after!.trim()]),
  );
  if (!mapped.size) return false;
  let changed = false;
  const next = dubSession.state.segments.map((segment) => {
    const text = mapped.get(segment.id);
    const failed = getDubTranslationError(segment, targetCode);
    if (!text || (segment.text === text && segment.translations?.[targetCode] === text && !failed))
      return segment;
    changed = true;
    // Accepting replacement text also resolves a failed attempt with identical text.
    const errors = { ...segment.translate_errors };
    delete errors[targetCode];
    return patchSegment(
      segment,
      {
        text,
        translations: { ...segment.translations, [targetCode]: text },
        translate_errors: Object.keys(errors).length ? errors : undefined,
      },
      targetCode,
    );
  });
  return changed ? commitSegmentEdit(next) : false;
}

export function deleteDubSegment(id: string) {
  if (!dubSession.state.segments.some((segment) => segment.id === id)) return;
  commitSegmentEdit(dubSession.state.segments.filter((segment) => segment.id !== id));
}

export function deleteDubSegments(ids: ReadonlySet<string>) {
  if (!ids.size) return;
  const next = dubSession.state.segments.filter((segment) => !ids.has(segment.id));
  if (next.length === dubSession.state.segments.length) return;
  commitSegmentEdit(next);
}

export function skipFailedDubTranslations(target: string) {
  if (!target) return;
  let changed = false;
  const next = dubSession.state.segments.map((segment) => {
    const errors = { ...segment.translate_errors };
    const failed = Boolean(
      errors[target] || (!segment.translate_errors && segment.translate_error),
    );
    if (!failed) return segment;
    changed = true;
    delete errors[target];
    return {
      ...segment,
      translate_error: undefined,
      translate_errors: Object.keys(errors).length ? errors : undefined,
      translation_skipped: true,
    };
  });
  if (changed) commitSegmentEdit(next);
}

/** Dub the transcript as it is: drop translations, keep the original words, and speak them in the source language when it is a known voice language (#3747). */
export function keepDubSourceText(sourceLanguage?: string) {
  const spoken = dubSourceLanguage(sourceLanguage, dubSession.state.sourceLang)?.toLowerCase();
  // Codes such as cmn-Hans are not all lower case, and speech recognition says zh.
  const code = /^zh\b/.test(spoken ?? '')
    ? /hant|tw|hk|mo/.test(spoken!)
      ? 'cmn-hant'
      : 'cmn-hans'
    : spoken;
  const source = TRANSLATION_TARGETS.find((item) => item.code.toLowerCase() === code);
  // Leaving narration brings the captions back, so it has to come before they change.
  if (
    source &&
    source.label !== dubSession.state.target &&
    dubSession.state.narration?.enabled &&
    !setDubNarrationEnabled(false)
  )
    return;
  // The original words are in the source language, whatever a line was set to.
  const spokenHere = <T extends { target_lang?: string }>(line: T): T =>
    source ? { ...line, target_lang: undefined } : line;
  const next = dubSession.state.segments.map((segment) => {
    const text = segment.text_original ?? segment.text;
    const parts = segment.merge_parts_original?.map(spokenHere);
    return {
      ...spokenHere(segment),
      text,
      // A merged line can be split again: its parts hold words and languages too.
      merge_parts: parts,
      merge_parts_original: parts,
      translations: undefined,
      translate_error: undefined,
      translate_errors: undefined,
      translate_degraded: undefined,
      agent_generated_lang: undefined,
      translation_skipped: true,
    };
  });
  if (!next.length) return;
  commitSegmentEdit(next);
  // Extra target languages would translate the restored words again.
  patch({ multiTargets: [] });
  if (source) setDubTarget(source.label, source.code);
}

export function restoreDubSegments() {
  let changed = false;
  const next = dubSession.state.segments.map((segment) => {
    const text = segment.text_original ?? segment.text;
    if (
      text === segment.text &&
      !segment.translate_error &&
      !segment.translate_degraded &&
      !segment.translation_skipped
    ) {
      // Already reads as the original (e.g. edited away and back): restoring
      // still brings back its imported cue and formatting.
      if (!segment.text_original) return segment;
      const revived = withOriginalCueSource(segment);
      if (revived !== segment) changed = true;
      return revived;
    }
    changed = true;
    return withOriginalCueSource(
      patchSegment(segment, {
        text,
        translate_error: undefined,
        translate_degraded: undefined,
        translation_skipped: undefined,
      }),
    );
  });
  if (changed) commitSegmentEdit(next);
}

export function insertDubSegment(id: string) {
  const segments = dubSession.state.segments;
  const index = segments.findIndex((segment) => segment.id === id);
  if (index < 0) return;
  const previous = segments[index];
  const slot = insertionSlot(previous, segments[index + 1]);
  const created: DubSegment = {
    id: nextSegmentId(
      segments.map((segment) => segment.id),
      previous.id,
    ),
    start: slot.start,
    end: slot.end,
    text: '',
    text_original: '',
  };
  for (const field of ['speaker_id', 'profile_id', 'target_lang'] as const) {
    if (previous[field] !== undefined) created[field] = previous[field];
  }
  commitSegmentEdit([...segments.slice(0, index + 1), created, ...segments.slice(index + 1)]);
}

const trimmedTextRange = (text: string, from: number, to: number) => {
  const raw = text.slice(from, to);
  return {
    from: from + raw.length - raw.trimStart().length,
    to: from + raw.trimEnd().length,
    text: raw.trim(),
  };
};

/**
 * A resize sets a row's speed to `original_duration` over its new length (see
 * commitMoveResize). A split or merge changes the length without a resize, so
 * restate that baseline from the speed the row keeps. Otherwise the next
 * resize divides the old row's length by the new one and replaces the speed.
 */
const rebaseResizeSpeed = (segment: DubSegment): DubSegment =>
  segment.original_duration === undefined
    ? segment
    : { ...segment, original_duration: (segment.speed ?? 1) * (segment.end - segment.start) };

export function splitDubSegment(id: string, cursorPosition: number) {
  const segments = dubSession.state.segments;
  const index = segments.findIndex((segment) => segment.id === id);
  if (index < 0) return;
  const segment = segments[index];
  const text = segment.text || '';
  if (text.length < 2) return;
  const position = Math.max(1, Math.min(cursorPosition, text.length - 1));
  const midpoint = segment.start + (segment.end - segment.start) * (position / text.length);
  const parts = partsFor(segment);
  const leftRange = trimmedTextRange(text, 0, position);
  const rightRange = trimmedTextRange(text, position, text.length);
  if (!leftRange.text || !rightRange.text) return;
  const left = invalidateQc(
    applyAttribution(
      {
        ...segment,
        id: `${segment.id}_a`,
        text: leftRange.text,
        text_original: leftRange.text,
        end: midpoint,
        translations: undefined,
        agent_generated_lang: undefined,
        agent_generated_langs: undefined,
        merge_parts: keepParts(clipParts(parts, leftRange.from, leftRange.to)),
        merge_parts_original: keepParts(clipParts(parts, leftRange.from, leftRange.to)),
      },
      attributionAt(parts, leftRange.from),
    ) as DubSegment,
  );
  const right = invalidateQc(
    applyAttribution(
      {
        ...segment,
        id: `${segment.id}_b`,
        text: rightRange.text,
        text_original: rightRange.text,
        start: midpoint,
        translations: undefined,
        agent_generated_lang: undefined,
        agent_generated_langs: undefined,
        merge_parts: keepParts(clipParts(parts, rightRange.from, rightRange.to)),
        merge_parts_original: keepParts(clipParts(parts, rightRange.from, rightRange.to)),
      },
      attributionAt(parts, rightRange.from),
    ) as DubSegment,
  );
  commitSegmentEdit([
    ...segments.slice(0, index),
    rebaseResizeSpeed(left),
    rebaseResizeSpeed(right),
    ...segments.slice(index + 1),
  ]);
}

/** Merges two neighbours; returns the surviving row's id (the earlier one), or
 * undefined when the merge is refused. */
export function mergeDubSegment(
  id: string,
  direction: 'prev' | 'next' = 'next',
): string | undefined {
  const segments = dubSession.state.segments;
  const selected = segments.findIndex((segment) => segment.id === id);
  const index = direction === 'prev' ? selected - 1 : selected;
  if (selected < 0 || index < 0 || index >= segments.length - 1) return undefined;
  const first = segments[index];
  const second = segments[index + 1];
  const translations: Record<string, string> = {};
  for (const language of Object.keys(first.translations || {})) {
    if (typeof second.translations?.[language] === 'string')
      translations[language] =
        `${first.translations![language]} ${second.translations[language]}`.trim();
  }
  const merged: DubSegment = invalidateQc({
    ...first,
    source_ids:
      first.source_ids || second.source_ids
        ? [...new Set([...(first.source_ids || []), ...(second.source_ids || [])])]
        : undefined,
    text: `${first.text || ''} ${second.text || ''}`.trim(),
    text_original:
      `${first.text_original || first.text || ''} ${second.text_original || second.text || ''}`.trim(),
    end: second.end,
    translations: Object.keys(translations).length ? translations : undefined,
    agent_generated_lang: undefined,
    agent_generated_langs: undefined,
    merge_parts: mergedParts(first, second),
    merge_parts_original: mergedOriginalParts(first, second),
  });
  return commitSegmentEdit([
    ...segments.slice(0, index),
    rebaseResizeSpeed(merged),
    ...segments.slice(index + 2),
  ]) === false
    ? undefined
    : first.id;
}

export function moveResizeDubSegment(
  id: string,
  timing: { start: number; end: number },
  mode?: 'start' | 'end' | 'move',
) {
  const segments = dubSession.state.segments;
  const segment = segments.find((item) => item.id === id);
  if (
    !segment ||
    !Number.isFinite(timing.start) ||
    !Number.isFinite(timing.end) ||
    timing.start < 0 ||
    timing.end <= timing.start ||
    (segment.start === timing.start && segment.end === timing.end)
  )
    return;
  commitSegmentEdit(
    segments.map((item) =>
      item.id === id
        ? invalidateQc({
            ...(commitMoveResize(item, timing, { preservePrecision: true, mode }) as DubSegment),
            agent_generated_lang: undefined,
            agent_generated_langs: undefined,
          })
        : item,
    ),
  );
}

export function applyDubQc(
  language: string,
  results: Array<{
    seg_id: string;
    drift: number;
    flagged: boolean;
    recognized_text: string;
    measured_start?: number | null;
    measured_end?: number | null;
  }>,
) {
  const byId = new Map(results.map((result) => [String(result.seg_id), result]));
  const active = translationTargetCode(dubSession.state.target) === language;
  patch({
    segments: dubSession.state.segments.map((segment) => {
      const result = byId.get(String(segment.id));
      if (!result) return segment;
      const mark: DubQcMark = {
        qc_drift: result.drift,
        qc_flagged: result.flagged,
        qc_recognized: result.recognized_text,
        qc_measured_start: result.measured_start ?? undefined,
        qc_measured_end: result.measured_end ?? undefined,
      };
      return {
        ...segment,
        ...(active ? mark : undefined),
        qcByLang: { ...segment.qcByLang, [language]: mark },
      };
    }),
  });
}
interface TaskDiagnosticProof {
  consent: DiagnosticConsentObservation;
  taskId: string;
  baseline?: Promise<{ sequence: number; timestamp: number } | null>;
}
class DubTaskEventError extends Error {
  readonly observed = observeDiagnosticConsent();
  constructor(
    message: string,
    readonly proof: TaskDiagnosticProof | null,
    readonly eventKey: string,
    readonly error_code: string,
    /** The backend already reported this failure, or expected it. */
    readonly diagnosticHandled: boolean,
  ) {
    super(message);
  }
}
function taskFailureCode(event: TaskEvent): string {
  const code = typeof event.error_code === 'string' ? event.error_code.toUpperCase() : '';
  return diagnosticPolicy.error_codes.includes(code) ? code : 'UNKNOWN';
}
function taskFailureKey(event: TaskEvent): string {
  // A closed technical key only: never retain event messages or raw payloads
  // while waiting for persisted evidence. Ambiguous matches fail closed below.
  return JSON.stringify([
    event.type,
    taskFailureCode(event),
    typeof event.error_class === 'string' &&
    diagnosticPolicy.error_types.includes(event.error_class)
      ? event.error_class
      : 'OtherError',
    typeof event.stage === 'string' && diagnosticPolicy.stages.includes(event.stage)
      ? event.stage
      : 'other',
  ]);
}
interface PersistedTaskEvents {
  job: { id: string; status: string; created_at: number; updated_at: number };
  events: { seq: number; created_at: number; payload: string }[];
  event_watermark?: { seq: number; created_at: number | null };
}
function taskDiagnosticProof(
  taskId: string,
  consent: DiagnosticConsentObservation | null,
): TaskDiagnosticProof | null {
  return consent ? { taskId, consent } : null;
}
function resumedTaskDiagnosticProof(
  taskId: string,
  signal: AbortSignal,
): TaskDiagnosticProof | null {
  const consent = observeDiagnosticConsent();
  if (!consent) return null;
  // This is concurrent with the stream, never a prerequisite for showing its
  // result. Sequence evidence avoids trusting synchronized client/server clocks.
  const baseline = apiJson<PersistedTaskEvents>(
    '/jobs/' + encodeURIComponent(taskId) + '/events?limit=2000',
    { signal: AbortSignal.any([signal, AbortSignal.timeout(2000)]) },
  )
    .then((saved) => {
      if (
        !diagnosticConsentStillCurrent(consent) ||
        saved.job?.id !== taskId ||
        !['pending', 'running'].includes(saved.job.status) ||
        !Array.isArray(saved.events)
      )
        return null;
      const watermark = saved.event_watermark;
      const visibleSequence = Math.max(0, ...saved.events.map((event) => event.seq));
      // Missing old-server metadata cannot prove that a capped page is history's tail.
      if (
        !watermark ||
        !Number.isSafeInteger(watermark.seq) ||
        watermark.seq < visibleSequence ||
        !Number.isSafeInteger(visibleSequence) ||
        (watermark.seq > 0 && !Number.isFinite(watermark.created_at))
      )
        return null;
      const sequence = watermark.seq;
      const timestamp = Math.max(
        saved.job.created_at,
        saved.job.updated_at,
        watermark.created_at ?? 0,
        ...saved.events.map((event) => event.created_at),
      );
      return Number.isSafeInteger(sequence) && Number.isFinite(timestamp)
        ? { sequence, timestamp }
        : null;
    })
    .catch(() => null);
  return { taskId, consent, baseline };
}
function reportTaskDiagnostic(
  error: DubTaskEventError,
  signal: AbortSignal,
  category: 'generation_failed' | 'operation_failed',
  stage: 'transcription' | 'translation' | 'dub',
) {
  // Copy only local provenance; do not retain the exception across metadata IO.
  const { proof, observed, eventKey } = error;
  if (!proof || !diagnosticConsentStillCurrent(proof.consent)) return;
  const prepared = prepareDiagnosticException(error, category, stage, observed);
  if (
    !prepared ||
    !observed ||
    observed.revision !== proof.consent.revision ||
    observed.grantEpoch !== proof.consent.grantEpoch ||
    !diagnosticConsentStillCurrent(observed)
  )
    return;
  const verify = async () => {
    if (proof.baseline) {
      const baseline = await proof.baseline;
      if (
        !baseline ||
        !diagnosticConsentStillCurrent(proof.consent) ||
        !diagnosticConsentStillCurrent(observed)
      )
        return false;
      const saved = await apiJson<PersistedTaskEvents>(
        '/jobs/' +
          encodeURIComponent(proof.taskId) +
          '/events?after_seq=' +
          baseline.sequence +
          '&limit=2000',
        { signal: AbortSignal.any([signal, AbortSignal.timeout(2000)]) },
      );
      if (saved.job?.id !== proof.taskId || !Array.isArray(saved.events)) return false;
      const matching = saved.events.filter((record) => {
        const payload = parseSSELine(
          'data:' +
            record.payload
              .split('\n')
              .filter((line) => line.startsWith('data:'))
              .map((line) => line.slice(5).trimStart())
              .join('\n'),
        );
        if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return false;
        const name = record.payload
          .split('\n')
          .find((line) => line.startsWith('event:'))
          ?.slice(6)
          .trim();
        const object = payload as TaskEvent;
        return taskFailureKey({ ...object, type: name || object.type || 'message' }) === eventKey;
      });
      // Ambiguous repeated errors are not evidence that the observed one is new.
      if (
        matching.length !== 1 ||
        !Number.isSafeInteger(matching[0].seq) ||
        matching[0].seq <= baseline.sequence ||
        !Number.isFinite(matching[0].created_at) ||
        matching[0].created_at < baseline.timestamp
      )
        return false;
    }
    return (
      !signal.aborted &&
      diagnosticConsentStillCurrent(proof.consent) &&
      diagnosticConsentStillCurrent(observed)
    );
  };
  void verify()
    .then((fresh) => {
      if (fresh) capturePreparedDiagnostic(prepared);
    })
    .catch(() => {});
}
type ObserveDiagnosticRequest = () => DiagnosticConsentObservation | null;
async function run(
  phase: DubSession['phase'],
  work: (signal: AbortSignal, observeRequest: ObserveDiagnosticRequest) => Promise<void>,
): Promise<boolean> {
  if (controller || cancelling) return false;
  const active = new AbortController();
  controller = active;
  patch({
    phase,
    error: null,
    failedPhase: undefined,
    failure: null,
    inputIssue: null,
    event: null,
    asrModelMissing: null,
  });
  const reportPhase =
    phase === 'preparing'
      ? 'prepare'
      : phase === 'translating'
        ? 'translate'
        : phase === 'generating'
          ? 'generate'
          : null;
  if (reportPhase) recordActionBreadcrumb(`dub:${reportPhase}:start`);
  let diagnosticConsent = observeDiagnosticConsent();
  const observeRequest = () => (diagnosticConsent = observeDiagnosticConsent());
  try {
    await work(active.signal, observeRequest);
    if (reportPhase) recordActionBreadcrumb(`dub:${reportPhase}:complete`);
    return true;
  } catch (error) {
    if (reportPhase)
      recordActionBreadcrumb(`dub:${reportPhase}:${active.signal.aborted ? 'cancel' : 'error'}`);
    const inputIssue =
      !active.signal.aborted && (phase === 'preparing' || phase === 'transcribing')
        ? dubInputIssue(error, dubSession.state.failure)
        : null;
    if (
      !active.signal.aborted &&
      !inputIssue &&
      !(error instanceof DubLocalValidationError) &&
      !(error instanceof DubAsrModelMissingError) &&
      !(error instanceof Error && error.name === 'AbortError')
    ) {
      const category = phase === 'generating' ? 'generation_failed' : 'operation_failed';
      const stage =
        phase === 'transcribing'
          ? 'transcription'
          : phase === 'translating'
            ? 'translation'
            : 'dub';
      if (error instanceof DubTaskEventError)
        reportTaskDiagnostic(error, active.signal, category, stage);
      else captureDiagnosticException(error, category, stage, diagnosticConsent);
    }
    if (inputIssue) {
      // The same file fails the same way on every retry: show it on the file
      // row as a choose-another-file prompt, not as a recoverable failure.
      patch({ error: null, failure: null, inputIssue });
    } else if (!active.signal.aborted) {
      // Preparing can transition into transcription before the enclosing operation returns.
      const currentPhase = dubSession.state.phase;
      const failedPhase = ['idle', 'editing', 'done'].includes(currentPhase) ? phase : currentPhase;
      const translationError = phase === 'translating' ? describeDubTranslationError(error) : null;
      if (error instanceof DubAsrModelMissingError)
        patch({ error: null, asrModelMissing: error.payload, failedPhase });
      else if (translationError) patch({ error: translationError, failedPhase });
      else
        patch({
          error: error instanceof Error ? error.message : String(error),
          failedPhase,
        });
    }
    const current = dubSession.state;
    // A lost stream does not mean the backend stopped. Keep the task recoverable
    // until its terminal event or confirmed cancellation, including before reload.
    const recovery = inputIssue
      ? null
      : current.taskId && (current.phase === 'preparing' || current.phase === 'generating')
        ? current.phase
        : current.recovery;
    patch({ phase: current.segments.length ? 'editing' : 'idle', recovery });
    return false;
  } finally {
    if (controller === active) controller = null;
  }
}
function taskEvent(
  event: TaskEvent,
  terminal: string,
  task?: { proof: TaskDiagnosticProof | null },
) {
  patch({ event });
  if (event.type === 'error' || event.type === 'cancelled') {
    patch({ taskId: null, recovery: null });
    if (event.type === 'cancelled') throw new DOMException('Cancelled', 'AbortError');
    if (event.error === 'asr_model_missing' || event.error === ASR_DISABLED)
      throw new DubAsrModelMissingError(event as unknown as AsrModelMissing);
    const failure = publicFailureFromEvent(event, 'Task failed');
    patch({ failure });
    const message = `${failure.stage ? failure.stage + ': ' : ''}${failure.reason}`;
    if (task)
      throw new DubTaskEventError(
        message,
        task.proof,
        taskFailureKey(event),
        taskFailureCode(event),
        event.diagnostic_handled === true,
      );
    // Request streams (transcription) say when the backend already reported it.
    throw Object.assign(new Error(message), {
      diagnosticHandled: event.diagnostic_handled === true,
    });
  }
  return event.type === terminal;
}
async function transcribeJob(
  jobId: string,
  signal: AbortSignal,
  observeRequest: ObserveDiagnosticRequest,
) {
  const finishActivity = beginAppActivity('transcription');
  recordActionBreadcrumb('dub:transcribe:start');
  try {
    await readTranscript(jobId, signal, observeRequest);
    patch({ recovery: null });
    recordActionBreadcrumb('dub:transcribe:complete');
  } catch (error) {
    recordActionBreadcrumb(signal.aborted ? 'dub:transcribe:cancel' : 'dub:transcribe:error');
    // ASR is request-scoped rather than a replayable task. Explicit Retry uses
    // the already prepared media; never restart it automatically after reload.
    if (!signal.aborted) patch({ recovery: 'transcribing' });
    throw error;
  } finally {
    finishActivity();
  }
}
/** Show what transcription fell back to: diarization, and speakers without a source voice (#3419). */
export function announceTranscriptWarning(event: TaskEvent) {
  const speakers = Array.isArray(event.fallback_speakers)
    ? event.fallback_speakers.filter((speaker): speaker is string => typeof speaker === 'string')
    : [];
  if (speakers.length) {
    toast.warning(tr('dub.voice_fallback_default', { speakers: speakers.join(', ') }));
    return;
  }
  if (typeof event.detail === 'string' && event.detail) toast.warning(event.detail);
}
async function readTranscript(
  jobId: string,
  signal: AbortSignal,
  observeRequest: ObserveDiagnosticRequest,
) {
  patch({ phase: 'transcribing', taskId: null });
  let receivedTranscript = false;
  observeRequest();
  await consumeTaskStream(
    '/dub/transcribe-stream/' +
      encodeURIComponent(jobId) +
      (dubSession.state.numSpeakers ? '?num_speakers=' + dubSession.state.numSpeakers : ''),
    (event) => {
      if (event.type === 'warning') announceTranscriptWarning(event);
      if (event.type === 'final') {
        receivedTranscript = true;
        const raw = Array.isArray(event.segments) ? (event.segments as DubSegment[]) : [];
        const segments = raw.map((segment, index) => ({
          ...segment,
          id: String(segment.id ?? index),
          text_original: segment.text_original || segment.text || '',
        }));
        const clones = (event.cast_sources || event.speaker_clones || {}) as Record<
          string,
          unknown
        >;
        clearDubEditHistory();
        patch({
          segments: applySpeakerCloneDefaults(segments, clones),
          sourceLang: String(event.source_lang || ''),
        });
      }
      return taskEvent(event, 'done');
    },
    signal,
  );
  if (!receivedTranscript) throw new Error('Transcription ended without its result');
  patch({ phase: 'editing' });
}

async function useDownloadedCaptions(
  jobId: string,
  signal: AbortSignal,
  observeRequest: ObserveDiagnosticRequest,
) {
  observeRequest();
  const result = await apiJson<{
    segments: DubSegment[];
    source_lang?: string;
    caption_lang?: string;
  }>('/dub/use-downloaded-captions/' + encodeURIComponent(jobId), {
    method: 'POST',
    signal,
  });
  const segments = result.segments.map((segment, index) => ({
    ...segment,
    id: String(segment.id ?? index),
    text_original: segment.text_original || segment.text || '',
  }));
  clearDubEditHistory();
  patch({
    segments,
    sourceLang: String(result.source_lang || ''),
    phase: 'editing',
    taskId: null,
    recovery: null,
    event: { type: 'captions', language: result.caption_lang || '' },
  });
}

/** The SRT chosen with a media upload, kept for that job until it imports: a
 * preparation stream that drops can then resume into the import. A reload
 * loses the File; the project then asks for the SRT again. */
let stagedSubtitles: {
  jobId: string;
  file: File;
  profileId?: string;
  translatedCaptions?: File;
} | null = null;

async function finishPreparation(
  jobId: string,
  taskId: string,
  signal: AbortSignal,
  proof: TaskDiagnosticProof | null,
  observeRequest: ObserveDiagnosticRequest,
  subtitles?: File,
  profileId?: string,
) {
  let hasDownloadedCaptions = false;
  observeRequest();
  await consumeTaskStream(
    '/tasks/stream/' + encodeURIComponent(taskId),
    (event) => {
      if (Number.isFinite(event.duration) && Number(event.duration) > 0)
        patch({ duration: Number(event.duration) });
      if (event.type === 'download_done' && typeof event.title === 'string' && event.title.trim())
        patch({ filename: event.title });
      if (Array.isArray(event.youtube_subs) && event.youtube_subs.length > 0)
        hasDownloadedCaptions = true;
      // Tell the user now, not at export, that the dub will be speech only.
      if (
        (event.type === 'demucs_done' || event.type === 'cached') &&
        event.has_bg === false &&
        !event.skipped &&
        dubSession.state.separateBackground !== false
      )
        toast.warning(tr('dub.bg_separation_failed'));
      return taskEvent(event, 'ready', { proof });
    },
    signal,
  );
  // The media is prepared: nothing of this task is left to replay, so a later
  // import failure retries the import, never the finished preparation.
  patch({ taskId: null, recovery: null });
  const staged = stagedSubtitles?.jobId === jobId ? stagedSubtitles : null;
  const pairedSubtitles = subtitles ?? staged?.file;
  if (pairedSubtitles) {
    await loadDubSubtitles(
      pairedSubtitles,
      signal,
      profileId ?? staged?.profileId,
      {
        subtitlesInTarget: Boolean(dubSession.state.subtitleTargetLang),
        translatedCaptions: staged?.translatedCaptions,
      },
      observeRequest,
    );
    if (stagedSubtitles?.jobId === jobId) stagedSubtitles = null;
    return;
  }
  if (dubSession.state.skipTranscription) {
    // A resumed upload must never silently transcribe when its SRT File is gone;
    // the project asks for the SRT again and imports it without ASR.
    patch({ phase: 'editing', taskId: null, recovery: null });
    return;
  }
  if (hasDownloadedCaptions) {
    try {
      await useDownloadedCaptions(jobId, signal, observeRequest);
      return;
    } catch (error) {
      if (signal.aborted) throw error;
      // A missing, malformed, or stale caption track must not strand the job.
      // The ordinary ASR path remains the transparent fallback.
    }
  }
  await transcribeJob(jobId, signal, observeRequest);
}

export async function uploadDub(
  file: File,
  subtitles?: File,
  profileId?: string,
  options?: DubInputOptions,
) {
  if (controller || cancelling || dubSession.state.recovery) return false;
  // Subtitles in the target language need a target that resolves, checked
  // before the open project is replaced; otherwise they would import as source.
  const subtitleTarget =
    subtitles && options?.subtitlesInTarget
      ? translationTargetCode(dubSession.state.target)
      : undefined;
  if (
    subtitles &&
    ((options?.subtitlesInTarget && !subtitleTarget) ||
      (options?.translatedCaptions && !translationTargetCode(dubSession.state.target)))
  )
    throw new Error(tr('languagePicker.chooseSupported'));
  // Validate replacement subtitles before discarding the open project: a
  // rejected SRT must leave the current work (and its undo history) intact.
  if (subtitles && file.size > 0) {
    const validation = new FormData();
    validation.set('file', subtitles);
    if (options?.translatedCaptions) validation.set('translated', options.translatedCaptions);
    await apiJson('/dub/validate-srt', { method: 'POST', body: validation });
    if (controller || cancelling || dubSession.state.recovery) return false;
  }
  recordActionBreadcrumb('dub:upload');
  clearDubEditHistory();
  const jobId = crypto.randomUUID();
  const inputType =
    file.type.startsWith('audio/') || /\.(wav|mp3|m4a|flac|ogg|aac)$/i.test(file.name)
      ? 'audio'
      : 'video';
  dubSession.setState((current) => ({
    ...initial,
    target: current.target,
    multiTargets: current.multiTargets,
    quality: current.quality,
    agentCli: current.agentCli,
    autoGlossary: current.autoGlossary,
    reflectPass: current.reflectPass,
    condenseSuggest: current.condenseSuggest,
    dialect: current.dialect,
    translationInstructions: current.translationInstructions,
    timingStrategy: current.timingStrategy,
    verifySpeech: current.verifySpeech,
    autoFitOverflow: current.autoFitOverflow,
    voiceMatch: current.voiceMatch,
    sourceLanguage: current.sourceLanguage,
    numSpeakers: current.numSpeakers,
    fitOptions: current.fitOptions,
    steps: current.steps,
    guidance: current.guidance,
    speed: current.speed,
    instruct: current.instruct,
    jobId,
    filename: file.name,
    inputType,
    inputIssue: file.size === 0 ? 'empty' : null,
    skipTranscription: Boolean(subtitles),
    separateBackground: options?.separateBackground !== false,
    narrationWanted: options?.narrationWanted === true,
    exportOptions: { preserveBg: options?.separateBackground !== false },
    subtitleTargetLang: subtitleTarget,
  }));
  // An empty file has nothing to upload; the file row asks for another one.
  if (file.size === 0) return false;
  return run('preparing', async (signal, observeRequest) => {
    const body = new FormData();
    body.set('video', file);
    body.set('job_id', jobId);
    body.set('input_type', inputType);
    body.set('separate_background', String(options?.separateBackground !== false));
    if (dubSession.state.sourceLanguage) body.set('source_lang', dubSession.state.sourceLanguage);
    const consent = observeRequest();
    const upload = await apiJson<{ job_id: string; task_id: string }>('/dub/upload', {
      method: 'POST',
      body,
      signal,
    });
    patch({ jobId: upload.job_id, taskId: upload.task_id });
    stagedSubtitles = subtitles
      ? {
          jobId: upload.job_id,
          file: subtitles,
          profileId,
          translatedCaptions: options?.translatedCaptions,
        }
      : null;
    await finishPreparation(
      upload.job_id,
      upload.task_id,
      signal,
      taskDiagnosticProof(upload.task_id, consent),
      observeRequest,
      subtitles,
      profileId,
    );
  });
}
async function prepareAndTranscribe(
  job: { job_id: string; task_id: string },
  signal: AbortSignal,
  consent: DiagnosticConsentObservation | null,
  observeRequest: ObserveDiagnosticRequest,
) {
  patch({ jobId: job.job_id, taskId: job.task_id });
  await finishPreparation(
    job.job_id,
    job.task_id,
    signal,
    taskDiagnosticProof(job.task_id, consent),
    observeRequest,
  );
}
export function isDubUrl(value: string) {
  try {
    return ['http:', 'https:'].includes(new URL(value.trim()).protocol);
  } catch {
    return false;
  }
}
export async function ingestDubUrl(value: string, cookieFile?: File, fetchSubs = false) {
  if (controller || cancelling || dubSession.state.recovery || !isDubUrl(value)) return;
  recordActionBreadcrumb('dub:ingest-url');
  clearDubEditHistory();
  const url = value.trim();
  const jobId = crypto.randomUUID();
  dubSession.setState((current) => ({
    ...initial,
    target: current.target,
    multiTargets: current.multiTargets,
    quality: current.quality,
    agentCli: current.agentCli,
    autoGlossary: current.autoGlossary,
    reflectPass: current.reflectPass,
    condenseSuggest: current.condenseSuggest,
    dialect: current.dialect,
    translationInstructions: current.translationInstructions,
    timingStrategy: current.timingStrategy,
    verifySpeech: current.verifySpeech,
    autoFitOverflow: current.autoFitOverflow,
    voiceMatch: current.voiceMatch,
    sourceLanguage: current.sourceLanguage,
    numSpeakers: current.numSpeakers,
    fitOptions: current.fitOptions,
    steps: current.steps,
    guidance: current.guidance,
    speed: current.speed,
    instruct: current.instruct,
    jobId,
    filename: url,
    inputType: 'video',
  }));
  await run('preparing', async (signal, observeRequest) => {
    if (
      cookieFile &&
      !(window.location.protocol === 'app:' && window.location.hostname === 'voicestudio') &&
      !_cookieTransportAllowed('/api')
    )
      throw new DubLocalValidationError('DUB_COOKIE_TRANSPORT');
    if (cookieFile && cookieFile.size > MAX_COOKIE_EXPORT_BYTES)
      throw new DubLocalValidationError('DUB_COOKIE_TOO_LARGE');
    const cookieText = cookieFile ? await cookieFile.text() : undefined;
    const consent = observeRequest();
    const job = await apiJson<{ job_id: string; task_id: string }>('/dub/ingest-url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal,
      body: JSON.stringify({
        url,
        job_id: jobId,
        source_lang: dubSession.state.sourceLanguage,
        cookie_file: cookieText,
        fetch_subs: fetchSubs,
      }),
    });
    await prepareAndTranscribe(job, signal, consent, observeRequest);
  });
}

/** Lines a failed agent translation had finished, kept so Retry does not redo them.
 * Keyed by request, so a later language of the same run leaves a failed one's lines alone. */
const agentResume = new Map<
  string,
  { jobId: string; texts: Map<string, { source: string; seconds: number; text: string }> }
>();

async function runLocalTranslationAgent(
  request: DubAgentTranslationRequest,
  signal: AbortSignal,
  retry?: () => Promise<unknown>,
): Promise<DubAgentTranslationResult> {
  const bridge = window.voicestudio?.repair;
  if (!bridge?.translate) throw new Error('LOCAL_TRANSLATION_AGENT_UNAVAILABLE');
  const stop = () => void bridge.stopTranslation().catch(() => {});
  if (signal.aborted) {
    stop();
    throw new DOMException('Cancelled', 'AbortError');
  }
  const jobId = dubSession.state.jobId || '';
  const total = request.segments.length;
  const texts = new Map<string, string>();
  // Anything that changes what the agent is asked makes the earlier lines stale.
  const resumeKey =
    request.purpose === 'translate'
      ? JSON.stringify([
          jobId,
          request.agent,
          request.sourceLanguage,
          request.targetLanguage,
          request.dialect,
          request.translationInstructions,
          request.glossary,
        ])
      : null;
  const kept = resumeKey ? agentResume.get(resumeKey)?.texts : null;
  if (resumeKey) agentResume.delete(resumeKey);
  // Batches finish in order, so what was kept is the start of the script.
  let from = 0;
  while (kept && from < total) {
    const segment = request.segments[from];
    const row = kept.get(segment.id);
    // The agent wrote each line for its slot, so a resized line is asked again.
    if (!row || row.source !== segment.sourceText || row.seconds !== segment.end - segment.start)
      break;
    texts.set(segment.id, row.text);
    from += 1;
  }
  // A full set means the failure came after the agent: ask again from the start.
  if (from === total) {
    texts.clear();
    from = 0;
  }
  const rows = () =>
    request.segments.map((segment) => ({
      id: segment.id,
      source: segment.sourceText,
      text: texts.get(segment.id),
    }));
  const id = startTranslationRun({
    jobId,
    agent: request.agent,
    target: request.targetLanguage,
    purpose: request.purpose,
    retry,
    rows: rows(),
    ...(from ? { resumed: from } : {}),
  });
  const unsubscribe = bridge.onTranslationEvent?.((event) => {
    if (event.requestId === id) appendTranslationLog(id, event.text);
  });
  signal.addEventListener('abort', stop, { once: true });
  try {
    // One call per batch: each answer is lines really done, which is the only
    // honest progress an agent CLI can give.
    const batches = agentBatches(request.segments.slice(from));
    for (const batch of batches) {
      if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
      const to = from + batch.length;
      updateTranslationRun(id, { active: { from, to } });
      if (batches.length > 1) appendTranslationLog(id, `[${from + 1}–${to} / ${total}]` + '\n');
      // A rewrite for timing stands on its own line; a translation reads on from the last.
      const context =
        request.purpose === 'translate'
          ? request.segments.slice(Math.max(0, from - AGENT_CONTEXT), from).map((segment) => ({
              sourceText: segment.sourceText.slice(0, AGENT_CONTEXT_CHARS),
              text: (texts.get(segment.id) || '').slice(0, AGENT_CONTEXT_CHARS),
            }))
          : [];
      const result = await bridge.translate({
        ...request,
        segments: batch,
        ...(context.length ? { context } : {}),
        requestId: id,
      });
      if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
      for (const row of result.translations) texts.set(row.id, row.text);
      from = to;
      updateTranslationRun(id, { active: undefined, rows: rows() });
      // The Dubbing footer reads the same count when the dock is not on screen.
      if (request.purpose === 'translate')
        patch({
          event: {
            type: 'progress',
            current: Math.min(from, total - 1),
            total,
            percent: (from / total) * 100,
            text: result.translations.at(-1)?.text,
          },
        });
    }
    finishTranslationRun(id, 'complete');
    return {
      agent: request.agent,
      translations: request.segments.map((segment) => ({
        id: segment.id,
        text: texts.get(segment.id)!,
      })),
    };
  } catch (error) {
    // A cancel is the user asking for a fresh attempt; a failure is not.
    if (resumeKey && texts.size && !signal.aborted) {
      // Only the open project can be retried, so another job's lines are dead weight.
      for (const [key, entry] of agentResume) if (entry.jobId !== jobId) agentResume.delete(key);
      agentResume.set(resumeKey, {
        jobId,
        texts: new Map(
          request.segments.flatMap((segment) => {
            const text = texts.get(segment.id);
            return text === undefined
              ? []
              : [
                  [
                    segment.id,
                    { source: segment.sourceText, seconds: segment.end - segment.start, text },
                  ] as const,
                ];
          }),
        ),
      });
    }
    finishTranslationRun(
      id,
      signal.aborted ? 'cancelled' : 'failed',
      signal.aborted ? undefined : error instanceof Error ? error.message : String(error),
    );
    throw error;
  } finally {
    unsubscribe?.();
    signal.removeEventListener('abort', stop);
  }
}

export async function translateDubWithAgent(
  target: string,
  agent: RepairAgentId,
  targetLabel = target,
): Promise<boolean> {
  if (dubSession.state.narration?.enabled) setDubNarrationEnabled(false);
  const snapshot = dubSession.state;
  if (!snapshot.jobId || !snapshot.segments.length || snapshot.recovery) return false;
  const finishActivity = beginAppActivity('translation');
  try {
    return await run('translating', async (signal, observeRequest) => {
      observeRequest();
      const glossary = await apiJson<Array<{ source: string; target: string; note?: string }>>(
        `/glossary/${encodeURIComponent(snapshot.jobId!)}`,
        { signal },
      );
      observeRequest();
      const translated = await runLocalTranslationAgent(
        {
          agent,
          purpose: 'translate',
          sourceLanguage: dubSourceLanguage(snapshot.sourceLanguage, snapshot.sourceLang),
          targetLanguage: targetLabel,
          dialect: snapshot.dialect,
          translationInstructions: snapshot.translationInstructions,
          glossary,
          segments: snapshot.segments.map((segment) => ({
            id: segment.id,
            sourceText: segment.text_original || segment.text,
            start: segment.start,
            end: segment.end,
          })),
        },
        signal,
        () => translateDubWithAgent(target, agent, targetLabel),
      );
      const rows = new Map(translated.translations.map((row) => [row.id, row.text]));
      const editedLanguage = translationTargetCode(snapshot.target);
      clearDubEditHistory();
      patch({
        quality: 'agent',
        agentCli: agent,
        translationFallback: false,
        dialectIgnored: false,
        dialectUsed: undefined,
        segments: snapshot.segments.map((segment) => {
          const text = rows.get(segment.id);
          if (!text) return segment;
          const translateErrors = { ...segment.translate_errors };
          delete translateErrors[target];
          const agentLanguages = new Set(segment.agent_generated_langs || []);
          agentLanguages.add(target);
          return {
            ...withoutCueSource(invalidateQc(segment, target, editedLanguage)),
            text,
            translations: { ...segment.translations, [target]: text },
            translate_error: undefined,
            translate_errors: Object.keys(translateErrors).length ? translateErrors : undefined,
            translate_degraded: undefined,
            translation_skipped: undefined,
            translate_literal: undefined,
            translate_critique: undefined,
            rate_error: undefined,
            plan: undefined,
            agent_generated_lang: target,
            agent_generated_langs: [...agentLanguages],
          };
        }),
        phase: 'editing',
      });
    });
  } finally {
    finishActivity();
  }
}

export async function translateDub(
  target: string,
  provider: string,
  options: { retryFailed?: boolean; forGeneration?: boolean; keepActiveLanguage?: boolean } = {},
): Promise<boolean> {
  if (dubSession.state.narration?.enabled) setDubNarrationEnabled(false);
  const snapshot = dubSession.state;
  if (!snapshot.jobId || !snapshot.segments.length || snapshot.recovery) return false;
  const requestedSegments = options.forGeneration
    ? snapshot.segments.filter((segment) => {
        const source = segment.text_original ?? segment.text;
        const silent =
          segment.translations?.[target] === '' &&
          segment.silentTranslationLanguages?.includes(target) &&
          !segment.translate_errors?.[target];
        return (
          source.trim() &&
          !silent &&
          ((snapshot.quality === 'agent' && !snapshot.agentCli) ||
            !hasCompleteTranslation([segment], target))
        );
      })
    : options.retryFailed
      ? snapshot.segments.filter(
          (segment) =>
            segment.translate_errors?.[target] ||
            (!segment.translate_errors && segment.translate_error),
        )
      : snapshot.segments;
  if (!requestedSegments.length) return false;
  const finishActivity = beginAppActivity('translation');
  let agentFallback = false;
  let activityId: string | undefined;
  let activityAborted = false;
  try {
    const completed = await run('translating', async (signal, observeRequest) => {
      activityId = startTranslationRun({
        jobId: snapshot.jobId!,
        agent: provider,
        target,
        purpose: 'translate',
        rows: requestedSegments.map((segment) => ({
          id: segment.id,
          source: segment.text_original || segment.text,
        })),
        retry: () =>
          translateDub(target, provider, {
            forGeneration: options.forGeneration,
            keepActiveLanguage: true,
            retryFailed: Boolean(
              dubSession.state.segments.some((s) => s.translate_errors?.[target]),
            ),
          }),
      });
      signal.addEventListener(
        'abort',
        () => {
          activityAborted = true;
        },
        { once: true },
      );

      observeRequest();
      const glossary = await apiJson<Array<{ source: string; target: string; note?: string }>>(
        `/glossary/${encodeURIComponent(snapshot.jobId!)}`,
        { signal },
      );
      observeRequest();
      const translated = await apiJson<{
        cinematic_skipped?: string;
        dialect?: string;
        dialect_applied?: boolean;
        dialect_used?: string;
        translated: Array<{
          id: string;
          text: string;
          error?: string;
          degraded?: string;
          literal?: string;
          critique?: string;
          rate_ratio?: number;
          rate_error?: string;
          plan?: DubSegment['plan'];
        }>;
      }>('/dub/translate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal,
        body: JSON.stringify({
          job_id: snapshot.jobId,
          source_lang: dubSourceLanguage(snapshot.sourceLanguage, snapshot.sourceLang),
          target_lang: target,
          provider,
          quality: snapshot.quality,
          translation_instructions: snapshot.translationInstructions,
          auto_glossary: snapshot.autoGlossary ?? true,
          reflect: snapshot.reflectPass ?? true,
          condense: snapshot.condenseSuggest ?? false,
          dialect: snapshot.dialect
            ?.toLowerCase()
            .startsWith(`${target.toLowerCase().split('-')[0]}-`)
            ? snapshot.dialect
            : undefined,
          glossary: glossary.length
            ? glossary.map((term) => ({
                source: term.source,
                target: term.target,
                note: term.note || '',
              }))
            : undefined,
          segments: requestedSegments.map((segment) => ({
            id: segment.id,
            text: segment.text_original || segment.text,
            direction: segment.direction?.trim() || undefined,
            start: segment.start,
            end: segment.end,
            slot_seconds: segment.end - segment.start,
            profile_id: segment.profile_id || undefined,
          })),
        }),
      }).catch((error: unknown) => {
        // Sending the same request again cannot succeed until the source
        // language is chosen, so the activity dock must not offer a Retry
        // that silently re-fails (#4347).
        if (error instanceof ApiError && error.payload?.code === 'source_language_required')
          updateTranslationRun(activityId!, { retry: undefined });
        throw error;
      });
      if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
      updateTranslationRun(activityId!, {
        rows: requestedSegments.map((segment) => {
          const row = translated.translated.find((r) => String(r.id) === segment.id);
          return {
            id: segment.id,
            source: segment.text_original || segment.text,
            text: row?.error ? undefined : row?.text,
            error: row?.error,
          };
        }),
      });
      const fallback = translated.cinematic_skipped === 'no-llm-configured';
      // The verdict only describes text that landed: a reply with row errors
      // or no rows leaves the previous verdict standing.
      const landed = requestedSegments.some((segment) => {
        const row = translated.translated.find((r) => String(r.id) === segment.id);
        return Boolean(row && !row.error && row.text);
      });
      const dialectIgnored = landed
        ? dialectWasIgnored(translated)
        : Boolean(snapshot.dialectIgnored);
      const dialectUsed = landed
        ? dialectIgnored
          ? translated.dialect_used
          : undefined
        : snapshot.dialectUsed;
      agentFallback = fallback && snapshot.quality === 'agent';
      const rows = new Map(translated.translated.map((row) => [String(row.id), row]));
      const editedLanguage = translationTargetCode(snapshot.target);
      const scopedRetry = options.retryFailed || options.keepActiveLanguage;
      const updateActive = !scopedRetry || !editedLanguage || editedLanguage === target;
      clearDubEditHistory();
      patch({
        ...(updateActive && {
          quality: fallback && !agentFallback ? 'fast' : snapshot.quality,
          translationFallback: fallback,
          dialectIgnored,
          dialectUsed,
        }),
        segments: snapshot.segments.map((segment) => {
          const row = rows.get(segment.id);
          if (!row) return segment;
          const translatedText = row?.error ? segment.text : (row?.text ?? segment.text);
          const agentGenerated = !row?.error && snapshot.quality === 'agent' && !agentFallback;
          const agentLanguages = new Set(segment.agent_generated_langs || []);
          if (agentGenerated) agentLanguages.add(target);
          else agentLanguages.delete(target);
          const translateErrors = { ...segment.translate_errors };
          if (editedLanguage && segment.translate_error && !segment.translate_errors)
            translateErrors[editedLanguage] = segment.translate_error;
          if (row?.error) translateErrors[target] = row.error;
          else delete translateErrors[target];
          const cue = row.error ? segment : invalidateQc(segment, target, editedLanguage);
          const scoped = {
            ...(row.error || !updateActive ? cue : withoutCueSource(cue)),
            translations: {
              ...segment.translations,
              ...(row.error ? {} : { [target]: translatedText }),
            },
            translate_error: updateActive
              ? row.error
              : editedLanguage
                ? translateErrors[editedLanguage]
                : undefined,
            translate_errors: Object.keys(translateErrors).length ? translateErrors : undefined,
            agent_generated_langs: agentLanguages.size ? [...agentLanguages] : undefined,
          };
          if (!updateActive) return scoped;
          return {
            ...scoped,
            text: translatedText,
            translate_degraded: row?.degraded,
            translation_skipped: undefined,
            translate_literal: row?.literal,
            translate_critique: row?.critique,
            rate_ratio: row?.rate_ratio,
            rate_error: row?.rate_error,
            plan: row?.plan,
            agent_generated_lang: agentGenerated ? target : undefined,
          };
        }),
        phase: updateActive ? 'editing' : snapshot.phase,
      });
      if (translated.translated.some((row) => row.error))
        throw new Error('Some translation segments failed');
    });
    if (activityId)
      finishTranslationRun(
        activityId,
        activityAborted ? 'cancelled' : completed && !agentFallback ? 'complete' : 'failed',
        completed && !agentFallback ? undefined : dubSession.state.error || undefined,
      );
    return completed && !agentFallback;
  } finally {
    finishActivity();
  }
}
async function watchGeneration(
  taskId: string,
  signal: AbortSignal,
  segmentIds = dubSession.state.segments.map((segment) => segment.id),
  proof: TaskDiagnosticProof | null = null,
  // The session the request was built from: a target switched while the POST
  // was pending must not relabel this task's previews or errors.
  requested: DubSession = dubSession.state,
) {
  const previewKeys = new Map(
    requested.segments.map((segment) => [segment.id, speechPreviewKey(segment, requested)]),
  );
  const errorLanguage = requested.target;
  const errorSnapshot = requested;
  const rememberError = (event: TaskEvent) => {
    if (event.type !== 'error') return;
    const id = typeof event.segment_id === 'string' ? event.segment_id : undefined;
    const code = typeof event.error_code === 'string' ? event.error_code : 'dub_generation_failed';
    const affectedLines =
      (code === 'dub_source_slice_missing' || code === 'dub_voice_missing') &&
      Array.isArray(event.issues)
        ? (event.issues as Array<{ segment_id?: unknown }>).map((issue) => String(issue.segment_id))
        : undefined;
    patch({
      lastGenerationError: {
        ...(affectedLines
          ? {
              lines: Object.fromEntries(
                affectedLines.map((line) => [
                  line,
                  dubErrorRevision(errorSnapshot, line, errorLanguage),
                ]),
              ),
            }
          : {}),
        segment_id: id,
        code,
        // The same actionable text a failed task shows: known codes, then the event's own words.
        reason: publicFailureFromEvent(event, 'Generation failed').reason,
        language: errorLanguage,
        revision: id ? dubErrorRevision(errorSnapshot, id, errorLanguage) : '',
      },
    });
  };
  let result: { syncScores: number[] } = { syncScores: [] };
  await consumeTaskStream(
    '/tasks/stream/' + encodeURIComponent(taskId),
    (event) => {
      if (
        event.type === 'segment_ready' &&
        typeof event.segment_id === 'string' &&
        typeof event.language_code === 'string' &&
        typeof event.preview_url === 'string' &&
        /^\/dub\/speech-preview\/[^/]+\/[a-f0-9]{32}\/[a-f0-9]{64}$/.test(event.preview_url)
      ) {
        const key = previewKeys.get(event.segment_id);
        if (key)
          patch({
            speechPreviews: {
              ...dubSession.state.speechPreviews,
              [event.language_code]: {
                ...dubSession.state.speechPreviews?.[event.language_code],
                [event.segment_id]: { key, url: event.preview_url },
              },
            },
          });
      }
      if (event.type === 'done') {
        announceSpeechReview(event.verification);
        patch({ lastGenerationError: undefined });
        const syncScores = Array.isArray(event.sync_scores) ? event.sync_scores : [];
        result = {
          syncScores: syncScores.map((score) =>
            typeof score === 'number' && Number.isFinite(score) ? score : 1,
          ),
        };
        const fitStatus = Array.isArray(event.fit_status) ? event.fit_status : [];
        const languageCode =
          typeof event.language_code === 'string' && event.language_code
            ? event.language_code
            : undefined;
        const activeLanguage = translationTargetCode(dubSession.state.target);
        const hashes =
          event.seg_hashes &&
          typeof event.seg_hashes === 'object' &&
          !Array.isArray(event.seg_hashes)
            ? Object.fromEntries(
                Object.entries(event.seg_hashes).filter(
                  (entry): entry is [string, string] => typeof entry[1] === 'string',
                ),
              )
            : null;
        patch({
          tracks: Array.isArray(event.tracks) ? (event.tracks as string[]) : [],
          ...(languageCode
            ? {
                publishedRevisionByLang: {
                  ...dubSession.state.publishedRevisionByLang,
                  [languageCode]: taskId,
                },
              }
            : {}),
          ...(typeof event.source_duration === 'number' &&
          Number.isFinite(event.source_duration) &&
          event.source_duration > 0
            ? { duration: event.source_duration }
            : {}),
          ...(languageCode && dubSession.state.pendingRequestKey
            ? {
                generatedRequestKeys: {
                  ...dubSession.state.generatedRequestKeys,
                  [languageCode]: dubSession.state.pendingRequestKey,
                },
              }
            : {}),
          generatedTiming: dubSession.state.pendingTiming || 'strict_slot',
          ...(languageCode && event.playback_cues
            ? {
                cuePlaybackByLang: {
                  ...dubSession.state.cuePlaybackByLang,
                  [languageCode]: readCuePlayback(event.playback_cues),
                },
              }
            : {}),
          // Only the regenerated track needs a new quality check.
          segments: dubSession.state.segments.map((segment, index) => ({
            ...invalidateQc(segment, languageCode, activeLanguage),
            sync_ratio:
              typeof syncScores[index] === 'number' ? (syncScores[index] as number) : undefined,
            fit_status:
              fitStatus[index] && typeof fitStatus[index] === 'object'
                ? (fitStatus[index] as DubSegment['fit_status'])
                : undefined,
          })),
          ...(languageCode && hashes
            ? {
                fingerprintsByLang: {
                  ...dubSession.state.fingerprintsByLang,
                  [languageCode]: hashes,
                },
              }
            : {}),
        });
      }
      // Mix failures may carry only the submitted row index.
      // Resolve it once so later transcript edits cannot point the notice elsewhere.
      if (
        event.type === 'error' &&
        ['dub_speech_missing', 'dub_timing_overflow'].includes(String(event.error_code)) &&
        event.segment_id == null &&
        typeof event.segment === 'number' &&
        Number.isInteger(event.segment)
      ) {
        const id = segmentIds[event.segment];
        if (id !== undefined) {
          const identified = { ...event, segment_id: id };
          rememberError(identified);
          return taskEvent(identified, 'done', { proof });
        }
      }
      rememberError(event);
      return taskEvent(event, 'done', { proof });
    },
    signal,
  );
  patch({ taskId: null });
  return result;
}
export async function generateDub(
  language: string,
  languageCode: string,
  options: { regenOnly?: string[]; preview?: boolean } = {},
): Promise<boolean> {
  const snapshot = dubSession.state;
  if (!snapshot.jobId || !snapshot.segments.length || snapshot.recovery) return false;
  const finishActivity = beginAppActivity('synthesis');
  try {
    return await run('generating', async (signal, observeRequest) => {
      let regenOnly = options.regenOnly;
      const agentEnabled = snapshot.quality === 'agent' && !snapshot.narration?.enabled;
      const maxAgentPasses = 2;
      let agentPass = 0;

      while (true) {
        const current = dubSession.state;
        const selected = regenOnly?.length ? new Set(regenOnly) : null;
        const languages = current.segments
          .filter(
            (segment) =>
              (!selected || selected.has(segment.id)) &&
              segment.text.trim() &&
              segment.end - segment.start > 0.05,
          )
          .map((segment) => segment.target_lang || language);
        if (!cachedTtsLanguagesSupported(queryClient, 'dub', languages)) {
          throw new Error(tr('languagePicker.chooseSupported'));
        }
        patch({
          phase: 'generating',
          event: null,
          agentPass: agentEnabled
            ? {
                stage: agentPass ? 'rerendering' : 'measuring',
                pass: agentPass + 1,
                remaining: regenOnly?.length || current.segments.length,
              }
            : undefined,
        });
        const segmentIds = current.segments.map((segment) => segment.id);
        // A partial run reassembles the whole track. When it regenerates every
        // stale row, that track is the full render's, so it records the full
        // key and the audio step completes without a needless full rerender.
        let partialCoversTrack = false;
        if (regenOnly?.length) {
          const only = new Set(regenOnly);
          try {
            const plan = await planDubIncremental(languageCode, signal, language);
            partialCoversTrack = Boolean(plan) && plan!.stale.every((id) => only.has(id));
          } catch (error) {
            if (signal.aborted) throw error;
            // Without a plan the partial key stays, so the step simply stays open.
          }
        }
        const consent = observeRequest();
        const job = await apiJson<{ task_id: string }>(
          '/dub/generate/' + encodeURIComponent(current.jobId!),
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal,
            body: JSON.stringify(
              dubGenerationRequest(current, language, languageCode, {
                regenOnly,
                preview: options.preview,
              }),
            ),
          },
        );
        patch({
          taskId: job.task_id,
          pendingTiming: current.timingStrategy || 'strict_slot',
          pendingRequestKey: dubGenerationKey(current, language, languageCode, {
            regenOnly: partialCoversTrack ? undefined : regenOnly,
            preview: options.preview,
          }),
        });
        observeRequest();
        const measured = await watchGeneration(
          job.task_id,
          signal,
          segmentIds,
          taskDiagnosticProof(job.task_id, consent),
          current,
        );
        if (!agentEnabled || agentPass >= maxAgentPasses) break;

        const afterRender = dubSession.state;
        const misses = afterRender.segments.flatMap((segment, index) => {
          const ratio = measured.syncScores[index];
          if (
            segment.agent_generated_lang !== languageCode ||
            !Number.isFinite(ratio) ||
            (ratio >= 0.9 && ratio <= 1.04) ||
            ratio < 0.45
          )
            return [];
          return [
            {
              id: segment.id,
              text: segment.text,
              source_text: segment.text_original,
              context_before: afterRender.segments[index - 1]?.text_original,
              context_after: afterRender.segments[index + 1]?.text_original,
              slot_seconds: segment.end - segment.start,
              measured_seconds: ratio * (segment.end - segment.start),
            },
          ];
        });
        if (!misses.length) break;

        patch({
          phase: 'translating',
          event: null,
          agentPass: {
            stage: 'adapting',
            pass: agentPass + 1,
            remaining: misses.length,
          },
        });
        observeRequest();
        const fitted = current.agentCli
          ? await runLocalTranslationAgent(
              {
                agent: current.agentCli,
                purpose: 'fit',
                sourceLanguage: dubSourceLanguage(current.sourceLanguage, current.sourceLang),
                targetLanguage: language,
                dialect: current.dialect,
                translationInstructions: current.translationInstructions,
                segments: misses.map((segment) => ({
                  id: segment.id,
                  sourceText: segment.source_text || segment.text,
                  currentText: segment.text,
                  start: 0,
                  end: segment.slot_seconds,
                  measuredSeconds: segment.measured_seconds,
                })),
              },
              signal,
            ).then((result) => ({
              segments: result.translations.map((row) => ({
                ...row,
                changed: row.text !== misses.find((segment) => segment.id === row.id)?.text,
                error: undefined as string | undefined,
              })),
            }))
          : await apiJson<{
              segments: Array<{ id: string; text: string; changed: boolean; error?: string }>;
            }>('/dub/agent-fit', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              signal,
              body: JSON.stringify({
                target_lang: languageCode,
                segments: misses,
                translation_instructions: current.translationInstructions,
              }),
            });
        if (fitted.segments.some((row) => AGENT_FIT_BLOCKING_ERRORS.has(row.error || '')))
          throw new Error(DUB_AGENT_UNAVAILABLE);
        const changed = new Map(
          fitted.segments
            .filter((row) => row.changed && row.text.trim())
            .map((row) => [String(row.id), row.text.trim()]),
        );
        if (!changed.size) break;
        patch({
          segments: dubSession.state.segments.map((segment) => {
            const text = changed.get(segment.id);
            return text
              ? {
                  ...withoutCueSource(segment),
                  text,
                  translations: { ...segment.translations, [languageCode]: text },
                  sync_ratio: undefined,
                  fit_status: undefined,
                }
              : segment;
          }),
        });
        regenOnly = [...changed.keys()];
        agentPass += 1;
      }
      patch({ phase: 'done', taskId: null, agentPass: undefined });
    });
  } finally {
    patch({ agentPass: undefined });
    finishActivity();
  }
}

export async function planDubIncremental(
  languageCode: string,
  signal?: AbortSignal,
  language: string = languageCode,
): Promise<{ stale: string[]; fresh: string[] } | null> {
  const snapshot = dubSession.state;
  const stored = snapshot.fingerprintsByLang?.[languageCode];
  if (!snapshot.segments.length || !stored || !Object.keys(stored).length) return null;
  const result = await apiJson<{ stale?: unknown; fresh?: unknown }>('/tools/incremental', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal,
    body: JSON.stringify({
      segments: snapshot.segments.map((segment) => {
        const inputs = segmentGenInputs(segment);
        return {
          id: String(segment.id),
          ...inputs,
          ...(snapshot.voiceMatch === 'source_slice'
            ? { start: segment.start, end: segment.end }
            : {}),
          speed: inputs.speed ?? snapshot.speed ?? 1,
          instruct: inputs.instruct || snapshot.instruct,
          num_step: snapshot.steps ?? null,
          guidance_scale: snapshot.guidance ?? 2,
        };
      }),
      stored_hashes: stored,
      lang: languageCode,
      language,
      voice_match: snapshot.voiceMatch || 'per_line',
    }),
  });
  const knownIds = new Set(snapshot.segments.map((segment) => segment.id));
  return {
    stale: Array.isArray(result.stale)
      ? result.stale.map(String).filter((id) => knownIds.has(id))
      : [],
    fresh: Array.isArray(result.fresh)
      ? result.fresh.map(String).filter((id) => knownIds.has(id))
      : [],
  };
}

function dubBatchTarget({ lang, code }: { lang: string; code: string }) {
  if (dubSession.state.narration?.enabled && dubSession.state.target !== lang)
    setDubNarrationEnabled(false);
  const { segments, target } = dubSession.state;
  return {
    target: lang,
    segments: segmentsForDubTarget(segments, code, target !== lang, translationTargetCode(target)),
  };
}

export async function generateDubBatch(
  targets: Array<{ lang: string; code: string }>,
  provider?: string,
): Promise<string[]> {
  const unique = targets.filter(
    (target, index, all) =>
      target.code && all.findIndex((candidate) => candidate.code === target.code) === index,
  );
  if (!unique.length || controller || cancelling || dubSession.state.recovery) return [];
  const runId = ++batchRunId;
  const skipped: string[] = [];
  for (const [index, target] of unique.entries()) {
    if (runId !== batchRunId || dubSession.state.recovery) break;
    patch({
      ...dubBatchTarget(target),
      batchProgress: {
        current: index + 1,
        total: unique.length,
        language: target.lang,
        languages: unique.map((item) => item.lang),
        skipped: [...skipped],
      },
    });
    let translated =
      (dubSession.state.quality !== 'agent' || Boolean(dubSession.state.agentCli)) &&
      hasCompleteTranslation(dubSession.state.segments, target.code);
    if (!translated && provider)
      translated = await translateDub(target.code, provider, { forGeneration: true });
    if (!translated) {
      if (runId === batchRunId) skipped.push(target.lang);
      continue;
    }
    if (runId !== batchRunId) break;
    const generated = await generateDub(target.lang, target.code);
    if (!generated && runId === batchRunId) skipped.push(target.lang);
  }
  if (runId === batchRunId) {
    patch({
      ...dubBatchTarget(unique[0]),
      phase: dubSession.state.tracks.length ? 'done' : 'editing',
      batchProgress: undefined,
    });
  }
  return skipped;
}

export async function translateDubBatch(
  targets: Array<{ lang: string; code: string }>,
  provider: string,
): Promise<string[]> {
  const unique = targets.filter(
    (target, index, all) =>
      target.code && all.findIndex((candidate) => candidate.code === target.code) === index,
  );
  if (!unique.length || controller || cancelling || dubSession.state.recovery) return [];
  const runId = ++batchRunId;
  const skipped: string[] = [];
  for (const [index, target] of unique.entries()) {
    if (runId !== batchRunId || dubSession.state.recovery) break;
    patch({
      ...dubBatchTarget(target),
      batchProgress: {
        current: index + 1,
        total: unique.length,
        language: target.lang,
        languages: unique.map((item) => item.lang),
        skipped: [...skipped],
      },
    });
    if (!(await translateDub(target.code, provider)) && runId === batchRunId)
      skipped.push(target.lang);
  }
  if (runId === batchRunId) {
    patch({
      ...dubBatchTarget(unique[0]),
      phase: 'editing',
      batchProgress: undefined,
    });
  }
  return skipped;
}

export async function translateDubBatchWithAgent(
  targets: Array<{ lang: string; code: string }>,
  agent: RepairAgentId,
  /** Set `completed` to false when a cancel or recovery stopped the run before every language ran. */
  outcome?: { completed: boolean },
): Promise<string[]> {
  if (outcome) outcome.completed = false;
  const unique = targets.filter(
    (target, index, all) =>
      target.code && all.findIndex((candidate) => candidate.code === target.code) === index,
  );
  if (!unique.length || controller || cancelling || dubSession.state.recovery) return [];
  const runId = ++batchRunId;
  const skipped: string[] = [];
  for (const [index, target] of unique.entries()) {
    if (runId !== batchRunId || dubSession.state.recovery) break;
    patch({
      ...dubBatchTarget(target),
      batchProgress: {
        current: index + 1,
        total: unique.length,
        language: target.lang,
        languages: unique.map((item) => item.lang),
        skipped: [...skipped],
      },
    });
    if (!(await translateDubWithAgent(target.code, agent, target.lang)) && runId === batchRunId)
      skipped.push(target.lang);
  }
  if (runId === batchRunId) {
    patch({
      ...dubBatchTarget(unique[0]),
      phase: 'editing',
      batchProgress: undefined,
    });
    if (outcome) outcome.completed = !dubSession.state.recovery;
  }
  return skipped;
}
export async function cancelDub() {
  if (cancelling) return;
  const { jobId, taskId, phase, batchProgress } = dubSession.state;
  const recovery =
    dubSession.state.recovery ||
    (phase === 'transcribing'
      ? 'transcribing'
      : taskId && (phase === 'preparing' || phase === 'generating')
        ? phase
        : null);
  if (!controller && !recovery && !batchProgress) return;
  // Stopping a live transcription keeps the prepared media: the job stays
  // offered for Retry (or Discard) instead of falling back to an empty editor
  // with no way to transcribe it again.
  const keepRetry = Boolean(controller) && phase === 'transcribing' && Boolean(jobId);
  batchRunId += 1;
  patch({ batchProgress: undefined });
  cancelling = true;
  dubCancelling.setState(() => true);
  controller?.abort();
  try {
    const results = await Promise.allSettled([
      ...(jobId
        ? [
            apiJson('/dub/abort/' + encodeURIComponent(jobId), {
              method: 'POST',
            }),
          ]
        : []),
      ...(taskId
        ? [
            apiJson('/tasks/cancel/' + encodeURIComponent(taskId), {
              method: 'POST',
            }),
          ]
        : []),
    ]);
    if (
      results.every(
        (result) =>
          result.status === 'fulfilled' ||
          (result.reason instanceof ApiError && result.reason.status === 404),
      )
    )
      patch({ recovery: keepRetry ? 'transcribing' : null, taskId: null });
    else patch({ recovery, error: DUB_STOP_FAILED });
  } finally {
    cancelling = false;
    dubCancelling.setState(() => false);
  }
}

export function dismissDubError(): void {
  patch({
    error: null,
    failure: null,
    asrModelMissing: null,
    lastGenerationError: undefined,
    failedPhase: undefined,
  });
}

/** Leave an unreachable recovered task locally so a new source can be started. */
export function discardDubRecovery(): void {
  if (controller || cancelling || !dubSession.state.recovery) return;
  const current = dubSession.state;
  clearDubEditHistory();
  dubSession.setState(() => ({
    ...initial,
    target: current.target,
    multiTargets: current.multiTargets,
    quality: current.quality,
    agentCli: current.agentCli,
    autoGlossary: current.autoGlossary,
    reflectPass: current.reflectPass,
    condenseSuggest: current.condenseSuggest,
    dialect: current.dialect,
    translationInstructions: current.translationInstructions,
    timingStrategy: current.timingStrategy,
    verifySpeech: current.verifySpeech,
    autoFitOverflow: current.autoFitOverflow,
    voiceMatch: current.voiceMatch,
    sourceLanguage: current.sourceLanguage,
    numSpeakers: current.numSpeakers,
    fitOptions: current.fitOptions,
    steps: current.steps,
    guidance: current.guidance,
    speed: current.speed,
    instruct: current.instruct,
    exportOptions: current.exportOptions,
  }));
  persist();
}

/** Whether the source can be removed so a new file or link can start. An
 * interrupted or failed job (``recovery``) qualifies too: its only other exit
 * was a file picker, so link import stayed unreachable (#2584). */
export function dubSourceRemovable(
  state: Pick<DubSession, 'phase'>,
  isCancelling: boolean,
): boolean {
  return !isCancelling && ['idle', 'editing', 'done'].includes(state.phase);
}

/** Drop the current source so a new video or URL can be started. Production
 * preferences (target, quality, voice, timing, …) are kept; everything
 * source-specific (job, segments, transcript, errors) is cleared. */
export function resetDubSession(): boolean {
  if (controller || cancelling) return false;
  const current = dubSession.state;
  clearDubEditHistory();
  dubSession.setState(() => ({
    ...initial,
    target: current.target,
    multiTargets: current.multiTargets,
    quality: current.quality,
    agentCli: current.agentCli,
    autoGlossary: current.autoGlossary,
    reflectPass: current.reflectPass,
    condenseSuggest: current.condenseSuggest,
    dialect: current.dialect,
    translationInstructions: current.translationInstructions,
    timingStrategy: current.timingStrategy,
    verifySpeech: current.verifySpeech,
    autoFitOverflow: current.autoFitOverflow,
    voiceMatch: current.voiceMatch,
    sourceLanguage: current.sourceLanguage,
    numSpeakers: current.numSpeakers,
    fitOptions: current.fitOptions,
    steps: current.steps,
    guidance: current.guidance,
    speed: current.speed,
    instruct: current.instruct,
    exportOptions: current.exportOptions,
  }));
  persist();
  return true;
}

/** Remove the source from the UI. An interrupted run may still be executing
 * on the backend (the window was reloaded mid-generation), so it is cancelled
 * through ``cancelDub`` first; if the backend cannot confirm the stop the
 * source is kept and ``cancelDub`` has already surfaced the error. */
export async function removeDubSource(): Promise<boolean> {
  if (controller || cancelling) return false;
  if (dubSession.state.recovery) {
    await cancelDub();
    if (dubSession.state.recovery) return false;
  }
  return resetDubSession();
}

/**
 * Transcribe the loaded job's prepared media: a project whose transcription was
 * cancelled or never finished continues from its prepared source, without
 * uploading or preparing it again.
 */
export async function transcribeDub() {
  const { jobId } = dubSession.state;
  if (!jobId || !canTranscribeDub(dubSession.state, cancelling) || controller) return;
  await run('transcribing', (signal, observeRequest) =>
    transcribeJob(jobId, signal, observeRequest),
  );
}

/** Whether the loaded source is prepared, has no transcript and nothing is settling. */
export function canTranscribeDub(
  state: Pick<
    DubSession,
    'jobId' | 'segments' | 'skipTranscription' | 'recovery' | 'duration' | 'failedPhase'
  >,
  stopping: boolean,
) {
  return Boolean(
    state.jobId &&
    !state.segments.length &&
    !state.skipTranscription &&
    !state.recovery &&
    (state.duration ?? 0) > 0 &&
    state.failedPhase !== 'preparing' &&
    // A stop still being confirmed settles into the recovery banner instead.
    !stopping,
  );
}

/** Continues the interrupted dub. `forJob` skips it once another video was opened. */
export async function resumeDub(forJob?: string | null) {
  const { recovery, taskId, jobId } = dubSession.state;
  if (forJob !== undefined && forJob !== jobId) return;
  if (!recovery || !jobId || (recovery !== 'transcribing' && !taskId)) return;
  if (recovery === 'transcribing') {
    await run('transcribing', (signal, observeRequest) =>
      transcribeJob(jobId, signal, observeRequest),
    );
    return;
  }
  if (!taskId) return;
  await run(recovery, async (signal, observeRequest) => {
    // Read and replay the existing persisted task. Never POST a replacement generation.
    try {
      observeRequest();
      await apiJson('/jobs/' + encodeURIComponent(taskId), { signal });
    } catch (error) {
      if (error instanceof ApiError && error.status === 404)
        patch({ recovery: null, taskId: null });
      throw error;
    }
    const proof = resumedTaskDiagnosticProof(taskId, signal);
    try {
      if (recovery === 'generating') {
        observeRequest();
        await watchGeneration(taskId, signal, undefined, proof);
        patch({ phase: 'done' });
      } else await finishPreparation(jobId, taskId, signal, proof, observeRequest);
    } catch (error) {
      if (error instanceof IncompleteTaskStreamError && !signal.aborted)
        await settleFromJobRecord(taskId, signal, proof, observeRequest);
      throw error;
    }
    patch({ recovery: null });
  });
}

/** End a resumed task its replay could not end (#4463). A backend restarted
 * after the process running the task died marks the job failed, but no event
 * says so, and an older backend replays the stream without one. A failed or
 * cancelled record settles the task as its event would; any other status, or
 * a record that cannot be read, may still be running, so the caller keeps it
 * resumable. A record that is gone counts as cancelled, as it does above. */
async function settleFromJobRecord(
  taskId: string,
  signal: AbortSignal,
  proof: TaskDiagnosticProof | null,
  observeRequest: ObserveDiagnosticRequest,
) {
  let record: { status?: unknown; error?: unknown };
  try {
    observeRequest();
    record = await apiJson('/jobs/' + encodeURIComponent(taskId), { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) patch({ recovery: null, taskId: null });
    return;
  }
  if (record.status === 'cancelled') taskEvent({ type: 'cancelled' }, 'done', { proof });
  if (record.status === 'failed')
    taskEvent(
      { type: 'error', ...(typeof record.error === 'string' && { reason: record.error }) },
      'done',
      { proof },
    );
}

async function loadDubSubtitles(
  file: File,
  signal: AbortSignal,
  profileId?: string,
  options?: DubInputOptions,
  observeRequest: ObserveDiagnosticRequest = () => null,
) {
  if (dubSession.state.narration?.enabled) setDubNarrationEnabled(false);
  const snapshot = dubSession.state;
  const importedTarget = options?.subtitlesInTarget
    ? translationTargetCode(snapshot.target)
    : undefined;
  if (options?.subtitlesInTarget && !importedTarget)
    throw new Error(tr('languagePicker.chooseSupported'));
  const body = new FormData();
  body.set('file', file);
  if (snapshot.jobId && importedTarget && !options?.translatedCaptions)
    body.set('subtitles_in_target', 'true');
  if (!snapshot.jobId && (importedTarget || snapshot.sourceLanguage))
    body.set('source_lang', importedTarget || snapshot.sourceLanguage!);
  let path = snapshot.jobId
    ? '/dub/import-srt/' + encodeURIComponent(snapshot.jobId)
    : '/dub/from-srt';
  if (options?.translatedCaptions && snapshot.jobId) {
    const target = translationTargetCode(snapshot.target);
    if (!target) throw new Error(tr('languagePicker.chooseSupported'));
    body.set('translated', options.translatedCaptions);
    body.set('target', target);
    path = '/dub/import-paired-srt/' + encodeURIComponent(snapshot.jobId);
  }
  observeRequest();
  const result = await apiJson<{
    job_id?: string;
    filename?: string;
    duration?: number;
    source_lang?: string;
    segments: DubSegment[];
    stats: Record<string, number>;
  }>(path, {
    method: 'POST',
    body,
    signal,
  });
  if (signal.aborted) return;
  clearDubEditHistory();
  patch({
    jobId: result.job_id || snapshot.jobId,
    filename: result.filename || snapshot.filename,
    duration: result.duration || snapshot.duration,
    sourceLang:
      importedTarget || result.source_lang || snapshot.sourceLanguage || snapshot.sourceLang,
    sourceLanguage: snapshot.sourceLanguage,
    subtitleTargetLang: importedTarget,
    subtitleOnly: !snapshot.jobId || snapshot.subtitleOnly,
    inputType: !snapshot.jobId ? 'audio' : snapshot.inputType,
    // The narration toggle cannot run inside this import, so restore the
    // timing it replaced; a new subtitle-only job starts on Concise.
    timingStrategy: !snapshot.jobId
      ? 'concise'
      : snapshot.narration?.enabled
        ? ((snapshot.narration.previousTiming as DubTiming | undefined) ?? 'strict_slot')
        : snapshot.timingStrategy,
    segments: result.segments.map((segment, index) => ({
      ...segment,
      id: String(segment.id ?? index),
      text_original: segment.text_original ?? segment.text,
      ...(profileId ? { profile_id: profileId } : {}),
      ...(importedTarget ? { translations: { [importedTarget]: segment.text } } : {}),
    })),
    phase: 'editing',
    tracks: [],
    cuePlaybackByLang: undefined,
    publishedRevisionByLang: undefined,
    taskId: null,
    recovery: null,
    narration: undefined,
    narrationWanted: options?.narrationWanted ?? snapshot.narrationWanted,
    subtitleImport: { file: file.name, stats: result.stats },
  });
}

export async function importDubSubtitles(
  file: File,
  profileId?: string,
  options?: DubInputOptions,
) {
  const snapshot = dubSession.state;
  if (snapshot.recovery || controller || cancelling) return false;
  return run('importing', (signal, observeRequest) =>
    loadDubSubtitles(file, signal, profileId, options, observeRequest),
  );
}

/** run() lands on 'editing' after a failure; in-place actions hand the session
 * back to whatever phase it was in before they began. */
function returnToPhase(job: string, origin: DubSession['phase']) {
  const now = dubSession.state;
  if (now.jobId === job && now.phase !== origin) patch({ phase: origin });
}

export async function cleanupDubSegments(): Promise<number | null> {
  const start = dubSession.state;
  const job = start.jobId;
  if (!job || start.segments.length === 0 || !editingAllowed()) return null;
  const origin = start.phase;
  let received: DubSegment[] | undefined;
  const finished = await run('cleaning', async (signal, observeRequest) => {
    observeRequest();
    const reply = await apiJson<{ segments: DubSegment[] }>(
      `/dub/cleanup-segments/${encodeURIComponent(job)}`,
      { method: 'POST', body: JSON.stringify({ segments: start.segments }), signal },
    );
    patch({ phase: origin });
    if (!signal.aborted && dubSession.state.jobId === job) {
      received = reply.segments.map((row, i) => ({
        ...row,
        id: String(row.id ?? i),
        text_original: row.text_original ?? row.text,
      }));
    }
  });
  if (!finished) {
    returnToPhase(job, origin);
    return null;
  }
  const next = received as DubSegment[] | undefined;
  if (!next || dubSession.state.jobId !== job) return null;
  if (!commitSegmentEdit(next)) return null;
  return Math.max(0, start.segments.length - next.length);
}

export interface ProsodyMirrorOutcome {
  applied: number;
  measured: number;
  source: 'vocals' | 'mix';
}

type MirrorRow = { id: string; direction?: string; measured?: boolean };
type MirrorReply = { source: 'vocals' | 'mix'; segments: MirrorRow[] };

export async function mirrorDubSourceDelivery(): Promise<ProsodyMirrorOutcome | null> {
  const start = dubSession.state;
  const job = start.jobId;
  if (!job || start.segments.length === 0 || !editingAllowed()) return null;
  const origin = start.phase;
  const payload = JSON.stringify({
    segments: start.segments.map(({ id, start: from, end, speaker_id }) => ({
      id,
      start: from,
      end,
      speaker_id: speaker_id ?? '',
    })),
  });
  let answer: MirrorReply | undefined;
  const finished = await run('mirroring', async (signal, observeRequest) => {
    observeRequest();
    const reply = await apiJson<MirrorReply>(`/dub/prosody-mirror/${encodeURIComponent(job)}`, {
      method: 'POST',
      body: payload,
      signal,
    });
    patch({ phase: origin });
    if (!signal.aborted && dubSession.state.jobId === job) answer = reply;
  });
  if (!finished) {
    returnToPhase(job, origin);
    return null;
  }
  const reply = answer as MirrorReply | undefined;
  if (!reply || dubSession.state.jobId !== job) return null;

  const words = new Map<string, string>();
  reply.segments.forEach((row) => {
    const text = (row.direction ?? '').trim();
    if (row.measured && text) words.set(String(row.id), text);
  });
  const filled = dubSession.state.segments.map((segment) => {
    const text = words.get(segment.id);
    return text && !(segment.direction ?? '').trim()
      ? patchSegment(segment, { direction: text })
      : segment;
  });
  const changes = filled.filter((segment, i) => segment !== dubSession.state.segments[i]).length;
  const applied = changes > 0 && commitSegmentEdit(filled) ? changes : 0;
  return {
    applied,
    measured: reply.segments.filter((row) => row.measured).length,
    source: reply.source,
  };
}

export function openDubProject(project: DubProject): boolean {
  if (controller || cancelling || dubSession.state.recovery || dubInputSelection.state.submitting)
    return false;
  clearDubEditHistory();
  dubSession.setState(() => ({
    ...projectSession(project, initial),
    playbackDraftId: ++latestPlaybackDraftId,
  }));
  setDubNewProjectOpen(false); // an unanswered question was about the previous dub
  clearDubInputFiles();
  persist();
  return true;
}
export function attachDubProject(snapshot: DubSession, project: DubProject) {
  const current = dubSession.state;
  if (current.jobId === snapshot.jobId && current.project === snapshot.project) {
    patch({ project });
    persist();
  }
}

export function detachDubProject(id: string) {
  if (dubSession.state.project?.id === id) {
    patch({ project: undefined });
    persist();
  }
}
