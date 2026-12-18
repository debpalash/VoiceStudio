import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import i18next from 'i18next';
import { toast } from 'sonner';
import { apiJson } from '@/lib/api/client';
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
let viewing = false;

export function useTranscriptionJob(): JobState {
  return useStore(transcriptionJob, (state) => state);
}

/** The page reports whether it is on screen so a background finish can toast. */
export function setTranscriptionsViewing(value: boolean): void {
  viewing = value;
}

export function cancelTranscription(): void {
  controller?.abort();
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
    const result = await apiJson<Partial<TranscriptEntry> & { diarization_error?: string }>(
      '/transcribe',
      {
        method: 'POST',
        body,
        signal: ctl.signal,
      },
    );
    if (ctl.signal.aborted) return (outcome = 'cancelled');
    const saved = addTranscription(result);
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
    transcriptionJob.setState((state) => ({
      ...state,
      running: false,
      awaitingModel: outcome === 'not-ready',
    }));
  }
}
