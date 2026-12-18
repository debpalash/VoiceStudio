import { beforeEach, expect, it, vi } from 'vitest';
import { loadTranscriptions } from '@shared/utils/transcriptionsStore';

const apiJson = vi.fn();
const toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn() };
const diagnosticCapture = vi.fn();
vi.mock('@/lib/diagnostic-reports', () => ({
  captureDiagnosticException: diagnosticCapture,
  observeDiagnosticConsent: () => null,
  initializeDiagnosticReporting: vi.fn(),
}));
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: (...args: unknown[]) => apiJson(...args),
}));
vi.mock('sonner', () => ({ toast }));

const job = await import('./transcription-job');
const audio = new File(['x'], 'talk.wav');

function respond(transcribe: () => Promise<unknown>) {
  apiJson.mockImplementation((path: string) => {
    if (path.startsWith('/dictation/readiness')) return Promise.resolve({ ready: true });
    if (path === '/api/settings/dictation-refinement') return Promise.resolve({ auto: false });
    return transcribe();
  });
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  job.setTranscriptionsViewing(false);
  job.clearTranscriptionFailure();
});

it('saves the result and toasts when the page was left mid-job', async () => {
  let finish!: (value: unknown) => void;
  respond(() => new Promise((resolve) => (finish = resolve)));
  const run = job.startTranscription(audio, 'fast');
  await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
  // Page unmounts: nothing may abort the request.
  job.setTranscriptionsViewing(false);
  finish({ text: 'hello', language: 'en', segments: [] });
  expect(await run).toBe('saved');
  expect(loadTranscriptions()[0].text).toBe('hello');
  expect(job.transcriptionJob.state.saved?.id).toBe(loadTranscriptions()[0].id);
  expect(job.transcriptionJob.state.running).toBe(false);
  expect(toast.success).toHaveBeenCalledOnce();
});

it('does not toast when the page is visible', async () => {
  respond(() => Promise.resolve({ text: 'hi' }));
  job.setTranscriptionsViewing(true);
  expect(await job.startTranscription(audio, 'fast')).toBe('saved');
  expect(toast.success).not.toHaveBeenCalled();
});

it('cancel aborts the request and saves nothing', async () => {
  respond(
    () =>
      new Promise((_, reject) => {
        const signal = apiJson.mock.calls.at(-1)![1].signal as AbortSignal;
        signal.addEventListener('abort', () => reject(new Error('aborted')));
      }),
  );
  const run = job.startTranscription(audio, 'accurate');
  await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
  job.cancelTranscription();
  expect(await run).toBe('cancelled');
  expect(loadTranscriptions()).toEqual([]);
  expect(job.transcriptionJob.state.error).toBeNull();
  expect(diagnosticCapture).not.toHaveBeenCalled();
});

it('reports a failure while away and keeps it for the page', async () => {
  respond(() => Promise.reject(new Error('boom')));
  expect(await job.startTranscription(audio, 'fast')).toBe('failed');
  expect(job.transcriptionJob.state.error?.detail).toBe('boom');
  expect(toast.error).toHaveBeenCalledOnce();
  expect(diagnosticCapture).toHaveBeenCalledWith(
    expect.any(Error),
    'operation_failed',
    'transcription',
    null,
  );
});

it('refuses a second job while one is running', async () => {
  let finish!: (value: unknown) => void;
  respond(() => new Promise((resolve) => (finish = resolve)));
  const first = job.startTranscription(audio, 'fast');
  await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
  expect(await job.startTranscription(audio, 'fast')).toBe('busy');
  finish({ text: 'x' });
  await first;
});

const sentForm = () =>
  apiJson.mock.calls.find(([path]) => path === '/transcribe')![1].body as FormData;

it('asks for speaker identification only in accurate mode', async () => {
  respond(() => Promise.resolve({ text: 'x' }));
  await job.startTranscription(audio, 'accurate', { diarize: true });
  expect(sentForm().get('diarize')).toBe('true');
  apiJson.mockClear();
  await job.startTranscription(audio, 'fast', { diarize: true });
  expect(sentForm().get('diarize')).toBeNull();
  apiJson.mockClear();
  await job.startTranscription(audio, 'accurate');
  expect(sentForm().get('diarize')).toBeNull();
});

it('keeps speaker labels and warns when identification was unavailable', async () => {
  respond(() =>
    Promise.resolve({
      text: 'hi',
      segments: [{ start: 0, end: 1, text: 'hi', speaker: 'Speaker 1' }],
      speakers: ['Speaker 1'],
    }),
  );
  await job.startTranscription(audio, 'accurate', { diarize: true });
  expect(loadTranscriptions()[0]).toMatchObject({
    speakers: ['Speaker 1'],
    segments: [{ speaker: 'Speaker 1' }],
  });
  expect(toast.warning).not.toHaveBeenCalled();

  respond(() => Promise.resolve({ text: 'hi', diarization_error: 'MODEL_MISSING' }));
  await job.startTranscription(audio, 'accurate', { diarize: true });
  expect(toast.warning).toHaveBeenCalledOnce();
});

it('keeps the chosen audio available to retry after model setup', async () => {
  apiJson.mockResolvedValueOnce({ ready: false });
  expect(await job.startTranscription(audio, 'fast')).toBe('not-ready');
  expect(job.transcriptionJob.state.file).toBe(audio);
  expect(job.transcriptionJob.state.awaitingModel).toBe(true);
  respond(() => Promise.resolve({ text: 'hi' }));
  expect(await job.startTranscription(audio, 'fast')).toBe('saved');
  expect(job.transcriptionJob.state.awaitingModel).toBe(false);
});

it('keeps the saved waveform paired with its entry when a later upload fails', async () => {
  respond(() => Promise.resolve({ text: 'First' }));
  await job.startTranscription(audio, 'fast');
  const second = new File(['b'], 'other.wav');
  respond(() => Promise.reject(new Error('failed')));
  await job.startTranscription(second, 'fast');
  expect(job.transcriptionJob.state.file).toBe(second);
  expect(job.transcriptionJob.state.saved).toEqual({ id: loadTranscriptions()[0].id, file: audio });
});
