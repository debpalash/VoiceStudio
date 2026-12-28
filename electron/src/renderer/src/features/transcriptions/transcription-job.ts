import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import i18next from 'i18next';
import { toast } from 'sonner';
import { absoluteApiBase, ApiError, apiJson, isAbortError } from '@/lib/api/client';
import { getBackendStatusSnapshot, subscribeBackendStatus } from '@/hooks/use-backend-status';
import { beginAppActivity } from '@/lib/app-activity';
import { recordActionBreadcrumb } from '@/lib/report-breadcrumb';
import { runRendererTask } from '@/lib/global-error-recovery';
import { captureDiagnosticException, observeDiagnosticConsent } from '@/lib/diagnostic-reports';
import {
  addTranscription,
  loadTranscriptions,
  type TranscriptEntry,
} from '@shared/utils/transcriptionsStore';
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
/** The requests this window is waiting on: what its Cancel stops. */
const activeRequestIds = new Set<string>();
let viewing = false;

/**
 * A file transcription can outlast this page: a 45-minute recording takes long
 * enough for the window to reload (the computer sleeping, a crash, the user).
 * The request carries an id the backend keeps its answer under
 * (`backend/core/retained_requests.py`); the id waits here until the answer is
 * saved, so a reloaded window collects the result instead of losing it.
 */
const PENDING_KEY = 'voicestudio.pending-transcription.v1';
const REQUEST_ID_HEADER = 'X-VoiceStudio-Request-Id';
const POLL_MS = 3000;
/** How long a record waits for its own backend to be the current one again. */
const ELSEWHERE_MS = 24 * 3600 * 1000;

interface PendingTranscription {
  id: string;
  name: string;
  /** The backend holding the answer. Records saved before this have none. */
  origin?: string;
  at?: number;
}

/**
 * A backend's address without credentials, query or trailing slash. The path
 * stays: one host can route to several backends.
 */
function backendAddress(url: string): string {
  const { origin, pathname } = new URL(url);
  return origin + pathname.replace(/\/+$/, '');
}

/**
 * The backend requests go to now. A desktop's own backend is `local` whatever
 * port it got; null until the shell has reported.
 */
function currentOrigin(): string | null {
  try {
    if (!window.voicestudio?.backend) return backendAddress(absoluteApiBase());
    const { remote, baseUrl } = getBackendStatusSnapshot();
    if (!baseUrl) return null;
    return remote ? backendAddress(baseUrl) : 'local';
  } catch {
    return null;
  }
}

/** Startup can run before the desktop shell has said which backend this is. */
function originReported(): Promise<void> {
  if (currentOrigin() !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const stop = subscribeBackendStatus(() => {
      if (currentOrigin() === null) return;
      stop();
      resolve();
    });
  });
}

/** Whether another backend than the current one holds this request. */
function isElsewhere(origin: string | undefined): boolean {
  return origin !== undefined && origin !== currentOrigin();
}

/**
 * Every unsaved request, oldest first. Tabs share this storage, so each one
 * only ever adds or removes its own id.
 */
function readPending(): PendingTranscription[] {
  try {
    const raw = JSON.parse(localStorage.getItem(PENDING_KEY) ?? 'null') as unknown;
    return (Array.isArray(raw) ? raw : [raw]).filter(
      (item): item is PendingTranscription =>
        typeof (item as PendingTranscription | null)?.id === 'string' &&
        typeof (item as PendingTranscription).name === 'string',
    );
  } catch {
    // A corrupt record cannot be collected; the next write replaces it.
    return [];
  }
}

function writePending(pending: PendingTranscription[]): void {
  try {
    if (pending.length) localStorage.setItem(PENDING_KEY, JSON.stringify(pending));
    else localStorage.removeItem(PENDING_KEY);
  } catch {
    // Without storage the job still runs; it just cannot survive a reload.
  }
}

function isPending(id: string): boolean {
  return readPending().some((item) => item.id === id);
}

export function hasPendingTranscription(): boolean {
  return readPending().length > 0;
}

/** The job's outcome is known and saved (or final): drop its pending id and kept answer. */
function settlePending(id: string): void {
  const record = readPending().find((item) => item.id === id);
  writePending(readPending().filter((item) => item.id !== id));
  // Another backend knows nothing of this request.
  if (!isElsewhere(record?.origin)) forgetRequest(id);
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

/** The transcript is saved without speakers; name what to do when access is missing. */
function warnWithoutSpeakers(code: string): void {
  const access = code === 'NO_TOKEN' || code === 'PYANNOTE_LICENSE_REQUIRED';
  toast.warning(
    i18next.t('transcriptions.speakers_unavailable'),
    access
      ? {
          description: i18next.t('failureClass.pyannote_license_required'),
          action: {
            label: i18next.t('modelMaintenance.addHfToken'),
            onClick: openCredentials,
          },
        }
      : undefined,
  );
}

/**
 * Not the job's answer: the desktop proxies answer 502/503 while the backend
 * is unreachable or restarting, and a sleeping computer drops the connection
 * (status 0). Ask again instead of treating these as the outcome.
 */
const TRANSIENT_STATUSES = new Set([0, 502, 503, 504]);

/** The backend holds no answer under this id (expired, evicted, restarted, or collected). */
class RetainedAnswerGone extends ApiError {}

/** The answer cannot be read now (sign-in, another backend); the job is not lost. */
class RetainedAnswerLocked extends Error {}

function isTransient(error: unknown): boolean {
  // A connection that drops while the body is read rejects with a TypeError;
  // a malformed body is a SyntaxError and stays final.
  if (error instanceof TypeError) return true;
  return error instanceof ApiError && TRANSIENT_STATUSES.has(error.status);
}

/** The answer the backend kept for `id`, once the request has finished. */
async function collectRetained(
  id: string,
  origin: string | undefined,
  signal: AbortSignal,
): Promise<TranscriptResult> {
  for (;;) {
    if (isElsewhere(origin)) throw new RetainedAnswerLocked();
    let answer: RetainedAnswer;
    try {
      answer = await apiJson<RetainedAnswer>(`/system/requests/${encodeURIComponent(id)}`, {
        signal,
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        // The backend may have been switched while this was in flight.
        if (isElsewhere(origin)) throw new RetainedAnswerLocked();
        throw new RetainedAnswerGone(404, i18next.t('transcriptions.interrupted'));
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
      // It is final even when its status (a 504 ASR timeout, a 503 load failure)
      // looks like a transient proxy error, so it is settled here.
      settlePending(id);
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

/**
 * Whether this caller may read a kept answer back. A credential-free Docker
 * client may not, so the backend keeps nothing for it: the live connection is
 * its only way to the result. Asked with a throwaway id: "unknown" means yes.
 */
async function canCollectRetained(signal: AbortSignal): Promise<boolean> {
  try {
    await apiJson(`/system/requests/${newRequestId()}`, { signal });
    return true;
  } catch (error) {
    if (isAbortError(error)) throw error;
    return !(error instanceof ApiError && (error.status === 401 || error.status === 403));
  }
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

function openCredentials(): void {
  runRendererTask('Navigate to credentials', async () => {
    const { router } = await import('@/router');
    await router.navigate({ to: '/settings/credentials' });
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
    const retained = await canCollectRetained(ctl.signal);
    const requestId = newRequestId();
    const origin = currentOrigin() ?? undefined;
    if (retained) {
      activeRequestIds.add(requestId);
      writePending([...readPending(), { id: requestId, name: audio.name, origin, at: Date.now() }]);
    }
    let result: TranscriptResult;
    try {
      result = await apiJson<TranscriptResult>('/transcribe', {
        method: 'POST',
        body,
        headers: retained ? { [REQUEST_ID_HEADER]: requestId } : undefined,
        signal: ctl.signal,
      });
    } catch (error) {
      // A dropped connection or a proxy error does not stop the backend:
      // collect the answer it kept. Any other HTTP answer is the job's own.
      if (!retained || isAbortError(error) || !isTransient(error)) {
        if (retained && !isAbortError(error)) settlePending(requestId);
        throw error;
      }
      try {
        result = await collectRetained(requestId, origin, ctl.signal);
      } catch (collectError) {
        // The record waits for its backend; the request's own error stands.
        if (collectError instanceof RetainedAnswerLocked && isElsewhere(origin)) throw error;
        if (!isAbortError(collectError) && settles(collectError)) settlePending(requestId);
        if (!(collectError instanceof RetainedAnswerGone)) throw collectError;
        // Another tab may have collected it first; otherwise it never reached
        // the backend, so the request's own error stands.
        const collected = loadTranscriptions().find((entry) => entry.request_id === requestId);
        if (!collected) throw error;
        result = collected;
      }
    }
    if (ctl.signal.aborted) return (outcome = 'cancelled');
    // Saved first: a failed history write keeps the kept answer for a reload.
    const saved = addTranscription({ ...result, request_id: requestId });
    if (retained) settlePending(requestId);
    if (result.diarization_error) warnWithoutSpeakers(result.diarization_error);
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
    runDeferredResume();
  }
}

/** A resume was asked for while another job held the slot. */
let resumeDeferred = false;

function resumeInBackground(): void {
  runRendererTask('Resume transcription', async () => {
    await resumeTranscription();
  });
}

function runDeferredResume(): void {
  if (!resumeDeferred) return;
  resumeDeferred = false;
  resumeInBackground();
}

/** Collect pending jobs again whenever the window reaches another backend. */
export function watchPendingTranscriptions(): () => void {
  let seen = currentOrigin();
  return subscribeBackendStatus(() => {
    const now = currentOrigin();
    if (now === seen) return;
    seen = now;
    if (now !== null && hasPendingTranscription()) resumeInBackground();
  });
}

/**
 * Collect the transcriptions a previous load of this window (or another tab)
 * started. Called at startup and when the backend changes. All are waited on together, so one that is
 * still running never lets a finished one expire.
 */
export async function resumeTranscription(): Promise<TranscriptionOutcome | null> {
  await originReported();
  if (controller) {
    resumeDeferred = true;
    return null;
  }
  const now = Date.now();
  writePending(
    readPending().filter(
      (item) => !isElsewhere(item.origin) || now - (item.at ?? now) < ELSEWHERE_MS,
    ),
  );
  const mine = readPending().filter((item) => !isElsewhere(item.origin));
  if (!mine.length) return null;
  const ctl = new AbortController();
  controller = ctl;
  for (const { id } of mine) activeRequestIds.add(id);
  transcriptionJob.setState((state) => ({ ...state, running: true, error: null }));
  const finishActivity = beginAppActivity('transcription');
  try {
    const outcomes = await Promise.all(mine.map((pending) => resumeOne(pending, ctl.signal)));
    if (ctl.signal.aborted) return 'cancelled';
    return (
      (['saved', 'failed', 'cancelled'] as const).find((value) => outcomes.includes(value)) ?? null
    );
  } finally {
    finishActivity();
    controller = null;
    activeRequestIds.clear();
    transcriptionJob.setState((state) => ({ ...state, running: false }));
    runDeferredResume();
  }
}

async function resumeOne(
  pending: PendingTranscription,
  signal: AbortSignal,
): Promise<TranscriptionOutcome | null> {
  try {
    const result = await collectRetained(pending.id, pending.origin, signal);
    if (signal.aborted) return 'cancelled';
    addTranscription({ ...result, request_id: pending.id });
    settlePending(pending.id);
    if (result.diarization_error) warnWithoutSpeakers(result.diarization_error);
    if (!viewing) {
      toast.success(i18next.t('transcriptions.title'), {
        description: pending.name,
        action: { label: i18next.t('common.open'), onClick: openTranscriptions },
      });
    }
    return 'saved';
  } catch (error) {
    if (signal.aborted || isAbortError(error)) return 'cancelled';
    // Sign-in or its own backend first: the job stays pending for a later load.
    if (error instanceof RetainedAnswerLocked) return null;
    // Another tab saved or cancelled it while this one was waiting.
    if (error instanceof RetainedAnswerGone && !isPending(pending.id)) return 'cancelled';
    // A failed history write keeps the answer for the next load; others settle.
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
  } finally {
    activeRequestIds.delete(pending.id);
  }
}
