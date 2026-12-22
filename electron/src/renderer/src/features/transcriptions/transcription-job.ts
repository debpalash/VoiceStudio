import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import i18next from 'i18next';
import { toast } from 'sonner';
import { ApiError, apiJson, isAbortError } from '@/lib/api/client';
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
/** The request this window's job is waiting on: what its Cancel stops. */
let activeRequestId: string | null = null;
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

interface PendingTranscription {
  id: string;
  name: string;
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
  writePending(readPending().filter((item) => item.id !== id));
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

/** The backend holds no answer under this id (expired, evicted, restarted, or collected). */
class RetainedAnswerGone extends ApiError {}

/** Sign-in is needed before the kept answer can be read; the job is not lost. */
class RetainedAnswerLocked extends Error {}

function isTransient(error: unknown): boolean {
  return error instanceof ApiError && TRANSIENT_STATUSES.has(error.status);
}

/** The answer the backend kept for `id`, once the request has finished. */
async function collectRetained(id: string, signal: AbortSignal): Promise<TranscriptResult> {
  for (;;) {
    let answer: RetainedAnswer;
    try {
      answer = await apiJson<RetainedAnswer>(`/system/requests/${encodeURIComponent(id)}`, {
        signal,
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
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
  if (activeRequestId) settlePending(activeRequestId);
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
    activeRequestId = requestId;
    writePending([...readPending(), { id: requestId, name: audio.name }]);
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
        result = await collectRetained(requestId, ctl.signal);
      } catch (collectError) {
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
    activeRequestId = null;
    transcriptionJob.setState((state) => ({
      ...state,
      running: false,
      awaitingModel: outcome === 'not-ready',
    }));
  }
}

/**
 * Collect the transcriptions a previous load of this window (or another tab)
 * started. Called once at startup; each kept answer is saved as a live one
 * would be.
 */
export async function resumeTranscription(): Promise<TranscriptionOutcome | null> {
  let outcome: TranscriptionOutcome | null = null;
  for (const { id } of readPending()) {
    const pending = readPending().find((item) => item.id === id);
    if (!pending) continue;
    if (controller) break;
    outcome = await resumeOne(pending);
    if (outcome === null) break;
  }
  return outcome;
}

async function resumeOne(pending: PendingTranscription): Promise<TranscriptionOutcome | null> {
  const ctl = new AbortController();
  controller = ctl;
  activeRequestId = pending.id;
  transcriptionJob.setState((state) => ({ ...state, running: true, error: null }));
  const finishActivity = beginAppActivity('transcription');
  try {
    const result = await collectRetained(pending.id, ctl.signal);
    if (ctl.signal.aborted) return 'cancelled';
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
    if (ctl.signal.aborted || isAbortError(error)) return 'cancelled';
    // Sign-in first: the job stays pending and resumes on the next load.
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
    finishActivity();
    controller = null;
    activeRequestId = null;
    transcriptionJob.setState((state) => ({ ...state, running: false }));
  }
}
