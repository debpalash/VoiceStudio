import {
  DEFAULT_OVERRIDES,
  overridesToRequest,
  type Overrides,
} from '@shared/utils/longformOverrides';
import { castVoice } from './cast-map';
import { parseCastNames } from '@shared/utils/audiobookScript';
import { restoreBookOptions, lexiconMap, type BookOptions } from './book-options';
import { createCoalescedJsonStorage } from '@shared/utils/coalescedJsonStorage';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { absoluteApiBase, apiFetch, apiJson } from '@/lib/api/client';
import { ADMIN_SESSION_STORAGE_KEY, getAdminSession } from '@shared/api/authSession';
import {
  getBackendStatusSnapshot,
  isBackendReachable,
  subscribeBackendStatus,
} from '@/hooks/use-backend-status';
import { queryClient } from '@/lib/query';
import { cachedTtsLanguagesSupported } from '@/lib/language-options';
import { tr } from '@/lib/i18n-text';
import { consumeLongformStream } from '@shared/utils/longformStream';
import { storyToSpans } from '@shared/utils/storyToSpans';
import { beginAppActivity } from '@/lib/app-activity';
import { publishLongformActivity, publishLongformFailure } from '@/lib/longform-activity';
import { publicFailureFromEvent, type PublicFailure } from '@/lib/api/failure';
import { parseProgressEvent, type RenderProgressSnapshot } from './render-eta';
import { storyTimingKey, timingContext } from './story-timeline-model';
export type Mode = 'stories' | 'audiobook';
export interface Character {
  id: string;
  name: string;
  profileId: string | null;
  /** How the voice sounds, in a few words, when the character was found in the text. */
  about?: string;
  gender?: 'female' | 'male';
  age?: 'child' | 'teen' | 'young' | 'adult' | 'elderly';
}
export interface Line {
  /** Flagged for review (M), as editing suites mark clips; not sent to the render. */
  marked?: boolean;
  character?: string;
  speed?: number | null;
  id: string;
  text: string;
  profileId: string | null;
}
export type Verification = 'off' | 'check' | 'retake' | 'review';
export type TakeSelection = Record<number, Record<number, string>>;
export interface AudiobookRenderChapter {
  verification?: unknown;
  title: string;
  status: string;
  duration_s?: number;
  duration_ms?: number;
  error?: string;
}
export interface Draft extends BookOptions {
  importText: string;
  cast: Character[];
  globalSpeed: number;
  projectId: string | null;
  overrides: Overrides;
  voiceCast: Record<string, string>;
  script: string;
  lines: Line[];
  title: string;
  voice: string | null;
  format: 'mp3' | 'm4b';
  language: string;
  output: string;
  /** Opaque local provenance only; endpoint and storage identities stay in private session state. */
  outputOwner: string | null;
  outputScript: string;
  outputChapters: AudiobookRenderChapter[];
  outputCachedChapters: number;
  outputFailedChapters: number;
}
export interface Session {
  drafts: Record<Mode, Draft>;
  active: Mode | null;
  stage: string;
  completed: number;
  total: number;
  failed: number;
  error: string | null;
  failedRender?: {
    mode: Mode;
    draft: Draft;
    resumeId?: string;
    verification?: Verification;
    selectedTakes?: TakeSelection;
    connection: number;
  };
  failure: PublicFailure | null;
  storageError: boolean;
  chapters: AudiobookRenderChapter[];
  stopped: boolean;
  /** Latest per-chunk `progress` event (#3417); null on older backends. */
  progress: RenderProgressSnapshot | null;
  /** `Date.now()` of `started`, kept here so leaving the page keeps the clock. */
  startedAt: number | null;
  /** `Date.now()` of the last sign of life — the stall detector's baseline. */
  lastActivityAt: number | null;
}
export const blankLongformDraft = (): Draft => ({
  projectId: null,
  importText: '',
  cast: [],
  globalSpeed: 1,
  ...restoreBookOptions(null),
  overrides: { ...DEFAULT_OVERRIDES },
  voiceCast: {},
  script: '',
  lines: [],
  title: '',
  voice: null,
  format: 'm4b',
  language: 'Auto',
  output: '',
  outputOwner: null,
  outputScript: '',
  outputChapters: [],
  outputCachedChapters: 0,
  outputFailedChapters: 0,
});
const key = 'voicestudio.longform.v1';
const resultFields = [
  'output',
  'outputOwner',
  'outputScript',
  'outputChapters',
  'outputCachedChapters',
  'outputFailedChapters',
] as const;
type CompletedResult = Pick<Draft, (typeof resultFields)[number]> & { availabilityOnly?: boolean };
export interface LongformResultState {
  status: 'available' | 'other-backend' | 'legacy' | 'unknown' | 'none';
  recovering: boolean;
  recoveryFailed: boolean;
  availabilityOnly: boolean;
}
const emptyResult = (): CompletedResult => ({
  output: '',
  outputOwner: null,
  outputScript: '',
  outputChapters: [],
  outputCachedChapters: 0,
  outputFailedChapters: 0,
});
const ownerRecords = new Map<string, string>();
const resultSlots: Record<Mode, Map<string, CompletedResult>> = {
  stories: new Map(),
  audiobook: new Map(),
};
const legacyResults: Record<Mode, CompletedResult | null> = { stories: null, audiobook: null };
const preferredResults: Record<Mode, CompletedResult | null> = { stories: null, audiobook: null };
const draftGeneration: Record<Mode, number> = { stories: 0, audiobook: 0 };
const latestRender: Record<Mode, Map<string | null, number>> = {
  stories: new Map(),
  audiobook: new Map(),
};
let renderSequence = 0;
const recovery: Record<Mode, { recovering: boolean; recoveryFailed: boolean; revision: number }> = {
  stories: { recovering: false, recoveryFailed: false, revision: 0 },
  audiobook: { recovering: false, recoveryFailed: false, revision: 0 },
};
const resultStates: Record<Mode, LongformResultState> = {
  stories: { status: 'none', recovering: false, recoveryFailed: false, availabilityOnly: false },
  audiobook: { status: 'none', recovering: false, recoveryFailed: false, availabilityOnly: false },
};
const recoveryControllers: Record<Mode, AbortController | null> = {
  stories: null,
  audiobook: null,
};
let authorizationBlocked = false;
let persistenceClosed = false;
let connectionRevision = 0;
let connectionIdentity = '';
let currentOwner: string | null = null;
let ephemeralOwner: string | null = null;
let ephemeralEndpoint = '';
let blockedEndpoint = '';
let ownershipMigrationRequired = false;
const opaqueOwner = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
function restoredResult(value: unknown): CompletedResult | null {
  if (!value || typeof value !== 'object') return null;
  const s = value as Partial<Draft> & { availabilityOnly?: unknown };
  if (typeof s.output !== 'string' || !s.output) return null;
  return {
    output: s.output,
    outputOwner: opaqueOwner(s.outputOwner) ? s.outputOwner : null,
    availabilityOnly: s.availabilityOnly === true,
    outputScript: typeof s.outputScript === 'string' ? s.outputScript : '',
    outputChapters: Array.isArray(s.outputChapters)
      ? s.outputChapters.filter(
          (chapter) =>
            chapter && typeof chapter.title === 'string' && typeof chapter.status === 'string',
        )
      : [],
    outputCachedChapters: typeof s.outputCachedChapters === 'number' ? s.outputCachedChapters : 0,
    outputFailedChapters: typeof s.outputFailedChapters === 'number' ? s.outputFailedChapters : 0,
  };
}
function retainResult(mode: Mode, value: unknown, archived = false): void {
  const result = restoredResult(value);
  if (!result) return;
  preferredResults[mode] = result;
  if (result.outputOwner && (archived || [...ownerRecords.values()].includes(result.outputOwner))) {
    const previous = resultSlots[mode].get(result.outputOwner);
    // The public draft intentionally omits this private warning flag. Its
    // duplicate must not upgrade an availability-only check during hydration.
    if (previous?.output === result.output && previous.availabilityOnly)
      result.availabilityOnly = true;
    resultSlots[mode].set(result.outputOwner, result);
    if (![...ownerRecords.values()].includes(result.outputOwner)) legacyResults[mode] ??= result;
  } else if (!legacyResults[mode] || legacyResults[mode]?.output !== result.output) {
    // Hydration also sees the public draft. Keep the original private legacy
    // evidence when that duplicate came from an availability-only check.
    legacyResults[mode] = result;
  }
}
const drafts = {
  stories: blankLongformDraft(),
  audiobook: blankLongformDraft(),
};
try {
  const saved = JSON.parse(localStorage.getItem(key) || 'null');
  const privateResults = saved?.__resultOwnership;
  if (privateResults?.version === 1) {
    if (Array.isArray(privateResults.owners))
      for (const pair of privateResults.owners) {
        if (
          Array.isArray(pair) &&
          pair.length === 2 &&
          safeStoredIdentity(pair[0]) &&
          opaqueOwner(pair[1])
        )
          ownerRecords.set(pair[0], pair[1]);
        else ownershipMigrationRequired = true;
      }
    for (const mode of ['stories', 'audiobook'] as const) {
      const results = privateResults[mode];
      if (Array.isArray(results?.owned))
        for (const result of results.owned) retainResult(mode, result, true);
      const legacy = restoredResult(results?.legacy);
      if (legacy) legacyResults[mode] = legacy;
      const preferred = restoredResult(results?.preferred);
      if (preferred) preferredResults[mode] = preferred;
    }
  }
  for (const mode of ['stories', 'audiobook'] as const) {
    const s = saved?.[mode];
    if (s && typeof s.script === 'string' && Array.isArray(s.lines))
      drafts[mode] = {
        ...restoreBookOptions(s),
        importText: typeof s.importText === 'string' ? s.importText : '',
        cast: Array.isArray(s.cast)
          ? s.cast.filter(
              (c: Character) => c && typeof c.id === 'string' && typeof c.name === 'string',
            )
          : [],
        globalSpeed:
          typeof s.globalSpeed === 'number' && s.globalSpeed >= 0.5 && s.globalSpeed <= 2
            ? s.globalSpeed
            : 1,
        projectId: typeof s.projectId === 'string' ? s.projectId : null,
        overrides: { ...DEFAULT_OVERRIDES, ...s.overrides },
        voiceCast: Object.fromEntries(
          Object.entries(s.voiceCast || {}).flatMap(([key, value]) =>
            typeof value === 'string' ? [[key, value]] : [],
          ),
        ),
        script: s.script,
        lines: s.lines.filter(
          (line: Line) => line && typeof line.id === 'string' && typeof line.text === 'string',
        ),
        title: typeof s.title === 'string' ? s.title : '',
        voice: typeof s.voice === 'string' ? s.voice : null,
        format: s.format === 'mp3' ? 'mp3' : 'm4b',
        language: typeof s.language === 'string' ? s.language : 'Auto',
        ...emptyResult(),
      };
    retainResult(mode, s);
  }
} catch {
  /* Invalid drafts do not prevent opening the editor. */
}
export const longformSession = new Store<Session>({
  drafts,
  active: null,
  stage: '',
  completed: 0,
  total: 0,
  failed: 0,
  error: null,
  failure: null,
  storageError: false,
  chapters: [],
  stopped: false,
  progress: null,
  startedAt: null,
  lastActivityAt: null,
});
export const useLongformSession = () => useStore(longformSession);
/** Fences document imports that finish after a new dub replaces the Stories draft. */
export const storiesImportEpoch = { current: 0 };
const patch = (value: Partial<Session>) => longformSession.setState((s) => ({ ...s, ...value }));
const optionalFiniteNumber = (value: unknown): number | undefined => {
  if (value === null || value === undefined) return undefined;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : undefined;
};
/** Mirror the live render into the app-wide activity store (notifications, other page). */
function publishActivity() {
  const s = longformSession.state;
  publishLongformFailure(
    s.failedRender && s.error && !s.active
      ? {
          mode: s.failedRender.mode,
          title: s.failedRender.draft.title,
          error: s.error,
          retry: canRetryLongform(s) ? retryLongform : undefined,
          dismiss: dismissLongformError,
        }
      : null,
  );
  publishLongformActivity(
    s.active
      ? {
          mode: s.active,
          title: s.drafts[s.active].title,
          stage: s.stage,
          completed: s.completed,
          total: s.total,
          percent: Math.round(
            s.progress ? s.progress.fraction * 100 : s.total ? (s.completed / s.total) * 100 : 0,
          ),
        }
      : null,
    s.active ? stopLongform : null,
  );
}
const unsubscribeActivity = longformSession.subscribe(publishActivity);
export function editLongform(mode: Mode, value: Partial<Draft>) {
  if (longformSession.state.active || persistenceClosed) return;
  // An explicit output reset is a lifecycle boundary, not a backend switch.
  if ('output' in value) {
    invalidateResults(mode);
    retainResult(mode, { ...longformSession.state.drafts[mode], ...value });
  }
  updateDraft(mode, value);
  if ('output' in value) projectResult(mode);
}
const replacements: Record<Mode, number> = { stories: 0, audiobook: 0 };
/** Counts New/Open/dub replacements, so per-story state (undo history) can start over. */
export const longformReplacements = (mode: Mode) => replacements[mode];
/** New/Open/dub replacement must never inherit a previous draft's backend slots. */
export function replaceLongformDraft(mode: Mode, value: Draft): boolean {
  if (longformSession.state.active || persistenceClosed) return false;
  replacements[mode]++;
  invalidateResults(mode);
  retainResult(mode, value);
  updateDraft(mode, { ...value, ...emptyResult() });
  projectResult(mode);
  return true;
}
function invalidateResults(mode: Mode): void {
  draftGeneration[mode]++;
  latestRender[mode].clear();
  resultSlots[mode].clear();
  legacyResults[mode] = null;
  preferredResults[mode] = null;
  cancelRecovery(mode);
}
function cancelRecovery(mode: Mode): void {
  recoveryControllers[mode]?.abort();
  recoveryControllers[mode] = null;
  recovery[mode] = {
    recovering: false,
    recoveryFailed: false,
    revision: recovery[mode].revision + 1,
  };
}
function normalizedEndpoint(value: string): string | null {
  try {
    const url = new URL(value);
    if (
      !['http:', 'https:'].includes(url.protocol) ||
      url.username ||
      url.password ||
      url.search ||
      url.hash
    )
      return null;
    return url.toString().replace(/\/+$/, '');
  } catch {
    return null;
  }
}
/** Persist canonical destinations only; old raw local paths have unknown provenance. */
function safeStoredIdentity(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  if (value.startsWith('local:')) return opaqueOwner(value.slice(6));
  for (const prefix of ['remote:', 'browser:'])
    if (value.startsWith(prefix))
      return normalizedEndpoint(value.slice(prefix.length)) === value.slice(prefix.length);
  return false;
}
function backendIdentity(): { owner: string | null; connection: string; ephemeral?: string } {
  if (typeof window === 'undefined' || authorizationBlocked) return { owner: null, connection: '' };
  if (window.voicestudio?.backend) {
    const status = getBackendStatusSnapshot();
    const endpoint = normalizedEndpoint(status.baseUrl);
    if (!isBackendReachable(status.stage) || !endpoint) {
      ephemeralOwner = null;
      ephemeralEndpoint = '';
      return { owner: null, connection: '' };
    }
    if (!status.remote && !opaqueOwner(status.dataIdentity)) {
      // Attached/ambiguous roots have no durable ownership proof. Fresh work
      // remains usable for this observed connection, never after reload/restart.
      if (!ephemeralOwner || ephemeralEndpoint !== endpoint) ephemeralOwner = crypto.randomUUID();
      ephemeralEndpoint = endpoint;
      return {
        owner: null,
        connection: JSON.stringify(['ephemeral', endpoint, ephemeralOwner]),
        ephemeral: ephemeralOwner,
      };
    }
    ephemeralOwner = null;
    ephemeralEndpoint = '';
    const owner = status.remote ? `remote:${endpoint}` : `local:${status.dataIdentity}`;
    return { owner, connection: JSON.stringify([owner, endpoint]) };
  }
  const endpoint = normalizedEndpoint(absoluteApiBase());
  return { owner: endpoint ? `browser:${endpoint}` : null, connection: endpoint ?? '' };
}

function synchronizeBackend(): void {
  if (persistenceClosed) return;
  const identity = backendIdentity();
  if (identity.connection !== connectionIdentity) {
    connectionIdentity = identity.connection;
    connectionRevision++;
    for (const mode of ['stories', 'audiobook'] as const) {
      cancelRecovery(mode);
    }
  }
  currentOwner =
    identity.ephemeral ?? (identity.owner ? (ownerRecords.get(identity.owner) ?? null) : null);
  if (identity.owner && !currentOwner && !persistenceClosed) {
    currentOwner = crypto.randomUUID();
    ownerRecords.set(identity.owner, currentOwner);
  }
  for (const mode of ['stories', 'audiobook'] as const) projectResult(mode);
}
function recoveryResult(mode: Mode): CompletedResult | null {
  const preferred = preferredResults[mode];
  return preferred &&
    (!preferred.outputOwner || ![...ownerRecords.values()].includes(preferred.outputOwner))
    ? preferred
    : legacyResults[mode];
}
/** Save/overwrite decisions retain hidden results; rendering projects only the current connection. */
export function snapshotLongformDraft(
  mode: Mode,
  draft = longformSession.state.drafts[mode],
): Draft {
  if (draft !== longformSession.state.drafts[mode]) return draft;
  const result =
    (currentOwner ? resultSlots[mode].get(currentOwner) : null) ??
    preferredResults[mode] ??
    legacyResults[mode];
  if (!result) return draft;
  return {
    ...draft,
    ...Object.fromEntries(resultFields.map((key) => [key, result[key]])),
    outputOwner:
      result.availabilityOnly ||
      !result.outputOwner ||
      ![...ownerRecords.values()].includes(result.outputOwner)
        ? null
        : result.outputOwner,
  };
}
function projectResult(mode: Mode): void {
  const result = currentOwner ? resultSlots[mode].get(currentOwner) : null;
  if (result) preferredResults[mode] = result;
  const previous = resultStates[mode];
  const state: LongformResultState = {
    status: !currentOwner
      ? legacyResults[mode] || resultSlots[mode].size
        ? 'unknown'
        : 'none'
      : result
        ? 'available'
        : recoveryResult(mode)
          ? 'legacy'
          : resultSlots[mode].size
            ? 'other-backend'
            : 'none',
    recovering: recovery[mode].recovering,
    recoveryFailed: recovery[mode].recoveryFailed,
    availabilityOnly: result?.availabilityOnly === true,
  };
  const stateChanged =
    state.status !== previous.status ||
    state.recovering !== previous.recovering ||
    state.recoveryFailed !== previous.recoveryFailed ||
    state.availabilityOnly !== previous.availabilityOnly;
  resultStates[mode] = stateChanged ? state : previous;
  const draft = longformSession.state.drafts[mode];
  // A filename check proves availability, not render ownership. Named projects
  // must require another explicit check rather than promote that weak evidence.
  const projectedOwner =
    result?.availabilityOnly ||
    !result?.outputOwner ||
    ![...ownerRecords.values()].includes(result.outputOwner)
      ? null
      : result.outputOwner;
  const changed = result
    ? resultFields.some(
        (key) => draft[key] !== (key === 'outputOwner' ? projectedOwner : result[key]),
      )
    : Boolean(
        draft.output ||
        draft.outputOwner ||
        draft.outputScript ||
        draft.outputChapters.length ||
        draft.outputCachedChapters ||
        draft.outputFailedChapters,
      );
  if (changed) {
    // Export only proven opaque ownership: endpoint/cache metadata stays private.
    const projected = result
      ? {
          ...Object.fromEntries(resultFields.map((key) => [key, result[key]])),
          outputOwner: projectedOwner,
        }
      : emptyResult();
    updateDraft(mode, projected);
  } else if (stateChanged) patch({});
}
export function getLongformResultState(mode: Mode): LongformResultState {
  return resultStates[mode];
}
/** User-requested availability check; never contacts a saved backend or claims byte identity. */
export async function recoverLegacyLongformResult(mode: Mode): Promise<boolean> {
  const result = recoveryResult(mode);
  if (
    !result ||
    !currentOwner ||
    persistenceClosed ||
    recovery[mode].recovering ||
    longformSession.state.active
  )
    return false;
  const owner = currentOwner;
  const generation = draftGeneration[mode];
  const connection = connectionRevision;
  const attempt = ++recovery[mode].revision;
  const request = new AbortController();
  recoveryControllers[mode] = request;
  let succeeded = false;
  recovery[mode].recovering = true;
  recovery[mode].recoveryFailed = false;
  projectResult(mode);
  const stillCurrent = () =>
    !persistenceClosed &&
    draftGeneration[mode] === generation &&
    connectionRevision === connection &&
    currentOwner === owner &&
    recovery[mode].revision === attempt;
  try {
    const response = await apiFetch('/audio/' + encodeURIComponent(result.output), {
      method: 'HEAD',
      signal: request.signal,
    });
    if (!response.ok || !stillCurrent()) return false;
    const checked = { ...result, outputOwner: owner, availabilityOnly: true };
    resultSlots[mode].set(owner, checked);
    preferredResults[mode] = checked;
    // Availability is not original-byte identity. Keep the original snapshot.
    succeeded = true;
    queuePersistence();
    return true;
  } catch {
    return false;
  } finally {
    if (stillCurrent()) {
      recovery[mode].recovering = false;
      recoveryControllers[mode] = null;
      recovery[mode].recoveryFailed = !succeeded;
      projectResult(mode);
    }
  }
}
const storage = createCoalescedJsonStorage({
  warn: () => patch({ storageError: true }),
});
storage.configurePersistenceRole('main');
export function flushLongformSessionPersistence(): void {
  storage.flushPendingWrites();
}
const removeLifecycle = storage.installPersistenceLifecycleFlush();
if (import.meta.hot)
  import.meta.hot.dispose(() => {
    storage.flushPendingWrites();
    removeLifecycle();
    unsubscribeActivity.unsubscribe();
    unsubscribeBackend();
    window.removeEventListener('ov:auth-required', authRequired);
    window.removeEventListener('storage', authStorageChanged);
    for (const mode of ['stories', 'audiobook'] as const) cancelRecovery(mode);
    controller?.abort();
  });
function updateDraft(mode: Mode, value: Partial<Draft>) {
  const next = {
    ...longformSession.state.drafts,
    [mode]: { ...longformSession.state.drafts[mode], ...value },
  };
  patch({ drafts: next });
  queuePersistence();
}
function queuePersistence(): void {
  if (!persistenceClosed)
    storage.queueJsonWrite(key, () => ({
      ...longformSession.state.drafts,
      __resultOwnership: {
        version: 1,
        owners: [...ownerRecords],
        ...Object.fromEntries(
          (['stories', 'audiobook'] as const).map((mode) => [
            mode,
            {
              owned: [...resultSlots[mode].values()],
              legacy: legacyResults[mode],
              preferred: preferredResults[mode],
            },
          ]),
        ),
      },
    }));
}

/** Prevent queued and pagehide writes from recreating a draft during a confirmed data reset. */
function authRequired(): void {
  blockedEndpoint =
    normalizedEndpoint(
      window.voicestudio?.backend ? getBackendStatusSnapshot().baseUrl : absoluteApiBase(),
    ) ?? '';
  authorizationBlocked = true;
  synchronizeBackend();
}
function authStorageChanged(event: StorageEvent): void {
  if (event.key !== null && event.key !== ADMIN_SESSION_STORAGE_KEY) return;
  const endpoint = normalizedEndpoint(
    window.voicestudio?.backend ? getBackendStatusSnapshot().baseUrl : absoluteApiBase(),
  );
  if (authorizationBlocked && endpoint === blockedEndpoint && getAdminSession(endpoint))
    authorizationBlocked = false;
  connectionRevision++;
  for (const mode of ['stories', 'audiobook'] as const) cancelRecovery(mode);
  synchronizeBackend();
}
window.addEventListener('ov:auth-required', authRequired);
window.addEventListener('storage', authStorageChanged);
const unsubscribeBackend = subscribeBackendStatus(synchronizeBackend);
synchronizeBackend();
if (ownershipMigrationRequired) queuePersistence();
export function clearLongformDraftForReset(): void {
  persistenceClosed = true;
  controller?.abort();
  for (const mode of ['stories', 'audiobook'] as const) {
    invalidateResults(mode);
    projectResult(mode);
  }
  ownerRecords.clear();
  currentOwner = null;
  storage.suspendJsonWrites((candidate) => candidate === key);
  localStorage.removeItem(key);
}
let controller: AbortController | null = null;
export function stopLongform() {
  if (controller) patch({ stopped: true });
  controller?.abort();
}
export function renderBody(mode: Mode, draft: Draft) {
  const names = parseCastNames(
    mode === 'audiobook' ? draft.script : draft.lines.map((line) => line.text).join('\n'),
  );
  const voice_map = Object.fromEntries(
    names
      .filter((name) => castVoice(draft.voiceCast, name))
      .map((name) => [name, castVoice(draft.voiceCast, name)]),
  );
  const common = {
    ...overridesToRequest(draft.overrides, draft.language),
    default_voice: draft.voice,
    voice_map,
    format: draft.format,
    language: draft.language,
    metadata: { ...draft.metadata, title: draft.title },
    loudness: draft.loudness,
    cover_path: draft.cover?.path ?? null,
  };
  return mode === 'audiobook'
    ? { ...common, text: draft.script, lexicon: lexiconMap(draft.lexicon) }
    : {
        ...common,
        chapters: storyToSpans(draft.lines, draft.cast, draft.globalSpeed),
      };
}
/**
 * The chapter results and `done` event the backend recorded for a finished render
 * whose live stream was lost, in order. Replaying the chapters too keeps the cue
 * sheet and player timings complete when the final chapter event was lost with `done`.
 */
async function persistedFinish(
  jobId: string,
  signal: AbortSignal,
): Promise<Record<string, unknown>[] | null> {
  try {
    const path = '/jobs/' + encodeURIComponent(jobId) + '/events';
    interface Page {
      job: { status?: string };
      events: { seq: number; payload: string }[];
      event_watermark: { seq: number };
    }
    const replay: Record<string, unknown>[] = [];
    let done: Record<string, unknown> | null = null;
    let after = 0;
    for (let pages = 0; pages < 50; pages++) {
      const page = await apiJson<Page>(path + '?limit=2000&after_seq=' + after, { signal });
      // A stored `done` event is the completion rule: the backend records it before it
      // marks the job row done, in a separate write, so a still-running status alone
      // must not discard a finished render. A failed or cancelled job never finished.
      if (page.job.status === 'failed' || page.job.status === 'cancelled') return null;
      for (const { seq, payload } of page.events) {
        after = Math.max(after, seq);
        const event = JSON.parse(payload) as Record<string, unknown>;
        if (event.type === 'chapter' || event.type === 'chapter_error') replay.push(event);
        if (event.type === 'done') done = event;
      }
      if (!page.events.length || after >= page.event_watermark.seq) break;
    }
    return done ? [...replay, done] : null;
  } catch {
    // Unreadable history leaves the original stream error visible.
  }
  return null;
}

export async function renderLongform(
  mode: Mode,
  resumeId?: string,
  verification: Verification = 'off',
  selectedTakes?: TakeSelection,
) {
  if (controller || persistenceClosed) return;
  cancelRecovery(mode);
  projectResult(mode);
  const current = new AbortController();
  controller = current;
  const owner = currentOwner;
  const generation = draftGeneration[mode];
  const connection = connectionRevision;
  const operation = ++renderSequence;
  latestRender[mode].set(owner, operation);
  const mayPresent = () =>
    !persistenceClosed &&
    controller === current &&
    draftGeneration[mode] === generation &&
    connectionRevision === connection &&
    !current.signal.aborted;
  const finishActivity = beginAppActivity('longform');
  const draft = longformSession.state.drafts[mode];
  patch({
    active: mode,
    stage: 'starting',
    completed: 0,
    total: 0,
    failed: 0,
    error: null,
    failedRender: undefined,
    failure: null,
    chapters: [],
    stopped: false,
    progress: null,
    startedAt: Date.now(),
    lastActivityAt: Date.now(),
  });
  let done = false;
  let jobId = '';
  let reviewExpired = false;
  let outputChapters: AudiobookRenderChapter[] = [];
  try {
    if (
      !resumeId &&
      !cachedTtsLanguagesSupported(queryClient, mode === 'stories' ? 'longform' : 'audiobook', [
        draft.language,
      ])
    ) {
      throw new Error(tr('languagePicker.chooseSupported'));
    }
    const response = await apiFetch(
      resumeId
        ? '/audiobook/resume/' + encodeURIComponent(resumeId)
        : mode === 'stories'
          ? '/longform/render'
          : '/audiobook',
      {
        method: 'POST',
        signal: current.signal,
        ...(resumeId
          ? {}
          : {
              body: JSON.stringify({
                ...renderBody(mode, draft),
                ...(selectedTakes
                  ? {
                      selected_takes: selectedTakes,
                      review_sources: draft.outputChapters.map(
                        (chapter) =>
                          (chapter.verification as { source?: string } | undefined)?.source ?? '',
                      ),
                    }
                  : {}),
                ...(verification === 'off' ? {} : { verification }),
              }),
              headers: { 'Content-Type': 'application/json' },
            }),
      },
    );
    const onEvent = (event: Record<string, unknown>) => {
      if (current.signal.aborted || persistenceClosed || draftGeneration[mode] !== generation)
        return;
      if (event.type === 'error') {
        reviewExpired = event.review_expired === true;
        const failure = publicFailureFromEvent(event, 'Render failed');
        if (mayPresent()) patch({ failure });
        throw new Error(failure.reason);
      }
      if (event.type === 'started') {
        if (typeof event.job_id === 'string') jobId = event.job_id;
        outputChapters = Array.from({ length: Number(event.chapters) || 0 }, () => ({
          title: '',
          status: 'pending',
        }));
        if (mayPresent())
          patch({
            stage: 'rendering',
            startedAt: Date.now(),
            lastActivityAt: Date.now(),
            total: Number(event.chapters) || 0,
            chapters: outputChapters.map((chapter, index) => ({
              ...chapter,
              status: index === 0 ? 'rendering' : 'pending',
            })),
          });
      }
      if (event.type === 'progress') {
        const progress = parseProgressEvent(event, Date.now());
        if (progress && mayPresent()) patch({ progress, lastActivityAt: progress.receivedAt });
      }
      if (event.type === 'chapter' || event.type === 'chapter_error') {
        const index = Number(event.index);
        if (Number.isInteger(index) && index >= 0 && index < outputChapters.length) {
          const exactMilliseconds = optionalFiniteNumber(event.duration_ms);
          const chapterUpdate: AudiobookRenderChapter = {
            title: typeof event.title === 'string' ? event.title : '',
            status: event.type === 'chapter_error' ? 'failed' : event.cached ? 'cached' : 'done',
            ...(Number.isFinite(Number(event.duration_s))
              ? { duration_s: Number(event.duration_s) }
              : {}),
            ...(event.type === 'chapter_error'
              ? {
                  error:
                    typeof event.reason === 'string'
                      ? event.reason
                      : typeof event.error === 'string'
                        ? event.error
                        : '',
                }
              : {}),
          };
          if (exactMilliseconds !== undefined) chapterUpdate.duration_ms = exactMilliseconds;
          if (event.verification) chapterUpdate.verification = event.verification;
          outputChapters[index] = chapterUpdate;
        }
        if (mayPresent())
          patch({
            lastActivityAt: Date.now(),
            completed: Number(event.index) + 1,
            chapters: outputChapters.map((chapter, chapterIndex) => ({
              ...chapter,
              status:
                chapterIndex === index + 1 && chapter.status === 'pending'
                  ? 'rendering'
                  : chapter.status,
            })),
          });
      }
      if (event.type === 'assembling' && mayPresent()) patch({ stage: 'assembling' });
      if (event.type === 'stopped') {
        done = true;
        if (mayPresent()) patch({ stopped: true });
      }
      if (event.type === 'done' && typeof event.output === 'string' && event.output) {
        done = true;
        const failed = Array.isArray(event.failed_chapters)
          ? event.failed_chapters.length
          : Number(event.failed_chapters) || 0;
        const result: CompletedResult = {
          output: event.output,
          outputOwner: owner,
          // Stories keep the timing key of the lines it was rendered from, so the
          // timeline knows when edits have moved the script away from the audio.
          outputScript: resumeId
            ? ''
            : mode === 'audiobook'
              ? draft.script
              : storyTimingKey(draft.lines, draft.globalSpeed, timingContext(draft)),
          outputChapters: outputChapters.map((chapter) => ({ ...chapter })),
          outputCachedChapters: Number(event.cached_chapters) || 0,
          outputFailedChapters: failed,
        };
        if (
          !persistenceClosed &&
          draftGeneration[mode] === generation &&
          latestRender[mode].get(owner) === operation
        ) {
          if (owner) resultSlots[mode].set(owner, result);
          else legacyResults[mode] = result;
          preferredResults[mode] = result;
          projectResult(mode);
          queuePersistence();
        }
        if (mayPresent()) patch({ failed });
      }
    };
    try {
      await consumeLongformStream(response, onEvent, { signal: current.signal });
      if (!done && !current.signal.aborted)
        throw new Error('Render stream ended before completion');
    } catch (streamError) {
      // The backend persists every event, `done` included, before it streams it, so a
      // connection that drops near the end of a long render (a loaded machine, a
      // reload) still has a finished result to attach (#4090).
      if (done || current.signal.aborted || !jobId) throw streamError;
      const finished = await persistedFinish(jobId, current.signal);
      if (!finished) throw streamError;
      for (const event of finished) {
        // Job history deliberately omits script excerpts and audition clips.
        const live = event.type === 'chapter' && outputChapters[Number(event.index)]?.verification;
        onEvent(live ? { ...event, verification: live } : event);
      }
    }
  } catch (error) {
    if (mayPresent()) {
      patch({
        error: error instanceof Error ? error.message : String(error),
        failedRender: reviewExpired
          ? undefined
          : {
              mode,
              draft,
              verification,
              selectedTakes,
              resumeId: jobId || resumeId,
              connection,
            },
      });
    }
  } finally {
    finishActivity();
    if (controller === current) {
      controller = null;
      patch({ active: null, stage: '' });
    }
  }
}

export function dismissLongformError(): void {
  patch({ error: null, failure: null, failedRender: undefined });
}

function canRetryLongform(session: Session): boolean {
  const failed = session.failedRender;
  return Boolean(
    !session.active &&
    failed &&
    failed.draft === session.drafts[failed.mode] &&
    failed.connection === connectionRevision,
  );
}

async function retryLongform() {
  const session = longformSession.state;
  if (!canRetryLongform(session) || !session.failedRender) return;
  const { mode, resumeId, verification, selectedTakes } = session.failedRender;
  await renderLongform(mode, resumeId, verification, selectedTakes);
}

export function chapterPreviewBody(draft: Draft, chapter_index: number) {
  const body = renderBody('audiobook', draft);
  return {
    ...overridesToRequest(draft.overrides, draft.language),
    text: draft.script,
    chapter_index,
    default_voice: body.default_voice,
    voice_map: body.voice_map,
    language: body.language,
    lexicon: lexiconMap(draft.lexicon),
  };
}
