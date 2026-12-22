import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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
vi.mock('i18next', () => ({ default: { t: (key: string) => `t:${key}` } }));
// The backend this window talks to, switchable by a test.
const backendStatus = vi.hoisted(() => ({
  value: { stage: 'ready', baseUrl: '', remote: false } as Record<string, unknown>,
  listeners: new Set<() => void>(),
  set(next: Record<string, unknown>) {
    this.value = { ...this.value, ...next };
    for (const listener of this.listeners) listener();
  },
}));
vi.mock('@/hooks/use-backend-status', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/hooks/use-backend-status')>()),
  getBackendStatusSnapshot: () => backendStatus.value,
  subscribeBackendStatus: (listener: () => void) => {
    backendStatus.listeners.add(listener);
    return () => backendStatus.listeners.delete(listener);
  },
}));

const job = await import('./transcription-job');
const audio = new File(['x'], 'talk.wav');

function respond(
  transcribe: () => Promise<unknown>,
  retained: (init?: RequestInit) => Promise<unknown> = () => Promise.resolve({ forgotten: true }),
) {
  apiJson.mockImplementation((path: string, init?: RequestInit) => {
    if (path.startsWith('/dictation/readiness')) return Promise.resolve({ ready: true });
    if (path === '/api/settings/dictation-refinement') return Promise.resolve({ auto: false });
    if (path.startsWith('/system/requests/')) return retained(init);
    return transcribe();
  });
}

const PENDING_KEY = 'voicestudio.pending-transcriptions.v1';
const requestIdSent = () => {
  const init = apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit;
  return (init.headers as Record<string, string>)['X-VoiceStudio-Request-Id'];
};
const deletes = () =>
  apiJson.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE');

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  backendStatus.value = { stage: 'ready', baseUrl: '', remote: false };
  backendStatus.listeners.clear();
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

it('tags the request so its answer outlives this page, and forgets it once saved', async () => {
  let finish!: (value: unknown) => void;
  respond(() => new Promise((resolve) => (finish = resolve)));
  const run = job.startTranscription(audio, 'accurate');
  await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
  const id = requestIdSent();
  expect(id).toMatch(/^[0-9a-f]{32}$/);
  expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([
    { id, name: 'talk.wav', backend: expect.any(String) },
  ]);
  finish({ text: 'hello' });
  expect(await run).toBe('saved');
  expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  expect(deletes().map(([path]) => path)).toEqual([`/system/requests/${id}`]);
});

it('collects the kept answer when the connection drops mid-job (the computer slept)', async () => {
  const { ApiError } = await import('@/lib/api/client');
  let polls = 0;
  respond(
    () => Promise.reject(new ApiError(0, 'unreachable')),
    (init) => {
      if (init?.method === 'DELETE') return Promise.resolve({ forgotten: true });
      polls += 1;
      return Promise.resolve({ state: 'done', status: 200, body: { text: 'kept' } });
    },
  );
  expect(await job.startTranscription(audio, 'accurate')).toBe('saved');
  expect(polls).toBe(1);
  expect(loadTranscriptions()[0].text).toBe('kept');
});

it('cancel stops the backend work too, not just the wait', async () => {
  respond(
    () =>
      new Promise((_, reject) => {
        const signal = (
          apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit
        ).signal!;
        signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      }),
  );
  const run = job.startTranscription(audio, 'accurate');
  await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
  const id = requestIdSent();
  job.cancelTranscription();
  expect(await run).toBe('cancelled');
  expect(deletes().map(([path]) => path)).toEqual([`/system/requests/${id}`]);
  expect(localStorage.getItem(PENDING_KEY)).toBeNull();
});

describe('after the window reloads', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  });
  afterEach(() => vi.useRealTimers());

  it('shows the job as running and saves the result when the backend finishes', async () => {
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'a'.repeat(32), name: 'talk.m4a' }]));
    const answers = [
      { state: 'running' },
      { state: 'done', status: 200, body: { text: 'after reload', speakers: [] } },
    ];
    respond(
      () => Promise.reject(new Error('no new upload')),
      (init) =>
        Promise.resolve(init?.method === 'DELETE' ? { forgotten: true } : answers.shift()),
    );
    expect(job.hasPendingTranscription()).toBe(true);
    const resumed = job.resumeTranscription();
    await vi.waitFor(() => expect(job.transcriptionJob.state.running).toBe(true));
    await vi.advanceTimersByTimeAsync(3000);
    expect(await resumed).toBe('saved');
    expect(loadTranscriptions()[0].text).toBe('after reload');
    expect(job.transcriptionJob.state.running).toBe(false);
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
    expect(toast.success).toHaveBeenCalledOnce();
  });

  it('says the job was lost when the backend no longer has it', async () => {
    const { ApiError } = await import('@/lib/api/client');
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'b'.repeat(32), name: 'talk.m4a' }]));
    respond(
      () => Promise.reject(new Error('no new upload')),
      (init) =>
        init?.method === 'DELETE'
          ? Promise.resolve({ forgotten: false })
          : Promise.reject(new ApiError(404, 'Unknown request')),
    );
    expect(await job.resumeTranscription()).toBe('failed');
    expect(job.transcriptionJob.state.error?.detail).toBe('t:transcriptions.interrupted');
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });

  it('does nothing without a pending job', async () => {
    expect(await job.resumeTranscription()).toBeNull();
  });
});

describe('review findings (#4900)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('a proxy 502 mid-job collects the kept answer instead of cancelling the work', async () => {
    const { ApiError } = await import('@/lib/api/client');
    const answers = [
      Promise.reject(new ApiError(503, 'Backend unavailable')),
      Promise.resolve({ state: 'done', status: 200, body: { text: 'kept' } }),
    ];
    respond(
      () => Promise.reject(new ApiError(502, 'Backend unavailable')),
      (init) => (init?.method === 'DELETE' ? Promise.resolve({ forgotten: true }) : answers.shift()!),
    );
    const run = job.startTranscription(audio, 'accurate');
    await vi.waitFor(() => expect(answers.length).toBe(1));
    expect(deletes()).toEqual([]);
    await vi.advanceTimersByTimeAsync(3000);
    expect(await run).toBe('saved');
    expect(loadTranscriptions()[0].text).toBe('kept');
    expect(deletes()).toHaveLength(1);
  });

  it('a proxy error for a request the backend never saw reports that error', async () => {
    const { ApiError } = await import('@/lib/api/client');
    respond(
      () => Promise.reject(new ApiError(502, 'Backend unavailable')),
      (init) =>
        init?.method === 'DELETE'
          ? Promise.resolve({ forgotten: false })
          : Promise.reject(new ApiError(404, 'Unknown request')),
    );
    expect(await job.startTranscription(audio, 'accurate')).toBe('failed');
    expect(job.transcriptionJob.state.error?.detail).toBe('Backend unavailable');
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });

  it('a failed history write keeps the kept answer and pending id for a reload', async () => {
    const setItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
      if (key === 'omni_transcriptions') throw new DOMException('full', 'QuotaExceededError');
      return setItem.call(this, key, value);
    });
    respond(() => Promise.resolve({ text: 'too big' }));
    expect(await job.startTranscription(audio, 'accurate')).toBe('failed');
    expect(deletes()).toEqual([]);
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)[0].id).toBe(requestIdSent());
  });

  it('a sign-in prompt on reload keeps the job pending for after sign-in', async () => {
    const { ApiError } = await import('@/lib/api/client');
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'c'.repeat(32), name: 'talk.m4a' }]));
    respond(
      () => Promise.reject(new Error('no new upload')),
      () => Promise.reject(new ApiError(401, 'sign in')),
    );
    expect(await job.resumeTranscription()).toBeNull();
    expect(deletes()).toEqual([]);
    expect(localStorage.getItem(PENDING_KEY)).not.toBeNull();
    expect(job.transcriptionJob.state.error).toBeNull();
    expect(job.transcriptionJob.state.running).toBe(false);
  });
});

describe('more review findings (#4900)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('a second job never overwrites a result that is not saved yet', async () => {
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'd'.repeat(32), name: 'old.m4a' }]));
    respond(() => Promise.resolve({ text: 'new' }));
    expect(await job.startTranscription(audio, 'fast')).toBe('saved');
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([
      { id: 'd'.repeat(32), name: 'old.m4a', backend: '' },
    ]);
  });

  it('cancel stops the backend work even when the pending record could not be stored', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    respond(
      () =>
        new Promise((_, reject) => {
          const signal = (
            apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit
          ).signal!;
          signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        }),
    );
    const run = job.startTranscription(audio, 'accurate');
    await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
    job.cancelTranscription();
    expect(await run).toBe('cancelled');
    expect(deletes().map(([path]) => path)).toEqual([`/system/requests/${requestIdSent()}`]);
  });

  it('a body cut off after the headers collects the kept answer', async () => {
    respond(
      () => Promise.reject(new TypeError('network error')),
      (init) =>
        Promise.resolve(
          init?.method === 'DELETE'
            ? { forgotten: true }
            : { state: 'done', status: 200, body: { text: 'kept' } },
        ),
    );
    expect(await job.startTranscription(audio, 'accurate')).toBe('saved');
    expect(loadTranscriptions()[0].text).toBe('kept');
  });

  it('a job another backend holds is left for when that backend is back', async () => {
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([{ id: 'e'.repeat(32), name: 'a.m4a', backend: 'remote:http://gpu-box:3900' }]),
    );
    respond(() => Promise.reject(new Error('unused')));
    backendStatus.set({ baseUrl: 'http://127.0.0.1:3900', remote: false });
    expect(await job.resumeTranscription()).toBeNull();
    expect(apiJson).not.toHaveBeenCalled();
    expect(localStorage.getItem(PENDING_KEY)).not.toBeNull();
  });
});

describe('third review round (#4900)', () => {
  const ok = (text: string) => (init?: RequestInit) =>
    Promise.resolve(
      init?.method === 'DELETE' ? { forgotten: true } : { state: 'done', status: 200, body: { text } },
    );

  it('a replayed result is saved once, so it never evicts another transcript', async () => {
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'f'.repeat(32), name: 'a.m4a' }]));
    respond(() => Promise.reject(new Error('unused')), ok('same'));
    expect(await job.resumeTranscription()).toBe('saved');
    localStorage.setItem(PENDING_KEY, JSON.stringify([{ id: 'f'.repeat(32), name: 'a.m4a' }]));
    expect(await job.resumeTranscription()).toBe('saved');
    expect(loadTranscriptions().map((entry) => entry.text)).toEqual(['same']);
  });

  it('waits until the backend is known before asking about a job', async () => {
    const { ApiError } = await import('@/lib/api/client');
    backendStatus.value = { stage: 'attaching', baseUrl: '', remote: false };
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([{ id: 'g'.repeat(32), name: 'a.m4a', backend: 'remote:http://gpu-box:3900' }]),
    );
    respond(
      () => Promise.reject(new Error('unused')),
      () => Promise.reject(new ApiError(404, 'Unknown request')),
    );
    const resumed = job.resumeTranscription();
    await Promise.resolve();
    expect(apiJson).not.toHaveBeenCalled();
    // A different backend connects: it never held the job, so it cannot discard it.
    backendStatus.set({ stage: 'ready', baseUrl: 'http://127.0.0.1:3900' });
    expect(await resumed).toBeNull();
    expect(apiJson).not.toHaveBeenCalled();
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toHaveLength(1);
  });

  it('retries a held job when its own backend is connected again', async () => {
    backendStatus.set({ baseUrl: 'http://127.0.0.1:3900' });
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([{ id: 'h'.repeat(32), name: 'a.m4a', backend: 'remote:http://gpu-box:3900' }]),
    );
    respond(() => Promise.reject(new Error('unused')), ok('from the gpu box'));
    const stop = job.watchPendingTranscriptions();
    expect(await job.resumeTranscription()).toBeNull();
    backendStatus.set({ baseUrl: 'http://gpu-box:3900', remote: true });
    await vi.waitFor(() => expect(loadTranscriptions()[0]?.text).toBe('from the gpu box'));
    await vi.waitFor(() => expect(localStorage.getItem(PENDING_KEY)).toBeNull());
    stop();
  });

  it('collects every pending job at once, so a finished one is not left to expire', async () => {
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([
        { id: 'i'.repeat(32), name: 'slow.m4a' },
        { id: 'j'.repeat(32), name: 'done.m4a' },
      ]),
    );
    let releaseSlow = () => {};
    respond(
      () => Promise.reject(new Error('unused')),
      (init) => {
        if (init?.method === 'DELETE') return Promise.resolve({ forgotten: true });
        return new Promise((resolve) => {
          const done = { state: 'done', status: 200, body: { text: 'done' } };
          const path = apiJson.mock.calls.at(-1)![0] as string;
          if (path.includes('j'.repeat(32))) resolve(done);
          else releaseSlow = () => resolve({ ...done, body: { text: 'slow' } });
        });
      },
    );
    const resumed = job.resumeTranscription();
    await vi.waitFor(() => expect(loadTranscriptions()[0]?.text).toBe('done'));
    releaseSlow();
    expect(await resumed).toBe('saved');
    expect(loadTranscriptions().map((entry) => entry.text).sort()).toEqual(['done', 'slow']);
  });

  it('cancel during recovery stops every job being collected', async () => {
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([
        { id: 'k'.repeat(32), name: 'a.m4a' },
        { id: 'l'.repeat(32), name: 'b.m4a' },
      ]),
    );
    respond(
      () => Promise.reject(new Error('unused')),
      (init) =>
        init?.method === 'DELETE'
          ? Promise.resolve({ forgotten: true })
          : new Promise((_, reject) =>
              init?.signal?.addEventListener('abort', () =>
                reject(new DOMException('aborted', 'AbortError')),
              ),
            ),
    );
    const resumed = job.resumeTranscription();
    await vi.waitFor(() => expect(job.transcriptionJob.state.running).toBe(true));
    job.cancelTranscription();
    expect(await resumed).toBe('cancelled');
    expect(deletes().map(([path]) => path).sort()).toEqual([
      `/system/requests/${'k'.repeat(32)}`,
      `/system/requests/${'l'.repeat(32)}`,
    ]);
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });
});
