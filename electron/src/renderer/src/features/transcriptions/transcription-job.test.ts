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

const { absoluteApiBase } = await import('@/lib/api/client');
const job = await import('./transcription-job');
const audio = new File(['x'], 'talk.wav');

function respond(
  transcribe: () => Promise<unknown>,
  retained: (init?: RequestInit) => Promise<unknown> = () => Promise.resolve({ forgotten: true }),
  /** The question asked before each upload: may this caller read kept answers? */
  mayRead: () => Promise<unknown> = () => Promise.resolve({}),
) {
  apiJson.mockImplementation((path: string, init?: RequestInit) => {
    if (path.startsWith('/dictation/readiness')) return Promise.resolve({ ready: true });
    if (path === '/api/settings/dictation-refinement') return Promise.resolve({ auto: false });
    if (path.startsWith('/system/requests/')) {
      const known = (localStorage.getItem(PENDING_KEY) ?? '').includes(path.split('/').pop()!);
      return !known && !init?.method ? mayRead() : retained(init);
    }
    return transcribe();
  });
}

const PENDING_KEY = 'voicestudio.pending-transcription.v1';
const requestIdSent = () => {
  const init = apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit;
  return (init.headers as Record<string, string>)['X-VoiceStudio-Request-Id'];
};
const deletes = () =>
  apiJson.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE');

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
  expect(toast.warning.mock.calls[0][1]).toBeUndefined();

  // Missing access: say what to do and lead there.
  respond(() => Promise.resolve({ text: 'hi', diarization_error: 'NO_TOKEN' }));
  await job.startTranscription(audio, 'accurate', { diarize: true });
  expect(toast.warning).toHaveBeenLastCalledWith(
    expect.any(String),
    expect.objectContaining({
      description: expect.any(String),
      action: expect.objectContaining({ onClick: expect.any(Function) }),
    }),
  );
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
  expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toMatchObject([
    { id, name: 'talk.wav', origin: absoluteApiBase() },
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
    localStorage.setItem(PENDING_KEY, JSON.stringify({ id: 'a'.repeat(32), name: 'talk.m4a' }));
    const answers = [
      { state: 'running' },
      { state: 'done', status: 200, body: { text: 'after reload', speakers: [] } },
    ];
    respond(
      () => Promise.reject(new Error('no new upload')),
      (init) => Promise.resolve(init?.method === 'DELETE' ? { forgotten: true } : answers.shift()),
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
    localStorage.setItem(PENDING_KEY, JSON.stringify({ id: 'b'.repeat(32), name: 'talk.m4a' }));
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
      (init) =>
        init?.method === 'DELETE' ? Promise.resolve({ forgotten: true }) : answers.shift()!,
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
    localStorage.setItem(PENDING_KEY, JSON.stringify({ id: 'c'.repeat(32), name: 'talk.m4a' }));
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

it('settles a kept error answer even when its status looks like a proxy error', async () => {
  const { ApiError } = await import('@/lib/api/client');
  respond(
    () => Promise.reject(new ApiError(0, 'unreachable')),
    (init) =>
      Promise.resolve(
        init?.method === 'DELETE'
          ? { forgotten: true }
          : { state: 'done', status: 504, body: { detail: 'ASR timed out' } },
      ),
  );
  expect(await job.startTranscription(audio, 'accurate')).toBe('failed');
  expect(job.transcriptionJob.state.error?.detail).toBe('ASR timed out');
  expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  expect(deletes()).toHaveLength(1);
});

describe('two tabs (#4900)', () => {
  const other = { id: 'd'.repeat(32), name: 'other.wav' };
  const startHeld = async () => {
    let finish!: (value: unknown) => void;
    respond(
      () =>
        new Promise((resolve, reject) => {
          finish = resolve;
          const signal = (
            apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit
          ).signal!;
          signal.addEventListener('abort', () => reject(new DOMException('a', 'AbortError')));
        }),
    );
    const run = job.startTranscription(audio, 'accurate');
    await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
    const id = requestIdSent();
    // The other tab starts its own request afterwards.
    const pending = JSON.parse(localStorage.getItem(PENDING_KEY)!) as unknown[];
    localStorage.setItem(PENDING_KEY, JSON.stringify([...pending, other]));
    return { run, id, finish: (value: unknown) => finish(value) };
  };

  it('cancel stops its own request and leaves the other one recoverable', async () => {
    const { run, id } = await startHeld();
    job.cancelTranscription();
    expect(await run).toBe('cancelled');
    expect(deletes().map(([path]) => path)).toEqual([`/system/requests/${id}`]);
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([other]);
  });

  it('finishing one keeps the other recoverable', async () => {
    const { run, finish } = await startHeld();
    finish({ text: 'mine' });
    expect(await run).toBe('saved');
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([other]);
  });

  it('an answer both tabs receive is one history row', async () => {
    const { run, id, finish } = await startHeld();
    const { addTranscription } = await import('@shared/utils/transcriptionsStore');
    addTranscription({ text: 'mine', request_id: id });
    finish({ text: 'mine' });
    expect(await run).toBe('saved');
    expect(loadTranscriptions()).toHaveLength(1);
  });

  it('collects every pending request after a reload', async () => {
    localStorage.setItem(
      PENDING_KEY,
      JSON.stringify([{ id: 'e'.repeat(32), name: 'first.wav' }, other]),
    );
    respond(
      () => Promise.reject(new Error('no new upload')),
      (init) =>
        Promise.resolve(
          init?.method === 'DELETE'
            ? { forgotten: true }
            : { state: 'done', status: 200, body: { text: 'kept' } },
        ),
    );
    expect(await job.resumeTranscription()).toBe('saved');
    expect(loadTranscriptions()).toHaveLength(2);
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });
});

describe('dropped bodies, several jobs and other backends (#4900)', () => {
  const record = (letter: string, extra = {}) => ({
    id: letter.repeat(32),
    name: `${letter}.wav`,
    ...extra,
  });
  const done = { state: 'done', status: 200, body: { text: 'kept' } };
  const noUpload = () => Promise.reject(new Error('no new upload'));

  it('recovers when the connection drops while the answer is being read', async () => {
    respond(
      () => Promise.reject(new TypeError('network error')),
      (init) => Promise.resolve(init?.method === 'DELETE' ? { forgotten: true } : done),
    );
    expect(await job.startTranscription(audio, 'accurate')).toBe('saved');
    expect(loadTranscriptions()[0].text).toBe('kept');
  });

  it('a malformed answer is final', async () => {
    respond(() => Promise.reject(new SyntaxError('Unexpected token')));
    expect(await job.startTranscription(audio, 'accurate')).toBe('failed');
    // Nothing is collected: the only read is the question asked before the upload.
    const reads = apiJson.mock.calls.filter(
      ([path, init]) => path.startsWith('/system/requests/') && !init?.method,
    );
    expect(reads).toHaveLength(1);
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });

  it('saves a finished job while an older one is still running', async () => {
    localStorage.setItem(PENDING_KEY, JSON.stringify([record('f'), record('g')]));
    respond(noUpload, (init) => Promise.resolve(init?.method === 'DELETE' ? {} : done));
    const answers = apiJson.getMockImplementation()!;
    apiJson.mockImplementation((path: string, init?: RequestInit) =>
      path.endsWith('f'.repeat(32)) && !init?.method
        ? Promise.resolve({ state: 'running' })
        : answers(path, init),
    );
    const resumed = job.resumeTranscription();
    await vi.waitFor(() => expect(loadTranscriptions()).toHaveLength(1));
    expect(job.transcriptionJob.state.running).toBe(true);
    job.cancelTranscription();
    expect(await resumed).toBe('cancelled');
    expect(localStorage.getItem(PENDING_KEY)).toBeNull();
  });

  it('leaves a request held by another backend untouched', async () => {
    const other = record('h', { origin: 'https://old.example', at: Date.now() });
    localStorage.setItem(PENDING_KEY, JSON.stringify([other]));
    respond(noUpload);
    expect(await job.resumeTranscription()).toBeNull();
    expect(apiJson).not.toHaveBeenCalled();
    expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([other]);
  });

  it('keeps the record when the backend changes before its 404 arrives', async () => {
    const { ApiError } = await import('@/lib/api/client');
    const status = await import('@/hooks/use-backend-status');
    const reported = vi.spyOn(status, 'getBackendStatusSnapshot').mockReturnValue({
      ...status.FALLBACK_BACKEND_STATUS,
      remote: true,
      baseUrl: 'https://user:secret@old.example/studio',
    });
    window.voicestudio = { backend: {} } as never;
    const mine = record('i', { origin: 'https://old.example/studio' });
    localStorage.setItem(PENDING_KEY, JSON.stringify([mine]));
    respond(noUpload, () => {
      reported.mockReturnValue({
        ...status.FALLBACK_BACKEND_STATUS,
        baseUrl: 'http://127.0.0.1:1',
      });
      return Promise.reject(new ApiError(404, 'Unknown request'));
    });
    try {
      expect(await job.resumeTranscription()).toBeNull();
      expect(deletes()).toEqual([]);
      expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([mine]);
    } finally {
      reported.mockRestore();
      delete (window as { voicestudio?: unknown }).voicestudio;
    }
  });

  it('tells two backends behind one host apart by their path', async () => {
    const status = await import('@/hooks/use-backend-status');
    const reported = vi.spyOn(status, 'getBackendStatusSnapshot').mockReturnValue({
      ...status.FALLBACK_BACKEND_STATUS,
      remote: true,
      baseUrl: 'https://host.example/studio-b/',
    });
    window.voicestudio = { backend: {} } as never;
    const other = record('k', { origin: 'https://host.example/studio-a', at: Date.now() });
    const mine = record('l', { origin: 'https://host.example/studio-b' });
    localStorage.setItem(PENDING_KEY, JSON.stringify([other, mine]));
    respond(noUpload, (init) => Promise.resolve(init?.method === 'DELETE' ? {} : done));
    try {
      expect(await job.resumeTranscription()).toBe('saved');
      expect(JSON.parse(localStorage.getItem(PENDING_KEY)!)).toEqual([other]);
    } finally {
      reported.mockRestore();
      delete (window as { voicestudio?: unknown }).voicestudio;
    }
  });

  it('waits for the shell to say which backend this is before judging records', async () => {
    const status = await import('@/hooks/use-backend-status');
    let report!: () => void;
    const snapshot = vi
      .spyOn(status, 'getBackendStatusSnapshot')
      .mockReturnValue(status.FALLBACK_BACKEND_STATUS);
    const subscribe = vi.spyOn(status, 'subscribeBackendStatus').mockImplementation((listener) => {
      report = listener;
      return () => {};
    });
    window.voicestudio = { backend: {} } as never;
    localStorage.setItem(PENDING_KEY, JSON.stringify([record('j', { origin: 'local' })]));
    respond(noUpload, (init) => Promise.resolve(init?.method === 'DELETE' ? {} : done));
    try {
      const resumed = job.resumeTranscription();
      expect(apiJson).not.toHaveBeenCalled();
      snapshot.mockReturnValue({
        ...status.FALLBACK_BACKEND_STATUS,
        baseUrl: 'http://127.0.0.1:1',
      });
      report();
      expect(await resumed).toBe('saved');
    } finally {
      snapshot.mockRestore();
      subscribe.mockRestore();
      delete (window as { voicestudio?: unknown }).voicestudio;
    }
  });
});

describe('a caller that may not read kept answers back (#4900)', () => {
  const locked = async () => {
    const { ApiError } = await import('@/lib/api/client');
    return () => Promise.reject(new ApiError(403, 'authenticated consumer required'));
  };

  it('gets the live answer and leaves nothing pending', async () => {
    let pendingDuring: string | null = 'unset';
    respond(
      () => {
        pendingDuring = localStorage.getItem(PENDING_KEY);
        return Promise.resolve({ text: 'live' });
      },
      undefined,
      await locked(),
    );
    expect(await job.startTranscription(audio, 'fast')).toBe('saved');
    const sent = apiJson.mock.calls.find(([path]) => path === '/transcribe')![1] as RequestInit;
    expect(sent.headers).toBeUndefined();
    expect(pendingDuring).toBeNull();
    expect(deletes()).toEqual([]);
  });

  it('sees the dropped connection itself, not a lost job', async () => {
    const { ApiError } = await import('@/lib/api/client');
    respond(() => Promise.reject(new ApiError(0, 'connection lost')), undefined, await locked());
    expect(await job.startTranscription(audio, 'fast')).toBe('failed');
    expect(job.transcriptionJob.state.error?.detail).toBe('connection lost');
  });
});

it('collects a job when the window connects to its backend again (#4900)', async () => {
  const status = await import('@/hooks/use-backend-status');
  const at = (baseUrl: string) => ({ ...status.FALLBACK_BACKEND_STATUS, remote: true, baseUrl });
  const snapshot = vi
    .spyOn(status, 'getBackendStatusSnapshot')
    .mockReturnValue(at('https://b.example'));
  let changed!: () => void;
  const subscribe = vi.spyOn(status, 'subscribeBackendStatus').mockImplementation((listener) => {
    changed = listener;
    return () => {};
  });
  window.voicestudio = { backend: {} } as never;
  const held = {
    id: 'm'.repeat(32),
    name: 'talk.wav',
    origin: 'https://a.example',
    at: Date.now(),
  };
  localStorage.setItem(PENDING_KEY, JSON.stringify([held]));
  let finish!: (value: unknown) => void;
  respond(
    () => new Promise((resolve) => (finish = resolve)),
    (init) =>
      Promise.resolve(
        init?.method === 'DELETE' ? {} : { state: 'done', status: 200, body: { text: 'kept' } },
      ),
  );
  try {
    const stop = job.watchPendingTranscriptions();
    changed();
    expect(apiJson).not.toHaveBeenCalled();
    // The switch arrives while another job holds the slot: it is retried after.
    const running = job.startTranscription(audio, 'fast');
    await vi.waitFor(() => expect(apiJson).toHaveBeenCalledWith('/transcribe', expect.anything()));
    snapshot.mockReturnValue(at('https://a.example'));
    changed();
    await Promise.resolve();
    finish({ text: 'other' });
    expect(await running).toBe('saved');
    await vi.waitFor(() =>
      expect(loadTranscriptions().map((entry) => entry.text)).toEqual(['kept', 'other']),
    );
    stop();
  } finally {
    snapshot.mockRestore();
    subscribe.mockRestore();
    delete (window as { voicestudio?: unknown }).voicestudio;
  }
});
