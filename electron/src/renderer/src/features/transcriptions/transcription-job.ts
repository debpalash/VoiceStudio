import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import i18next from 'i18next';
import { toast } from 'sonner';
import { ApiError, apiJson, isAbortError } from '@/lib/api/client';
import {
  getBackendStatusSnapshot,
  isBackendReachable,
  subscribeBackendStatus,
} from '@/hooks/use-backend-status';
import { beginAppActivity } from '@/lib/app-activity';
import { recordActionBreadcrumb } from '@/lib/report-breadcrumb';
import { runRendererTask } from '@/lib/global-error-recovery';
import { captureDiagnosticException, observeDiagnosticConsent } from '@/lib/diagnostic-reports';
import { addTranscription, type TranscriptEntry } from '@shared/utils/transcriptionsStore';
import { transcriptionFailureFrom, type TranscriptionFailureState } from './transcription-failure';

export type TranscriptionMode = 'fast' | 'accurate';
export type TranscriptionOutcome = 'saved' | 'not-ready' | 'failed' | 'cancelled' | 'busy';

interface JobState {
  running: boolean;
  awaitingModel: boolean;
  file: File | null;
  error: TranscriptionFailureState | null;
  /** Keep playback independent of subsequent uploads and retries. */
  saved: { id: number; file: File } | null;
}

/**
 * File transcription runs here, not in the page component: leaving the page
 * must not abort the request or drop the result. Only cancelTranscription()
 * aborts.
 */
export const transcriptionJob = new Store<JobState>({
  running: false,
  awaitingModel: false,
  file: null,
  error: null,
  saved: null,
});

let controller: AbortController | null = null;
/** The running requests, kept in memory so Cancel works without storage. */
const activeRequestIds = new Set<string>();
let viewing = false;

/**
 * A file transcription can outlast this page: a 45-minute recording takes long
 * enough for the window to reload (the computer sleeping, a crash, the user).
 * The request carries an id the backend keeps its answer under
 * (`backend/core/retained_requests.py`); the id waits here until the answer is
 * saved, so a reloaded window collects the result instead of losing it.
 */
const PENDING_KEY = 'voicestudio.pending-transcriptions.v1';
const REQUEST_ID_HEADER = 'X-VoiceStudio-Request-Id';
const POLL_MS = 3000;

interface PendingTranscription {
  id: string;
  name: string;
  /** The backend that holds the answer: another one cannot say it is gone. */
  backend: string;
}

/**
 * The backend this window talks to now; '' while that is not known yet (the
 * desktop shell is still attaching). A plain browser tab talks to the backend
 * that served it.
 */
function currentBackend(): string {
  const status = getBackendStatusSnapshot();
  if (status.baseUrl) return `${status.remote ? 'remote' : 'local'}:${status.baseUrl}`;
  if (status.stage !== 'ready' || typeof location === 'undefined') return '';
  return `web:${location.origin}`;
}

/** Resolves with the backend identity once it is known and reachable. */
function knownBackend(signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    let stop = () => {};
    const check = (): boolean => {
      const backend = currentBackend();
      if (!backend || !isBackendReachable(getBackendStatusSnapshot().stage)) return false;
      stop();
      resolve(backend);
      return true;
    };
    if (check()) return;
    stop = subscribeBackendStatus(() => void check());
    signal.addEventListener(
      'abort',
      () => {
        stop();
        reject(new DOMException('Aborted', 'AbortError'));
      },
      { once: true },
    );
  });
}

/** Every job whose result is not saved yet, oldest first. */
function readPending(): PendingTranscription[] {
  try {
    const raw = JSON.parse(localStorage.getItem(PENDING_KEY) ?? '[]') as unknown;
    return (Array.isArray(raw) ? raw : [raw]).flatMap((item) => {
      if (!item || typeof item !== 'object') return [];
      const { id, name, backend } = item as Record<string, unknown>;
      return typeof id === 'string' && typeof name === 'string'
        ? [{ id, name, backend: typeof backend === 'string' ? backend : '' }]
        : [];
    });
  } catch {
    // A corrupt record cannot be collected.
    return [];
  }
}

function writePending(list: PendingTranscription[]): void {
  try {
    if (list.length) localStorage.setItem(PENDING_KEY, JSON.stringify(list));
    else localStorage.removeItem(PENDING_KEY);
  } catch {
    // Without storage the job still runs; it just cannot survive a reload.
  }
}

function addPending(pending: PendingTranscription): void {
  writePending([...readPending().filter((item) => item.id !== pending.id), pending]);
}

function dropPending(id: string): void {
  writePending(readPending().filter((item) => item.id !== id));
}

export function hasPendingTranscription(): boolean {
  return readPending().length > 0;
}

/** The job's outcome is known and saved (or final): drop its pending id and kept answer. */
function settlePending(id: string): void {
  dropPending(id);
  forgetRequest(id);
}

/** Stop the backend's work on a request (if still running) and drop its kept answer. */
function forgetRequest(id: string): void {
  void apiJson(`/system/requests/${encodeURIComponent(id)}`, { method: 'DELETE' }).catch(() => {});
}

interface RetainedAnswer {
  state: 'running' | 'done' | 'cancelled';
  status?: number;
  body?: unknown;
  body_retained?: boolean;
}

function waitFor(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer);
        reject(new DOMException('Aborted', 'AbortError'));
      },
      { once: true },
    );
  });
}

type TranscriptResult = Partial<TranscriptEntry> & { diarization_error?: string };

/**
 * Not the job's answer: the desktop proxies answer 502/503 while the backend
 * is unreachable or restarting, and a sleeping computer drops the connection
 * (status 0). Ask again instead of treating these as the outcome.
 */
const TRANSIENT_STATUSES = new Set([0, 502, 503, 504]);

/**
 * The kept answer cannot be read here yet (sign-in is needed, or the window now
 * talks to another backend): the job is not lost and stays pending.
 */
class RetainedAnswerLocked extends Error {}

function isTransient(error: unknown): boolean {
  // A TypeError is fetch's own network failure, also while reading a body the
  // connection cut off after the headers: the job's answer may still be kept.
  return (
    (error instanceof ApiError && TRANSIENT_STATUSES.has(error.status)) ||
    error instanceof TypeError
  );
}

/** The answer the backend kept for `id`, once the request has finished. */
async function collectRetained(
  id: string,
  signal: AbortSignal,
  backend = '',
): Promise<TranscriptResult> {
  // Only the backend that holds the answer may say it is gone.
  const elsewhere = () => backend !== '' && currentBackend() !== backend;
  for (;;) {
    if (elsewhere()) throw new RetainedAnswerLocked('backend changed');
    let answer: RetainedAnswer;
    try {
      answer = await apiJson<RetainedAnswer>(`/system/requests/${encodeURIComponent(id)}`, {
        signal,
      });
    } catch (error) {
      if (elsewhere()) throw new RetainedAnswerLocked('backend changed');
      if (error instanceof ApiError && error.status === 404) {
        // The backend restarted (or predates kept answers): the work is gone.
        throw new ApiError(404, i18next.t('transcriptions.interrupted'));
      }
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
        throw new RetainedAnswerLocked(error.detail);
      }
      if (!isTransient(error)) throw error;
      await waitFor(POLL_MS, signal);
      continue;
    }
    if (answer.state === 'cancelled') throw new DOMException('Aborted', 'AbortError');
    if (answer.state === 'done') {
      const body = answer.body as Record<string, unknown> | null | undefined;
      const status = answer.status ?? 0;
      if (status >= 200 && status < 300 && body && typeof body === 'object') {
        return body as TranscriptResult;
      }
      // The job's own error answer, with its structured detail for the failure UI.
      const raw = body?.detail;
      const detail = typeof raw === 'string' ? raw : raw ? JSON.stringify(raw) : '';
      throw new ApiError(
        status,
        detail || i18next.t('transcriptions.failed'),
        (body ?? null) as ConstructorParameters<typeof ApiError>[2],
      );
    }
    await waitFor(POLL_MS, signal);
  }
}

/** Whether `error` settles the job, so its pending id and kept answer can go. */
function settles(error: unknown): boolean {
  return !(error instanceof RetainedAnswerLocked) && !isTransient(error);
}

function newRequestId(): string {
  return crypto.randomUUID().replace(/-/g, '');
}

export function useTranscriptionJob(): JobState {
  return useStore(transcriptionJob, (state) => state);
}

/** The page reports whether it is on screen so a background finish can toast. */
export function setTranscriptionsViewing(value: boolean): void {
  viewing = value;
}

export function cancelTranscription(): void {
  controller?.abort();
  // The backend keeps working on a request its client stopped waiting for.
  for (const id of activeRequestIds) settlePending(id);
  activeRequestIds.clear();
}

export function clearTranscriptionFailure(): void {
  transcriptionJob.setState((state) => ({ ...state, error: null }));
}

function openTranscriptions(): void {
  runRendererTask('Navigate to transcriptions', async () => {
    const { router } = await import('@/router');
    await router.navigate({ to: '/transcriptions' });
  });
}

export async function startTranscription(
  audio: File,
  mode: TranscriptionMode,
  options: { diarize?: boolean } = {},
): Promise<TranscriptionOutcome> {
  if (controller) return 'busy';
  const ctl = new AbortController();
  controller = ctl;
  recordActionBreadcrumb(`transcribe:${mode}:start`);
  transcriptionJob.setState((state) => ({
    ...state,
    running: true,
    awaitingModel: false,
    file: audio,
    error: null,
  }));
  const finishActivity = beginAppActivity(mode === 'accurate' ? 'transcription' : 'dictation');
  let outcome: TranscriptionOutcome = 'failed';
  let diagnosticConsent = observeDiagnosticConsent();
  try {
    const ready = await apiJson<{ ready: boolean }>(
      mode === 'accurate' ? '/dictation/readiness?purpose=transcribe' : '/dictation/readiness',
      { signal: ctl.signal },
    );
    if (!ready.ready) {
      outcome = 'not-ready';
      return outcome;
    }
    const body = new FormData();
    body.set('audio', audio);
    body.set('mode', mode);
    // Speaker identification needs the segment timings only accurate mode produces.
    if (options.diarize && mode === 'accurate') body.set('diarize', 'true');
    diagnosticConsent = observeDiagnosticConsent();
    const refinement = await apiJson<{ auto: boolean }>('/api/settings/dictation-refinement', {
      signal: ctl.signal,
    }).catch(() => ({ auto: false }));
    if (ctl.signal.aborted) return (outcome = 'cancelled');
    body.set('refine', String(refinement.auto));
    diagnosticConsent = observeDiagnosticConsent();
    const requestId = newRequestId();
    activeRequestIds.add(requestId);
    const backend = currentBackend();
    addPending({ id: requestId, name: audio.name, backend });
    let result: TranscriptResult;
    try {
      result = await apiJson<TranscriptResult>('/transcribe', {
        method: 'POST',
        body,
        headers: { [REQUEST_ID_HEADER]: requestId },
        signal: ctl.signal,
      });
    } catch (error) {
      // A dropped connection or a proxy error does not stop the backend:
      // collect the answer it kept. Any other HTTP answer is the job's own.
      if (isAbortError(error) || !isTransient(error)) {
        if (!isAbortError(error)) settlePending(requestId);
        throw error;
      }
      try {
        result = await collectRetained(requestId, ctl.signal, backend);
      } catch (collectError) {
        // Another backend now: the job stays pending for when its own is back.
        if (collectError instanceof RetainedAnswerLocked) throw error;
        if (!isAbortError(collectError) && settles(collectError)) settlePending(requestId);
        // Never kept: the request did not reach the backend, so its own error stands.
        if (collectError instanceof ApiError && collectError.status === 404) throw error;
        throw collectError;
      }
    }
    if (ctl.signal.aborted) return (outcome = 'cancelled');
    // Saved first: a failed history write keeps the kept answer for a reload.
    const saved = addTranscription({ ...result, request_id: requestId });
    settlePending(requestId);
    if (result.diarization_error) toast.warning(i18next.t('transcriptions.speakers_unavailable'));
    transcriptionJob.setState((state) => ({ ...state, saved: { id: saved.id, file: audio } }));
    outcome = 'saved';
    if (!viewing) {
      toast.success(i18next.t('transcriptions.title'), {
        description: audio.name,
        action: { label: i18next.t('common.open'), onClick: openTranscriptions },
      });
    }
    return outcome;
  } catch (error) {
    if (ctl.signal.aborted) return (outcome = 'cancelled');
    captureDiagnosticException(error, 'operation_failed', 'transcription', diagnosticConsent);
    const failure = transcriptionFailureFrom(error);
    transcriptionJob.setState((state) => ({ ...state, error: failure }));
    if (!viewing) {
      toast.error(i18next.t('transcriptions.failed'), {
        description: failure.guidance ?? failure.detail,
        action: { label: i18next.t('common.open'), onClick: openTranscriptions },
      });
    }
    return outcome;
  } finally {
    recordActionBreadcrumb(
      `transcribe:${mode}:${outcome === 'saved' ? 'complete' : outcome === 'cancelled' ? 'cancel' : 'error'}`,
    );
    finishActivity();
    controller = null;
    activeRequestIds.clear();
    transcriptionJob.setState((state) => ({
      ...state,
      running: false,
      awaitingModel: outcome === 'not-ready',
    }));
  }
}

/**
 * Collect the transcriptions a previous load of this window started; each kept
 * answer is saved exactly as a live one would be. It waits until the backend
 * is known, so one that never held a job cannot discard it, and collects every
 * pending job at once, so a finished answer is saved before it expires. Jobs
 * another backend holds stay pending; `watchPendingTranscriptions` tries again
 * when the backend changes.
 */
export async function resumeTranscription(): Promise<TranscriptionOutcome | null> {
  if (!readPending().length || controller) return null;
  const ctl = new AbortController();
  controller = ctl;
  let finishActivity: (() => void) | null = null;
  try {
    const backend = await knownBackend(ctl.signal);
    lastResumedFor = backend;
    const pending = readPending().filter((item) => !item.backend || item.backend === backend);
    if (!pending.length) return null;
    transcriptionJob.setState((state) => ({ ...state, running: true, error: null }));
    finishActivity = beginAppActivity('transcription');
    for (const item of pending) activeRequestIds.add(item.id);
    const outcomes = await Promise.all(pending.map((item) => collectOne(item, ctl.signal)));
    return (
      (['cancelled', 'failed', 'saved'] as const).find((outcome) => outcomes.includes(outcome)) ??
      null
    );
  } catch (error) {
    if (isAbortError(error)) return 'cancelled';
    throw error;
  } finally {
    finishActivity?.();
    controller = null;
    activeRequestIds.clear();
    transcriptionJob.setState((state) => ({ ...state, running: false }));
  }
}

let lastResumedFor = '';

/** Retry pending jobs when the window starts talking to another backend. */
export function watchPendingTranscriptions(): () => void {
  return subscribeBackendStatus(() => {
    const backend = currentBackend();
    if (!backend || backend === lastResumedFor || !hasPendingTranscription()) return;
    runRendererTask('Resume transcription', async () => {
      await resumeTranscription();
    });
  });
}

async function collectOne(
  pending: PendingTranscription,
  signal: AbortSignal,
): Promise<TranscriptionOutcome | null> {
  try {
    const result = await collectRetained(pending.id, signal, pending.backend);
    if (signal.aborted) return 'cancelled';
    // Saved first: a failed history write keeps the kept answer for a reload.
    addTranscription({ ...result, request_id: pending.id });
    settlePending(pending.id);
    if (result.diarization_error) toast.warning(i18next.t('transcriptions.speakers_unavailable'));
    if (!viewing) {
      toast.success(i18next.t('transcriptions.title'), {
        description: pending.name,
        action: { label: i18next.t('common.open'), onClick: openTranscriptions },
      });
    }
    return 'saved';
  } catch (error) {
    if (signal.aborted || isAbortError(error)) return 'cancelled';
    // Sign-in first: the job stays pending and resumes on the next load.
    if (error instanceof RetainedAnswerLocked) return null;
    // A final answer (or a result the backend no longer has) settles the job;
    // a failed history write keeps it for the next load.
    if (settles(error) && error instanceof ApiError) settlePending(pending.id);
    const failure = transcriptionFailureFrom(error);
    transcriptionJob.setState((state) => ({ ...state, error: failure }));
    if (!viewing) {
      toast.error(i18next.t('transcriptions.failed'), {
        description: failure.guidance ?? failure.detail,
        action: { label: i18next.t('common.open'), onClick: openTranscriptions },
      });
    }
    return 'failed';
  }
}
