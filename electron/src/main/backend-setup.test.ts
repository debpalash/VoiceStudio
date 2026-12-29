// @vitest-environment node
import { beforeEach, afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { EventEmitter } from 'node:events';
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer, type AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { downloadProxyEnv, useResolvedProxy } from './proxy-env';
import { setProxyResolver } from './system-proxy';
const mocks = vi.hoisted(() => ({
  saveTorchVariant: vi.fn(),
  runtimeConfig: null as {
    root: string;
    owned: boolean;
    scoped?: boolean;
    existing?: string[];
  } | null,
  existingProject: false,
  existingRoot: false,
  rootEntries: ['.python'] as string[],
  rootEntryIsFile: true,
  dependencies: vi.fn(async (_project?: string) => true),
  ready: vi.fn(async () => false),
  compatible: vi.fn(async () => false),
  interrupted: vi.fn(async () => false),
  previouslyInstalled: vi.fn(async (_project?: string) => false),
  install: vi.fn(),
  promoteCaches: vi.fn(),
  rm: vi.fn(),
  stage: vi.fn(),
  spawn: vi.fn(),
  inFlight: vi.fn(async (_cache: string) => 0),
  hosts: vi.fn(async () => new Map<string, string>()),
  pinCpu: vi.fn(async (_dataDir: string) => {}),
}));
vi.mock('./compute-device-pref', () => ({ pinComputeDeviceToCpu: mocks.pinCpu }));
vi.mock('electron', () => ({ app: { isPackaged: true, getPath: () => '/private/voicestudio' } }));
// The setup screen's hardware line follows the torch choice in the environment.
// Probes stay pending until a test settles them, so a race can be ordered.
const hardwareProbes = vi.hoisted(
  () => [] as { variant: string | undefined; resolve: (value: unknown) => void }[],
);
vi.mock('./setup-hardware', () => ({
  detectSetupHardware: () =>
    new Promise((resolve) =>
      hardwareProbes.push({ variant: process.env.OMNIVOICE_TORCH_VARIANT, resolve }),
    ),
}));
/** Settles pending probes newest first, so an older (stale) result lands last. */
function settleHardwareProbes() {
  for (const probe of hardwareProbes.splice(0).reverse())
    probe.resolve(
      probe.variant === 'cpu'
        ? { build: 'cpu', reason: 'explicit' }
        : { gpu: 'NVIDIA Test GPU', build: 'cuda' },
    );
}
vi.mock('node:child_process', () => ({ spawn: mocks.spawn, spawnSync: vi.fn() }));
vi.mock('node:fs', async (importOriginal) => {
  const original = await importOriginal<typeof import('node:fs')>();
  return {
    ...original,
    readFileSync: (...args: Parameters<typeof original.readFileSync>) =>
      String(args[0]).endsWith('runtime-location.json') && mocks.runtimeConfig
        ? JSON.stringify(mocks.runtimeConfig)
        : original.readFileSync(...args),
    mkdirSync: (...args: Parameters<typeof original.mkdirSync>) =>
      String(args[0]).includes('private') ? undefined : original.mkdirSync(...args),
    existsSync: (path: Parameters<typeof original.existsSync>[0]) =>
      String(path).includes('selected')
        ? String(path).endsWith('project')
          ? mocks.existingProject
          : mocks.existingRoot
        : original.existsSync(path),
    readdirSync: ((path: Parameters<typeof original.readdirSync>[0], ...rest: unknown[]) => {
      if (!String(path).includes('selected'))
        return (original.readdirSync as (...args: unknown[]) => unknown)(path, ...rest);
      if (!mocks.existingRoot)
        throw Object.assign(new Error(`ENOENT: ${String(path)}`), { code: 'ENOENT' });
      const names = mocks.existingProject ? [...mocks.rootEntries, 'project'] : mocks.rootEntries;
      return (rest[0] as { withFileTypes?: boolean })?.withFileTypes
        ? names.map((name) => ({ name, isFile: () => mocks.rootEntryIsFile }))
        : names;
    }) as typeof original.readdirSync,
  };
});
vi.mock('./replace-file-sync', () => ({
  replaceFileSync: (_path: string, data: string) => {
    mocks.runtimeConfig = JSON.parse(data);
  },
}));
vi.mock('node:fs/promises', () => ({ rm: mocks.rm }));
vi.mock('./runtime-project', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./runtime-project')>()),
  primeTorchVariantProbe: async () => {},
  MISSING_SYSTEM_LIBRARY_CODE: 'MISSING_SYSTEM_LIBRARY',
  OUTDATED_SYSTEM_LIBRARY_CODE: 'OUTDATED_SYSTEM_LIBRARY',
  TORCH_DLL_INIT_FAILED_CODE: 'TORCH_DLL_INIT_FAILED',
  RUNTIME_FILES_LOCKED_CODE: 'RUNTIME_FILES_LOCKED',
  runtimeDependenciesReady: mocks.dependencies,
  runtimeReady: mocks.ready,
  runtimeCompatible: mocks.compatible,
  runtimeInstallInterrupted: mocks.interrupted,
  installRuntime: mocks.install,
  promoteLegacyRuntimeCaches: mocks.promoteCaches,
  stageRuntimeSources: mocks.stage,
  runtimePython: (root: string) => root + '/.venv/bin/python',
  runtimeDownloadHosts: mocks.hosts,
  runtimeUvCache: (project: string) => project + '/../.uv-cache',
  resolveTorchVariant: () => {
    const raw = process.env.OMNIVOICE_TORCH_VARIANT;
    return { variant: raw === 'cpu' ? 'cpu' : 'default', explicit: Boolean(raw) };
  },
  cpuTorchApplies: () => true,
}));
vi.mock('./runtime-repair', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./runtime-repair')>()),
  runtimeWasInstalled: mocks.previouslyInstalled,
}));
vi.mock('./torch-choice', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./torch-choice')>()),
  rememberTorchVariant: vi.fn(),
  saveTorchVariant: mocks.saveTorchVariant,
}));
vi.mock('./setup-downloads', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./setup-downloads')>()),
  inFlightDownloadBytes: mocks.inFlight,
}));
import {
  BackendSupervisor,
  bundledGgufBinPath,
  bundledUvPath,
  bundledWebUiPath,
  isExpectedPipeClose,
  managedBackendSpawnOptions,
  bundledUvEnv,
  isUnsupportedPlatform,
  platformSetupIssue,
} from './backend';
import { app } from 'electron';
import { SetupLog } from './setup-log';

it('waits for pending setup log writes before shutdown completes without a backend child', async () => {
  let finish!: () => void;
  const persisted = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const flush = vi.spyOn(SetupLog.prototype, 'flush').mockReturnValue(persisted);
  const supervisor = new BackendSupervisor();
  let stopped = false;
  const shutdown = supervisor.shutdown().then(() => {
    stopped = true;
  });
  try {
    await vi.waitFor(() => expect(flush).toHaveBeenCalled());
    expect(stopped).toBe(false);
  } finally {
    finish();
    await shutdown;
  }
  expect(stopped).toBe(true);
});

beforeEach(() => {
  // Generic installation fixtures need a supported host. Intel cases override it.
  if (process.platform === 'darwin') vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  mocks.runtimeConfig = null;
  mocks.existingProject = false;
  mocks.existingRoot = false;
  mocks.rootEntries = ['.python'];
  mocks.rootEntryIsFile = true;
  mocks.dependencies.mockResolvedValue(true);
  mocks.ready.mockResolvedValue(false);
  mocks.compatible.mockResolvedValue(false);
  mocks.interrupted.mockResolvedValue(false);
  mocks.previouslyInstalled.mockResolvedValue(false);
  mocks.promoteCaches.mockResolvedValue(undefined);
});

it('resolves the packaged uv executable for each desktop platform', () => {
  const normalized = (value: string) => value.replaceAll('\\', '/');
  expect(normalized(bundledUvPath('/resources', 'win32'))).toBe('/resources/tools/uv.exe');
  expect(normalized(bundledUvPath('/resources', 'darwin'))).toBe('/resources/tools/uv');
  expect(normalized(bundledUvPath('/resources', 'linux'))).toBe('/resources/tools/uv');
});

it('reports a resumable runtime when startup finds an interrupted install marker', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.previouslyInstalled.mockResolvedValue(true);
  mocks.interrupted.mockResolvedValue(true);
  mocks.install.mockRejectedValue(new Error('offline'));
  const supervisor = new BackendSupervisor();

  try {
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.runtimeInterrupted).toBe(true);
    expect(supervisor.status.failure).toBeUndefined();
    expect(mocks.install).not.toHaveBeenCalled();

    await supervisor.setupRuntime();
    expect(mocks.install).toHaveBeenCalledOnce();
    expect(supervisor.status.runtimeInterrupted).toBe(true);
    expect(supervisor.status.runtimeRepairFailed).toBeUndefined();
  } finally {
    await supervisor.shutdown();
  }
});

it('keeps setup status readable for Windows ARM64 with an unsupported ROCm override', async () => {
  vi.spyOn(process, 'platform', 'get').mockReturnValue('win32');
  vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
  vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.setupRequiredGib).toBe(9);
    expect(mocks.install).not.toHaveBeenCalled();
  } finally {
    await supervisor.shutdown();
  }
});

it('waits for a terminal-owned backend during startup without spawning or staging', async () => {
  vi.useFakeTimers();
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  let ready = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify({ status: ready ? 'ok' : 'starting', version: 'test' }), {
          status: ready ? 200 : 503,
          headers: { 'x-omnivoice-backend': 'test' },
        }),
    ),
  );
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    expect(supervisor.status.stage).toBe('attaching');
    expect(mocks.spawn).not.toHaveBeenCalled();
    expect(mocks.stage).not.toHaveBeenCalled();
    ready = true;
    await vi.advanceTimersByTimeAsync(1000);
    expect(supervisor.status.stage).toBe('ready');
    expect(supervisor.status.managed).toBe(false);
    await supervisor.shutdown();
    expect(mocks.spawn).not.toHaveBeenCalled();
  } finally {
    await supervisor.shutdown();
    vi.useRealTimers();
  }
});

it('publishes packaged startup preflight failures instead of rejecting startup', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.ready.mockRejectedValueOnce(new Error('runtime metadata unreadable'));
  const supervisor = new BackendSupervisor();

  await expect(supervisor.start()).resolves.toBeUndefined();

  expect(supervisor.status.stage).toBe('failed');
  expect(supervisor.status.message).toBe('runtime metadata unreadable');
  expect(supervisor.status.logTail).toContain('runtime metadata unreadable');
  await supervisor.shutdown();
});

it('passes a live nested-operation drain descriptor to POSIX managed backends', () => {
  const linux = managedBackendSpawnOptions(3900, 'auto', 'linux');
  expect(linux.drainFd).toBe(3);
  expect(linux.stdio).toEqual(['pipe', 'pipe', 'pipe', 'pipe']);
  expect(linux.env.OMNIVOICE_DESKTOP_CONTAINED).toBe('1');
  expect(linux.env.OMNIVOICE_DESKTOP_DRAIN_FD).toBe('3');

  const windows = managedBackendSpawnOptions(3900, 'auto', 'win32');
  expect(windows.drainFd).toBeNull();
  expect(windows.stdio).toEqual(['pipe', 'pipe', 'pipe']);
  expect(windows.env.OMNIVOICE_DESKTOP_DRAIN_FD).toBeUndefined();
});

it('leaves the serial weight-load default to the backend so .env can override it', () => {
  const saved = process.env.HF_DEACTIVATE_ASYNC_LOAD;
  try {
    delete process.env.HF_DEACTIVATE_ASYNC_LOAD;
    for (const platform of ['win32', 'linux', 'darwin'] as const) {
      const env = managedBackendSpawnOptions(3900, 'auto', platform).env;
      expect(env.HF_DEACTIVATE_ASYNC_LOAD).toBeUndefined();
    }
    // An inherited value passes through once, never duplicated under another casing.
    process.env.HF_DEACTIVATE_ASYNC_LOAD = '0';
    const env = managedBackendSpawnOptions(3900, 'auto', 'win32').env;
    const keys = Object.keys(env).filter((k) => k.toUpperCase() === 'HF_DEACTIVATE_ASYNC_LOAD');
    expect(keys).toHaveLength(1);
    expect(env.HF_DEACTIVATE_ASYNC_LOAD).toBe('0');
  } finally {
    if (saved === undefined) delete process.env.HF_DEACTIVATE_ASYNC_LOAD;
    else process.env.HF_DEACTIVATE_ASYNC_LOAD = saved;
  }
});

it('recognizes only expected child-pipe close errors', () => {
  expect(isExpectedPipeClose(Object.assign(new Error('closed'), { code: 'EPIPE' }))).toBe(true);
  expect(isExpectedPipeClose(Object.assign(new Error('reset'), { code: 'ECONNRESET' }))).toBe(true);
  expect(
    isExpectedPipeClose(
      Object.assign(new Error('premature'), { code: 'ERR_STREAM_PREMATURE_CLOSE' }),
    ),
  ).toBe(true);
  expect(isExpectedPipeClose(Object.assign(new Error('disk'), { code: 'EIO' }))).toBe(false);
  expect(isExpectedPipeClose(new Error('broken pipe text without a pipe code'))).toBe(false);
});

it('drains partial output without crashing when a child output pipe closes', () => {
  const supervisor = new BackendSupervisor();
  const stream = Object.assign(new EventEmitter(), { setEncoding: vi.fn() });
  const internal = supervisor as unknown as {
    attachLineReader: (readable: NodeJS.ReadableStream, kind: 'out' | 'err') => void;
  };

  internal.attachLineReader(stream as unknown as NodeJS.ReadableStream, 'out');
  stream.emit('data', 'VOICESTUDIO_IMPORT=torch\nlast useful line');
  expect(() =>
    stream.emit('error', Object.assign(new Error('pipe closed'), { code: 'EPIPE' })),
  ).not.toThrow();
  expect(supervisor.status.logTail).toContain('last useful line');
  expect(supervisor.status.logTail).not.toContain('pipe closed');
  // Setup shows these lines: a probe marker reads as words.
  expect(supervisor.status.logTail).toContain('Checking torch');
});

it('uses the lightweight health contract for recurring liveness probes', async () => {
  const fetchMock = vi.fn(
    async (_input: string | URL | Request) =>
      new Response(JSON.stringify({ status: 'ok', version: '0.5.2' }), {
        status: 200,
        headers: { 'content-type': 'application/json', 'x-omnivoice-backend': '0.5.2' },
      }),
  );
  vi.stubGlobal('fetch', fetchMock);
  const supervisor = new BackendSupervisor();

  const ready = await (supervisor as unknown as { probe: () => Promise<boolean> }).probe();

  expect(ready).toBe(true);
  expect(fetchMock).toHaveBeenCalledOnce();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/health$/);
  expect(String(fetchMock.mock.calls[0]?.[0])).not.toContain('/system/info');
  await supervisor.shutdown();
});

it('attaches to a healthy replacement instead of reporting its exited child as crashed', async () => {
  vi.useFakeTimers();
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValue(
      new Response(JSON.stringify({ status: 'ok', version: '0.5.2' }), {
        status: 200,
        headers: { 'content-type': 'application/json', 'x-omnivoice-backend': '0.5.2' },
      }),
    );
  vi.stubGlobal('fetch', fetchMock);
  const child = Object.assign(new EventEmitter(), {
    stdin: null,
    stdout: null,
    stderr: null,
    exitCode: null,
    signalCode: null,
    pid: 123,
  });
  mocks.spawn.mockReturnValueOnce(child);
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    spawnChild: (plan: { argv: string[]; cwd: string }, generation: number) => void;
  };
  internal.generation = 1;
  internal.spawnChild({ argv: ['python'], cwd: '/project' }, 1);

  child.emit('exit', 0, null);
  await vi.advanceTimersByTimeAsync(500);

  expect(supervisor.status.stage).toBe('ready');
  expect(supervisor.status.managed).toBe(false);
  expect(supervisor.status.exitCode).toBeUndefined();
  expect(supervisor.status.logTail).toContain('Attached to the replacement VoiceStudio backend.');
  await supervisor.shutdown();
  vi.useRealTimers();
});
it.each([
  {
    label: 'managed',
    backendCmd: '',
    advice: 'repair the local runtime',
    forbidden: 'can be launched',
  },
  {
    label: 'custom command',
    backendCmd: '["custom-python"]',
    advice: 'can be launched',
    forbidden: 'local runtime',
  },
])('scopes spawn-failure advice to the $label launch', ({ backendCmd, advice, forbidden }) => {
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', backendCmd);
  const child = Object.assign(new EventEmitter(), {
    stdin: null,
    stdout: null,
    stderr: null,
    stdio: [],
    pid: 4242,
  });
  mocks.spawn.mockReturnValueOnce(child);
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    spawnChild: (plan: { argv: string[]; cwd: string }, generation: number) => void;
  };
  internal.generation = 1;
  internal.spawnChild({ argv: ['missing-backend'], cwd: '/project' }, 1);

  child.emit('error', Object.assign(new Error('spawn ENOENT'), { code: 'ENOENT' }));

  expect(supervisor.status.stage).toBe('failed');
  expect(supervisor.status.message).toContain('missing-backend');
  expect(supervisor.status.message).toContain('spawn ENOENT');
  expect(supervisor.status.message).toContain(advice);
  expect(supervisor.status.message).not.toContain(forbidden);
});
it('startup and retry await explicit setup without staging, spawning or installing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  expect(supervisor.status.stage).toBe('setup_required');
  await supervisor.restart();
  expect(supervisor.status.stage).toBe('setup_required');
  expect(mocks.spawn).not.toHaveBeenCalled();
  expect(mocks.stage).not.toHaveBeenCalled();
  expect(mocks.install).not.toHaveBeenCalled();
  await supervisor.shutdown();
});
// BROKEN_VENV telemetry: Cancel on the automatic repair's progress screen
// restarted that install, and a second Cancel reported "automatic repair did
// not finish" as a broken environment. A cancel is the user's choice.
it('leaves a cancelled automatic repair to Resume without reinstalling or reporting it', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.previouslyInstalled.mockResolvedValue(true);
  mocks.install.mockImplementation(
    (_bundle: string, _project: string, _uv: string | null, _run: unknown, signal: AbortSignal) =>
      new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
      ),
  );
  const setupLog = vi.spyOn(SetupLog.prototype, 'append');
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalledOnce());
    expect(supervisor.status.stage).toBe('installing');
    // The reason the repair runs survives the repair's log reset and reaches
    // the exported setup log, which pushLog only feeds while installing.
    const note = 'is not usable: its Python interpreter is missing.';
    expect(supervisor.status.logTail.some((line) => line.includes(note))).toBe(true);
    expect(setupLog).toHaveBeenCalledWith(expect.stringContaining(note));

    mocks.interrupted.mockResolvedValue(true);
    await supervisor.restart(); // Cancel
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.runtimeInterrupted).toBe(true);
    expect(supervisor.status.message).toBeUndefined();
    expect(supervisor.status.failure).toBeUndefined();
    expect(supervisor.status.runtimeRepairFailed).toBeUndefined();

    await supervisor.restart(); // a later Retry still leaves the choice to the user
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.failure).toBeUndefined();
    expect(mocks.install).toHaveBeenCalledOnce();

    // Resume is the user's explicit choice and runs the same repair again.
    mocks.install.mockResolvedValue(undefined);
    await supervisor.setupRuntime();
    expect(mocks.install).toHaveBeenCalledTimes(2);
  } finally {
    await supervisor.shutdown();
  }
});

it('drops the unusable-runtime reason when setup runs for another location', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.previouslyInstalled.mockResolvedValue(true);
  mocks.install.mockImplementation(
    (_bundle: string, _project: string, _uv: string | null, _run: unknown, signal: AbortSignal) =>
      new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
      ),
  );
  const supervisor = new BackendSupervisor();
  const note = 'is not usable: its Python interpreter is missing.';
  try {
    await supervisor.start();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalledOnce());
    expect(supervisor.status.logTail.some((line) => line.includes(note))).toBe(true);
    mocks.interrupted.mockResolvedValue(true);
    await supervisor.restart(); // Cancel
    expect(supervisor.status.stage).toBe('setup_required');

    // The user moves the runtime elsewhere: the old diagnosis does not describe it.
    (supervisor as unknown as { runtimeProject: string }).runtimeProject = join(
      tmpdir(),
      'voicestudio-other-runtime',
      'project',
    );
    void supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalledTimes(2));
    expect(supervisor.status.logTail.some((line) => line.includes(note))).toBe(false);
  } finally {
    await supervisor.shutdown();
  }
});

it('a start that a shutdown overtook while it read the runtime state writes nothing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  let settleInstalled!: (value: boolean) => void;
  mocks.previouslyInstalled.mockImplementationOnce(
    () => new Promise<boolean>((resolve) => (settleInstalled = resolve)),
  );
  mocks.install.mockResolvedValue(undefined);
  const supervisor = new BackendSupervisor();
  const starting = supervisor.start();
  await vi.waitFor(() => expect(settleInstalled).toBeTypeOf('function'));
  await supervisor.shutdown();
  const stopped = supervisor.status.stage;
  settleInstalled(true);
  await starting;
  await new Promise((resolve) => setTimeout(resolve, 0));
  // The older start would have shown setup and started a repair after shutdown.
  expect(supervisor.status.stage).toBe(stopped);
  expect(mocks.install).not.toHaveBeenCalled();
  expect(supervisor.status.logTail.some((line) => line.startsWith('Repairing'))).toBe(false);
});

it('lets a Cancel during the failure handler keep its Resume screen', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.previouslyInstalled.mockResolvedValue(true);
  let settleInterrupted!: (value: boolean) => void;
  mocks.install.mockImplementation(async () => {
    // The failure handler's own marker read stays pending until the Cancel ran.
    mocks.interrupted.mockImplementationOnce(
      () => new Promise<boolean>((resolve) => (settleInterrupted = resolve)),
    );
    throw new Error('Runtime setup exited with code 2');
  });
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    await vi.waitFor(() => expect(settleInterrupted).toBeTypeOf('function'));
    mocks.interrupted.mockResolvedValue(true);
    await supervisor.restart(); // Cancel
    settleInterrupted(true);
    await vi.waitFor(() => expect(mocks.interrupted).toHaveBeenCalledTimes(3));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.message).toBeUndefined();
    expect(supervisor.status.failure).toBeUndefined();
    expect(supervisor.status.runtimeRepairFailed).toBeUndefined();
    expect(mocks.install).toHaveBeenCalledOnce();
  } finally {
    await supervisor.shutdown();
  }
});

it('logs why an installed runtime is unusable and keeps BROKEN_VENV for a repair that did not help', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.previouslyInstalled.mockResolvedValue(true);
  mocks.ready.mockResolvedValue(true);
  mocks.dependencies.mockImplementation(
    async (_project?: string, onFailure?: (detail: string) => void) => {
      onFailure?.("ModuleNotFoundError: No module named 'sentencepiece'");
      return false;
    },
  );
  mocks.install.mockResolvedValue(undefined);
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    // The automatic repair ran, yet the runtime still fails its import check.
    await vi.waitFor(() => expect(supervisor.status.runtimeRepairFailed).toBe(true));
    expect(mocks.install).toHaveBeenCalledOnce();
    expect(supervisor.status.failure?.code).toBe('BROKEN_VENV');
    expect(
      supervisor.status.logTail.some((line) =>
        line.includes(
          "is not usable: its packages do not import: ModuleNotFoundError: No module named 'sentencepiece'",
        ),
      ),
    ).toBe(true);
  } finally {
    await supervisor.shutdown();
  }
});

// #3411: uv prints nothing while a big wheel downloads. Bytes landing in its
// cache keep the install live; when they stop, the screen names the stalled host.
it('shows a stalled download with its source host once in-flight bytes stop growing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.hosts.mockResolvedValue(new Map([['torch', 'download-r2.pytorch.org']]));
  let received = 0;
  mocks.inFlight.mockImplementation(async () => received);
  mocks.install.mockImplementation(
    (
      _bundle: string,
      _project: string,
      _uv: string | null,
      _run: unknown,
      signal: AbortSignal,
      phase: (value: string) => void,
    ) => {
      phase('installing_deps');
      return new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
      );
    },
  );
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  vi.useFakeTimers();
  onTestFinished(() => {
    vi.useRealTimers();
  });
  const install = supervisor.setupRuntime();
  await vi.advanceTimersByTimeAsync(0);
  const internal = supervisor as unknown as {
    pushLog(stream: 'out' | 'err', line: string, fromChild?: boolean): void;
  };
  internal.pushLog('err', 'Downloading torch (2.0GiB)', true);

  // Bytes keep arriving for a minute: slow is not stalled.
  for (let second = 0; second < 60; second += 3) {
    received += 1024 ** 2;
    await vi.advanceTimersByTimeAsync(3_000);
  }
  expect(supervisor.status.setupProgress).toMatchObject({
    downloadHost: 'download-r2.pytorch.org',
    totalBytes: 2 * 1024 ** 3,
  });
  // The card and the setup log read this snapshot. Cache growth has to move
  // the byte count; a piped uv wheel never prints a received/total line (#4836).
  expect(supervisor.status.setupProgress?.downloadedBytes).toBeGreaterThan(0);
  expect(supervisor.status.logTail.some((line) => line.startsWith('Download progress: 0 KB'))).toBe(
    false,
  );
  expect(supervisor.status.setupProgress?.stalled).toBeUndefined();

  await vi.advanceTimersByTimeAsync(48_000);
  expect(supervisor.status.setupProgress).toMatchObject({
    stalled: true,
    downloadHost: 'download-r2.pytorch.org',
  });
  expect(supervisor.status.logTail).toContain('Download source: download-r2.pytorch.org');
  expect(
    supervisor.status.logTail.some((line) =>
      line.startsWith('Download stalled: no data from download-r2.pytorch.org'),
    ),
  ).toBe(true);

  received += 1024 ** 2;
  await vi.advanceTimersByTimeAsync(3_000);
  expect(supervisor.status.setupProgress?.stalled).toBeUndefined();

  await supervisor.shutdown();
  await install;
});
it('a failed explicit installation returns to setup and allows another attempt', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.install.mockRejectedValue(new Error('offline'));
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(supervisor.status.stage).toBe('setup_required');
  await supervisor.setupRuntime();
  expect(mocks.install).toHaveBeenCalledTimes(2);
  await supervisor.shutdown();
});

it('clean retry removes only the owned default project before reinstalling', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.install.mockRejectedValue(new Error('offline'));
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.setupRuntime();
  await supervisor.cleanSetupRuntime();
  expect(mocks.rm).toHaveBeenCalledOnce();
  expect(mocks.rm.mock.calls[0]?.[0]).toMatch(/[\\/]runtime[\\/]project$/);
  expect(mocks.rm.mock.calls[0]?.[1]).toEqual({ recursive: true, force: true });
  expect(mocks.promoteCaches).toHaveBeenCalledWith(expect.stringMatching(/[\\/]project$/));
  expect(mocks.install).toHaveBeenCalledTimes(2);
  await supervisor.shutdown();
});

it('clean retry refuses an environment the Electron app does not own', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  (supervisor as unknown as { runtimeProject: string }).runtimeProject = '/shared/tauri/project';
  await expect(supervisor.cleanSetupRuntime()).rejects.toMatchObject({
    message: 'Runtime cleanup refused for an unowned environment',
  });
  expect(mocks.rm).not.toHaveBeenCalled();
  await supervisor.shutdown();
});

it('exposes actionable storage failures without requiring log parsing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.install.mockRejectedValue(
    Object.assign(new Error('full'), { code: 'ENOSPC', requiredGib: 5 }),
  );
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe('space');
  expect(supervisor.status.setupRequiredGib).toBe(5);
  mocks.install.mockRejectedValue(Object.assign(new Error('denied'), { code: 'EACCES' }));
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe('access');
  // A lock held by another program and an outdated system runtime each name
  // their own fix instead of a misleading "allow write access" (#3409, #3293).
  mocks.install.mockRejectedValue(
    Object.assign(new Error('locked'), { code: 'RUNTIME_FILES_LOCKED' }),
  );
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe('files_locked');
  mocks.install.mockRejectedValue(
    Object.assign(new Error('outdated'), { code: 'OUTDATED_SYSTEM_LIBRARY' }),
  );
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe('outdated_system_library');
  mocks.install.mockRejectedValue(
    Object.assign(new Error('unknown cause'), { code: 'TORCH_DLL_INIT_FAILED' }),
  );
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe('torch_dll_init_failed');
  await supervisor.shutdown();
});

// A failed uv command rejects with only its exit code; the reason is in stderr.
it.each([
  ['certificate', '  Caused by: invalid peer certificate: UnknownIssuer'],
  ['space', '  Caused by: No space left on device (os error 28)'],
  ['access', '  Caused by: Permission denied (os error 13)'],
  [undefined, '  Caused by: something new'],
])('names what uv reported when setup fails (%s)', async (issue, cause) => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.install.mockRejectedValue(
    Object.assign(new Error('Runtime setup exited with code 2'), {
      code: 2,
      stderr: `Resolved 200 packages\nerror: Failed to install: torch\n${cause}\n`,
    }),
  );
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(supervisor.status.setupIssue).toBe(issue);
  expect(supervisor.status.message).toBe(
    `Runtime setup exited with code 2\nerror: Failed to install: torch\n${cause}`,
  );
  await supervisor.shutdown();
});

it('serializes cleanup and does not reinstall after shutdown during cleanup', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  let finish!: () => void;
  mocks.rm.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  const cleaning = supervisor.cleanSetupRuntime();
  await supervisor.cleanSetupRuntime();
  await supervisor.setupRuntime();
  expect(mocks.rm).toHaveBeenCalledOnce();
  expect(mocks.install).not.toHaveBeenCalled();
  expect(() => supervisor.setRuntimeLocation(null)).toThrow('runtime_location_unavailable');
  await supervisor.shutdown();
  finish();
  await cleaning;
  expect(mocks.install).not.toHaveBeenCalled();
  expect(supervisor.status.stage).toBe('idle');
});

it('publishes cleanup permission failures and allows retry', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.rm.mockRejectedValueOnce(Object.assign(new Error('runtime is locked'), { code: 'EPERM' }));
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.cleanSetupRuntime();
  expect(supervisor.status.setupIssue).toBe('access');
  expect(supervisor.status.message).toBe('runtime is locked');
  expect(supervisor.status.logTail).toContain('runtime is locked');
  expect(mocks.install).not.toHaveBeenCalled();
  mocks.install.mockRejectedValueOnce(new Error('offline'));
  await supervisor.setupRuntime();
  expect(mocks.install).toHaveBeenCalledOnce();
  await supervisor.shutdown();
});

it('reserves setup before asynchronous checks and cancels stale preflight', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  let finish!: (ready: boolean) => void;
  mocks.ready.mockImplementationOnce(
    () =>
      new Promise<boolean>((resolve) => {
        finish = resolve;
      }),
  );
  const first = supervisor.setupRuntime();
  await supervisor.setupRuntime();
  expect(supervisor.status.stage).toBe('installing');
  expect(() => supervisor.setRuntimeLocation(null)).toThrow('runtime_location_unavailable');
  await supervisor.shutdown();
  finish(false);
  await first;
  expect(mocks.install).not.toHaveBeenCalled();
  expect(supervisor.status.stage).toBe('idle');
});

it.each(['ready', 'compatible'] as const)(
  'offers setup instead of spawning a %s runtime with missing dependencies',
  async (kind) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    mocks[kind].mockResolvedValue(true);
    mocks.dependencies.mockResolvedValue(false);
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(mocks.spawn).not.toHaveBeenCalled();
    expect(mocks.install).not.toHaveBeenCalled();
    expect(mocks.stage).not.toHaveBeenCalled();
    await supervisor.shutdown();
  },
);

it.each([true, false])(
  'preserves a selected unowned runtime (project exists: %s)',
  async (projectExists) => {
    const { resolve, join } = await import('node:path');
    const selected = resolve('/selected/VoiceStudio');
    mocks.runtimeConfig = { root: selected, owned: false };
    mocks.existingProject = projectExists;
    mocks.existingRoot = true;
    mocks.ready.mockResolvedValue(true);
    mocks.dependencies.mockResolvedValue(false);
    mocks.install.mockRejectedValue(new Error('offline'));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(
      mocks.dependencies.mock.calls.every(([project]) => String(project).includes('selected')),
    ).toBe(true);
    expect(mocks.install).not.toHaveBeenCalled();
    await supervisor.setupRuntime();
    expect(mocks.install.mock.calls[0][1]).toBe(join('/private/voicestudio', 'runtime', 'project'));
    expect(mocks.runtimeConfig?.root).not.toBe(selected);
    expect(mocks.rm).not.toHaveBeenCalled();
    expect(mocks.stage).not.toHaveBeenCalled();
    await supervisor.shutdown();
  },
);

it.each(['.DS_Store', 'desktop.ini'])(
  'preserves a selected runtime containing a metadata-named directory (%s)',
  async (name) => {
    const { resolve, join } = await import('node:path');
    const selected = resolve('/selected/VoiceStudio');
    mocks.runtimeConfig = { root: selected, owned: false };
    mocks.existingProject = false;
    mocks.rootEntries = [name];
    mocks.rootEntryIsFile = false;
    mocks.existingRoot = true;
    mocks.ready.mockResolvedValue(true);
    mocks.dependencies.mockResolvedValue(false);
    mocks.install.mockRejectedValue(new Error('offline'));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(
      mocks.dependencies.mock.calls.every(([project]) => String(project).includes('selected')),
    ).toBe(true);
    expect(mocks.install).not.toHaveBeenCalled();
    await supervisor.setupRuntime();
    expect(mocks.install.mock.calls[0][1]).toBe(join('/private/voicestudio', 'runtime', 'project'));
    expect(mocks.runtimeConfig?.root).not.toBe(selected);
    expect(mocks.rm).not.toHaveBeenCalled();
    expect(mocks.stage).not.toHaveBeenCalled();
    await supervisor.shutdown();
  },
);

async function pickLocationAndSetUp(entries: string[]) {
  const { resolve } = await import('node:path');
  const selected = resolve('/selected/VoiceStudio');
  mocks.existingRoot = true;
  mocks.rootEntries = entries;
  mocks.rootEntryIsFile = false;
  mocks.install.mockRejectedValue(new Error('offline'));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  supervisor.setRuntimeLocation(selected);
  await supervisor.setupRuntime();
  return { supervisor, selected };
}

it.each([
  ['a moved runtime', ['project', '.uv-cache', '.python']],
  ['unrelated files', ['Music']],
])('keeps a location chosen in setup when it already holds %s', async (_label, entries) => {
  // The user picked this drive because the system drive is full: sending setup
  // back to the default folder fills the drive they were trying to avoid.
  const { join } = await import('node:path');
  const { supervisor, selected } = await pickLocationAndSetUp(entries);
  expect(mocks.install.mock.calls[0][1]).toBe(join(selected, 'project'));
  expect(mocks.runtimeConfig).toMatchObject({ root: selected, owned: true, scoped: true });
  expect(mocks.rm).not.toHaveBeenCalled();
  await supervisor.shutdown();
});

it('never removes folders a chosen location already held', async () => {
  const { join } = await import('node:path');
  const { supervisor, selected } = await pickLocationAndSetUp(['project', 'tmp', '.python']);
  expect(supervisor.ownedRuntimeEntries).toEqual(
    ['.uv-cache', '.tmp', '.wheel-prefetch'].map((name) => join(selected, name)),
  );
  mocks.install.mockClear();
  await supervisor.cleanSetupRuntime();
  expect(mocks.rm).not.toHaveBeenCalled();
  expect(mocks.install).toHaveBeenCalledOnce();
  expect(mocks.install.mock.calls[0][7]).toMatchObject({ keepExistingFiles: true });
  await supervisor.shutdown();
});

it('still cleans up the folders setup created in a chosen location', async () => {
  const { join } = await import('node:path');
  const { supervisor, selected } = await pickLocationAndSetUp(['Music']);
  expect(supervisor.ownedRuntimeEntries).toContain(join(selected, 'project'));
  expect(mocks.install.mock.calls[0][7]).toMatchObject({ keepExistingFiles: false });
  // Picking the same folder after a failed attempt must not disown setup's own files.
  mocks.rootEntries = ['Music', 'project'];
  supervisor.setRuntimeLocation(selected);
  await supervisor.setupRuntime();
  await supervisor.cleanSetupRuntime();
  expect(mocks.rm).toHaveBeenCalledWith(
    join(selected, 'project'),
    expect.objectContaining({ recursive: true }),
  );
  await supervisor.shutdown();
});

it('installs into a newly selected custom destination that does not yet exist', async () => {
  const { resolve, join } = await import('node:path');
  const selected = resolve('/selected/VoiceStudio');
  mocks.runtimeConfig = { root: selected, owned: false };
  mocks.install.mockRejectedValue(new Error('offline'));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(mocks.install.mock.calls[0][1]).toBe(join(selected, 'project'));
  expect(mocks.runtimeConfig).toEqual({ root: selected, owned: true, scoped: false });
  await supervisor.shutdown();
});

it.each([[[] as string[]], [['.DS_Store', 'desktop.ini']]])(
  'installs into a selected destination that exists but holds no files (%j)',
  async (entries) => {
    // The folder picker lets users create the destination ("New Folder"), so an
    // empty selected root is new, not another installation to preserve.
    const { resolve, join } = await import('node:path');
    const selected = resolve('/selected/VoiceStudio');
    mocks.runtimeConfig = { root: selected, owned: false };
    mocks.existingRoot = true;
    mocks.rootEntries = entries;
    mocks.install.mockRejectedValue(new Error('offline'));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    await supervisor.setupRuntime();
    expect(mocks.install.mock.calls[0][1]).toBe(join(selected, 'project'));
    expect(mocks.runtimeConfig).toEqual({ root: selected, owned: true, scoped: false });
    await supervisor.shutdown();
  },
);

it('reuses a healthy default runtime after explicit setup leaves an unowned environment', async () => {
  const { resolve, join } = await import('node:path');
  mocks.runtimeConfig = { root: resolve('/selected/VoiceStudio'), owned: false };
  mocks.existingRoot = true;
  mocks.ready.mockResolvedValue(true);
  mocks.dependencies.mockImplementation(async (project?: string) => !project?.includes('selected'));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  expect(supervisor.status.stage).toBe('setup_required');
  const restart = vi.spyOn(supervisor, 'start').mockResolvedValue();
  await supervisor.setupRuntime();
  expect(mocks.install).not.toHaveBeenCalled();
  expect(mocks.dependencies).toHaveBeenCalledWith(
    join('/private/voicestudio', 'runtime', 'project'),
  );
  expect(restart).toHaveBeenCalledOnce();
  restart.mockRestore();
  await supervisor.shutdown();
});

// ── #2215: the packaged uv has to reach the backend ────────────────────────
//
// The backend resolves uv as OMNIVOICE_BUNDLED_UV first and `shutil.which`
// second. The packaged uv lives in resources/tools — on nobody's PATH — and a
// GUI launch inherits no shell PATH additions either, so `which` found nothing
// and every one-click sidecar installer (sidecar_install plus the IndexTTS,
// Confucius4, dots.tts and MOSS-TTS bootstraps, all five reading the same
// variable) died at preflight with "uv was not found" while the binary sat in
// the app bundle.

function stubUvOnPath(): string {
  const dir = mkdtempSync(join(tmpdir(), 'vs-uv-'));
  const uv = join(dir, process.platform === 'win32' ? 'uv.exe' : 'uv');
  writeFileSync(uv, '#!/bin/sh\n');
  chmodSync(uv, 0o700);
  vi.stubEnv('PATH', dir);
  return uv;
}

it('hands the located uv to the backend so sidecar preflight can find it', () => {
  vi.stubEnv('OMNIVOICE_BUNDLED_UV', '');
  const uv = stubUvOnPath();

  const { env } = managedBackendSpawnOptions(3900);

  expect(env.OMNIVOICE_BUNDLED_UV).toBe(uv);
});

it.runIf(process.platform !== 'win32')(
  'does not hand a non-executable uv candidate to the backend',
  () => {
    vi.stubEnv('OMNIVOICE_BUNDLED_UV', '');
    const uv = stubUvOnPath();
    chmodSync(uv, 0o600);

    const { env } = managedBackendSpawnOptions(3900);

    expect(env.OMNIVOICE_BUNDLED_UV).not.toBe(uv);
  },
);

it('never overrides a uv the user pinned themselves', () => {
  vi.stubEnv('OMNIVOICE_BUNDLED_UV', '/pinned/uv');
  stubUvOnPath();

  const { env } = managedBackendSpawnOptions(3900);

  expect(env.OMNIVOICE_BUNDLED_UV).toBe('/pinned/uv');
});

it('drops a blank uv pin when this host has no uv to offer', () => {
  // Failed on CI runners without uv: the blank pin went to the backend as-is.
  expect(bundledUvEnv('', () => null)).toBeUndefined();
  expect(bundledUvEnv('  ', () => '/found/uv')).toBe('/found/uv');
  expect(bundledUvEnv('/pinned/uv', () => '/found/uv')).toBe('/pinned/uv');
  expect(bundledUvEnv(undefined, () => null)).toBeUndefined();
});

it('only ever names a uv that is really there', () => {
  // The backend gates on `if bundled and Path(bundled).is_file()`, so a blank
  // or stale value reads as "the shell tried and failed" rather than "the
  // shell had nothing to say". Whether this host has a uv at all is not the
  // point — that it never names one it cannot stand behind, is.
  vi.stubEnv('OMNIVOICE_BUNDLED_UV', '');

  const { env } = managedBackendSpawnOptions(3900);

  if (env.OMNIVOICE_BUNDLED_UV !== undefined) {
    expect(env.OMNIVOICE_BUNDLED_UV).not.toBe('');
    expect(existsSync(env.OMNIVOICE_BUNDLED_UV)).toBe(true);
  }
});

// ── #2599: LAN devices need the web UI this app version ships ──────────────
//
// The runtime project holds only the Python sources, so a backend left to
// find the web build beside itself had none and redirected LAN devices to
// their own localhost. The managed launch must point it at the packaged build.

function stubResourcesPath(path: string): void {
  const previous = Object.getOwnPropertyDescriptor(process, 'resourcesPath');
  Object.defineProperty(process, 'resourcesPath', { value: path, configurable: true });
  onTestFinished(() => {
    if (previous) Object.defineProperty(process, 'resourcesPath', previous);
    else delete (process as { resourcesPath?: string }).resourcesPath;
  });
}

it('serves LAN devices the web UI packaged with this app version', () => {
  vi.stubEnv('OMNIVOICE_FRONTEND_DIST', '');
  stubResourcesPath(join('/opt', 'VoiceStudio', 'resources'));

  const { env } = managedBackendSpawnOptions(3900);

  expect(env.OMNIVOICE_FRONTEND_DIST).toBe(
    join('/opt', 'VoiceStudio', 'resources', 'frontend', 'dist'),
  );
  expect(bundledWebUiPath()).toBe(env.OMNIVOICE_FRONTEND_DIST);
});

it('keeps a web UI directory the user pinned themselves', () => {
  vi.stubEnv('OMNIVOICE_FRONTEND_DIST', '/custom/web');
  stubResourcesPath(join('/opt', 'VoiceStudio', 'resources'));

  expect(managedBackendSpawnOptions(3900).env.OMNIVOICE_FRONTEND_DIST).toBe('/custom/web');
});

it('points the GGUF engine at the runtime packaged with this app version', () => {
  // #4051: the backend runs from a staged copy of backend/ that has no bin/.
  vi.stubEnv('OMNIVOICE_GGUF_BIN_DIR', '');
  stubResourcesPath(join('/opt', 'VoiceStudio', 'resources'));

  const { env } = managedBackendSpawnOptions(3900);

  expect(env.OMNIVOICE_ASR_BIN_DIR).toBe(join('/opt', 'VoiceStudio', 'resources', 'tools', 'asr'));
  expect(env.OMNIVOICE_GGUF_BIN_DIR).toBe(join('/opt', 'VoiceStudio', 'resources', 'bin'));
  expect(bundledGgufBinPath()).toBe(env.OMNIVOICE_GGUF_BIN_DIR);
});

it('keeps a GGUF runtime directory the user pinned themselves', () => {
  vi.stubEnv('OMNIVOICE_GGUF_BIN_DIR', '/custom/bin');
  stubResourcesPath(join('/opt', 'VoiceStudio', 'resources'));

  expect(managedBackendSpawnOptions(3900).env.OMNIVOICE_GGUF_BIN_DIR).toBe('/custom/bin');
});

it('exposes the current process signal separately from the durable crash journal', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  internal.generation = 1;
  const recovery = internal.recoverAfterChildExit(1, null, 'SIGSEGV');
  await vi.advanceTimersByTimeAsync(10500);
  await recovery;
  expect(supervisor.status.exitSignal).toBe('SIGSEGV');
  await supervisor.shutdown();
  expect(supervisor.status.exitSignal).toBeUndefined();
  vi.useRealTimers();
});

it('restarts an engine that crashed after it was serving, then stops at the crash-loop limit', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    readyGeneration: number;
    restart: () => Promise<void>;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  const restart = vi.fn(async () => {
    internal.generation++;
  });
  internal.restart = restart;
  const crashAfterServing = async () => {
    const gen = internal.generation;
    internal.readyGeneration = gen;
    const recovery = internal.recoverAfterChildExit(gen, null, 'SIGKILL');
    await vi.advanceTimersByTimeAsync(10_500);
    expect(supervisor.status.stage).toBe('crashed');
    expect(supervisor.status.autoRestartAt).toBeTypeOf('number');
    await vi.advanceTimersByTimeAsync(31_000);
    await recovery;
  };
  internal.generation = 1;
  for (let attempt = 1; attempt <= 5; attempt++) {
    await crashAfterServing();
    expect(restart).toHaveBeenCalledTimes(attempt);
  }
  // A sixth crash inside the window is a crash loop: the failure screen stays.
  const gen = internal.generation;
  internal.readyGeneration = gen;
  const recovery = internal.recoverAfterChildExit(gen, null, 'SIGKILL');
  await vi.advanceTimersByTimeAsync(60_000);
  await recovery;
  expect(restart).toHaveBeenCalledTimes(5);
  expect(supervisor.status.stage).toBe('crashed');
  expect(supervisor.status.autoRestartAt).toBeUndefined();
  vi.useRealTimers();
});

it('leaves an engine that crashed before it ever served on the failure screen', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    restart: () => Promise<void>;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  const restart = vi.fn(async () => {});
  internal.restart = restart;
  internal.generation = 1;
  const recovery = internal.recoverAfterChildExit(1, 1, null);
  await vi.advanceTimersByTimeAsync(60_000);
  await recovery;
  expect(restart).not.toHaveBeenCalled();
  expect(supervisor.status.autoRestartAt).toBeUndefined();
  vi.useRealTimers();
});

it('tries again while the engine before it still holds the data folder (#5087)', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    childErrorLog: string[];
    restart: () => Promise<void>;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  const restart = vi.fn(async () => {
    internal.generation++;
  });
  internal.restart = restart;
  internal.generation = 1;
  const crash = internal.recoverAfterChildExit(1, 134, null);
  await vi.advanceTimersByTimeAsync(10_500);
  await crash;
  expect(supervisor.status.lastCrash?.exitCode).toBe(134);
  // It never served, so nothing but the held folder allows a restart.
  internal.childErrorLog.push(
    'core.runtime_owner.DataDirectoryBusy: Another VoiceStudio backend is already using C:\\data. ' +
      'Quit VoiceStudio (or run "voicestudio stop"), or set OMNIVOICE_DATA_DIR to a different ' +
      'folder, then start this backend again.',
    'ERROR:    Application startup failed. Exiting.',
    'frames = "".join(traceback.format_stack(limit=6)).strip()',
  );
  for (let attempt = 1; attempt <= 6; attempt++) {
    const recovery = internal.recoverAfterChildExit(internal.generation, 3, null);
    await vi.advanceTimersByTimeAsync(10_500);
    expect(supervisor.status.message).toBe(
      'An earlier VoiceStudio engine is still running and is using C:\\data.',
    );
    expect(supervisor.status.failure?.code).toBe('RUNTIME_FILES_LOCKED');
    // A report still names the crash that came first, not the tries after it.
    expect(supervisor.status.lastCrash?.exitCode).toBe(134);
    await vi.advanceTimersByTimeAsync(31_000);
    await recovery;
    // Five tries, then the failure screen stays.
    expect(restart).toHaveBeenCalledTimes(Math.min(attempt, 5));
  }
  expect(supervisor.status.autoRestartAt).toBeUndefined();
  vi.useRealTimers();
});

it('lets Retry during the wait replace the automatic restart', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    readyGeneration: number;
    restart: () => Promise<void>;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  const restart = vi.fn(async () => {});
  internal.restart = restart;
  internal.generation = 1;
  internal.readyGeneration = 1;
  const recovery = internal.recoverAfterChildExit(1, null, 'SIGKILL');
  await vi.advanceTimersByTimeAsync(10_500);
  internal.generation++; // the user pressed Retry
  await vi.advanceTimersByTimeAsync(5_000);
  await recovery;
  expect(restart).not.toHaveBeenCalled();
  vi.useRealTimers();
});

it('lets Restart on CPU replace the automatic restart while it saves the choice', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  const supervisor = new BackendSupervisor();
  const internal = supervisor as unknown as {
    generation: number;
    readyGeneration: number;
    restart: () => Promise<void>;
    recoverAfterChildExit: (
      gen: number,
      code: number | null,
      signal: NodeJS.Signals | null,
    ) => Promise<void>;
  };
  const restart = vi.fn(async () => {});
  internal.restart = restart;
  internal.generation = 1;
  internal.readyGeneration = 1;
  const recovery = internal.recoverAfterChildExit(1, null, 'SIGKILL');
  await vi.advanceTimersByTimeAsync(10_500);
  expect(supervisor.status.autoRestartAt).toBeTypeOf('number');
  // Restart on CPU begins while its preference write is still pending; the
  // automatic restart must not start the engine on the old device meanwhile.
  (internal as unknown as { launchLog: unknown }).launchLog = { env: {}, cwd: '/tmp' };
  let saved!: () => void;
  mocks.pinCpu.mockImplementationOnce(() => new Promise<void>((resolve) => (saved = resolve)));
  const cpu = supervisor.restartOnCpu();
  expect(supervisor.status.autoRestartAt).toBeUndefined();
  await vi.advanceTimersByTimeAsync(5_000);
  await recovery;
  expect(restart).not.toHaveBeenCalled();
  saved();
  await cpu;
  expect(restart).toHaveBeenCalledTimes(1);
  vi.useRealTimers();
});

function impersonateHost(identity: { platform: NodeJS.Platform; arch: string }): void {
  const originals = new Map(
    ['platform', 'arch'].map((property) => [
      property,
      Object.getOwnPropertyDescriptor(process, property),
    ]),
  );
  for (const [property, value] of Object.entries(identity)) {
    Object.defineProperty(process, property, { configurable: true, value });
  }
  onTestFinished(() => {
    for (const [property, descriptor] of originals) {
      if (descriptor) Object.defineProperty(process, property, descriptor);
    }
  });
}

it('leaves an Intel Mac parked without invoking the runtime installer', async () => {
  impersonateHost({ platform: 'darwin', arch: 'x64' });
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('fixture has no backend')));
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const subject = new BackendSupervisor();

  await subject.start();
  await subject.setupRuntime();

  expect(mocks.install).not.toHaveBeenCalled();
  expect(subject.status).toMatchObject({
    stage: 'setup_required',
    setupIssue: 'unsupported_platform',
  });
  expect(isUnsupportedPlatform()).toBe(true);
  await subject.shutdown();
});

it.each([
  ['darwin', 'arm64'],
  ['win32', 'x64'],
  ['linux', 'x64'],
] as const)('does not reject supported host %s/%s', (platform, arch) => {
  expect(isUnsupportedPlatform(platform, arch)).toBe(false);
});

it.each([
  ['darwin', 'x64', false, 'unsupported_platform'],
  ['darwin', 'x64', true, 'wrong_architecture'],
  ['darwin', 'arm64', false, undefined],
  ['win32', 'x64', true, undefined],
] as const)('maps setup issue for %s/%s translated=%s', (platform, arch, translated, expected) => {
  expect(platformSetupIssue(platform, arch, translated)).toBe(expected);
});

it('labels Rosetta separately while keeping installation unavailable', async () => {
  impersonateHost({ platform: 'darwin', arch: 'x64' });
  Object.assign(app, { runningUnderARM64Translation: true });
  onTestFinished(() => {
    Object.assign(app, { runningUnderARM64Translation: false });
  });
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('fixture has no backend')));
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const subject = new BackendSupervisor();
  await subject.start();
  await subject.setupRuntime();

  expect(mocks.install).not.toHaveBeenCalled();
  expect(subject.status.setupIssue).toBe('wrong_architecture');
  await subject.shutdown();
});

it('lets a failed start move the runtime to another folder', async () => {
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  await supervisor.start();
  for (const stage of ['failed', 'crashed', 'port_in_use'] as const) {
    (supervisor as unknown as { stage: string }).stage = stage;
    expect(() => supervisor.setRuntimeLocation(null)).not.toThrow();
  }
  (supervisor as unknown as { stage: string }).stage = 'ready';
  expect(() => supervisor.setRuntimeLocation(null)).toThrow('runtime_location_unavailable');
  await supervisor.shutdown();
});

describe('falling back to the CPU build', () => {
  const clearVariant = () => {
    delete process.env.OMNIVOICE_TORCH_VARIANT;
    mocks.saveTorchVariant.mockClear();
  };

  it('offers it after a dropped download, then installs the CPU build', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    const variants: (string | undefined)[] = [];
    mocks.install.mockImplementation(async () => {
      variants.push(process.env.OMNIVOICE_TORCH_VARIANT);
      throw new Error('peer closed connection without sending TLS close_notify');
    });
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    expect(supervisor.status.cpuSetupAvailable).toBeUndefined();
    await supervisor.setupRuntime();
    expect(supervisor.status.failure?.code).toBe('RUNTIME_DOWNLOAD_INTERRUPTED');
    expect(supervisor.status.cpuSetupAvailable).toBe(true);

    await supervisor.setupRuntimeOnCpu();

    expect(variants.at(-1)).toBe('cpu');
    expect(mocks.saveTorchVariant).toHaveBeenCalledWith('cpu');
    // The CPU attempt failed too; the next retry installs CPU, so say so, even
    // when the probe started for the CUDA attempt finishes after the switch.
    void supervisor.status;
    settleHardwareProbes();
    await vi.waitFor(() => expect(supervisor.status.setupHardware?.build).toBe('cpu'));
  });

  it('stops a stuck download first, so the CPU install can start', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    let started = 0;
    let killedUv = () => {};
    mocks.install.mockImplementation(async () => {
      started++;
      if (started > 1) throw new Error('second attempt ran');
      // Like a running uv: only killing the process ends it, an abort signal does not.
      await new Promise<void>((resolve) => {
        killedUv = resolve;
      });
    });
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    const stuck = supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
    const internals = supervisor as unknown as { killChild(): Promise<void> };
    const killChild = internals.killChild.bind(supervisor);
    vi.spyOn(internals, 'killChild').mockImplementation(async () => {
      await killChild();
      killedUv();
    });
    const progress = (
      supervisor as unknown as { setupProgress: { snapshot(): Record<string, unknown> } }
    ).setupProgress;
    const snapshot = vi.spyOn(progress, 'snapshot').mockReturnValue({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });
    expect(supervisor.status.cpuSetupAvailable).toBe(true);
    snapshot.mockRestore();
    vi.spyOn(progress, 'snapshot').mockReturnValueOnce({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });

    await supervisor.setupRuntimeOnCpu();
    await stuck;

    expect(started).toBe(2);
  });

  it('does not start a second install when the first will not stop', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    mocks.install.mockImplementation(() => new Promise<void>(() => {}));
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    void supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
    mocks.install.mockClear();
    const internals = supervisor as unknown as {
      installStopTimeoutMs: number;
      setupProgress: { snapshot(): Record<string, unknown> };
    };
    internals.installStopTimeoutMs = 10;
    vi.spyOn(internals.setupProgress, 'snapshot').mockReturnValue({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });

    await supervisor.setupRuntimeOnCpu();

    expect(mocks.install).not.toHaveBeenCalled();
    expect(process.env.OMNIVOICE_TORCH_VARIANT).toBeUndefined();
    expect(mocks.saveTorchVariant).not.toHaveBeenCalled();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.message).toContain('Could not stop');
    expect(supervisor.status.setupIssue).toBe('install_stuck');
  });

  it('allows setup again once a stuck install finally stops', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    let finish = () => {};
    mocks.install.mockImplementation(() => new Promise<void>((resolve) => (finish = resolve)));
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    void supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
    const internals = supervisor as unknown as {
      installStopTimeoutMs: number;
      setupProgress: { snapshot(): Record<string, unknown> };
    };
    internals.installStopTimeoutMs = 10;
    vi.spyOn(internals.setupProgress, 'snapshot').mockReturnValue({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });
    await supervisor.setupRuntimeOnCpu();
    expect(supervisor.status.setupIssue).toBe('install_stuck');

    finish();

    await vi.waitFor(() => expect(supervisor.status.setupIssue).toBeUndefined());
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.message).toBeUndefined();
  });

  it('leaves a backend that started meanwhile alone when a stuck install stops', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    let finish = () => {};
    mocks.install.mockImplementation(() => new Promise<void>((resolve) => (finish = resolve)));
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    void supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
    const internals = supervisor as unknown as {
      installStopTimeoutMs: number;
      setupProgress: { snapshot(): Record<string, unknown> };
    };
    internals.installStopTimeoutMs = 10;
    vi.spyOn(internals.setupProgress, 'snapshot').mockReturnValue({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });
    await supervisor.setupRuntimeOnCpu();
    await supervisor.shutdown();
    expect(supervisor.status.stage).toBe('idle');

    finish();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(supervisor.status.stage).toBe('idle');
  });

  it.each(['shutdown', 'restart'] as const)(
    'gives up the switch when %s arrives while the old install stops',
    async (action) => {
      clearVariant();
      onTestFinished(clearVariant);
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => {
          throw new Error('down');
        }),
      );
      let finish = () => {};
      mocks.install.mockImplementation(() => new Promise<void>((resolve) => (finish = resolve)));
      const supervisor = new BackendSupervisor();
      onTestFinished(() => supervisor.shutdown());
      await supervisor.start();
      void supervisor.setupRuntime();
      await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
      mocks.install.mockClear();
      const internals = supervisor as unknown as {
        generation: number;
        setupProgress: { snapshot(): Record<string, unknown> };
      };
      vi.spyOn(internals.setupProgress, 'snapshot').mockReturnValue({
        completedDownloads: 0,
        downloadsComplete: false,
        stalled: true,
        stalledSeconds: 300,
      });
      const before = internals.generation;

      const switching = supervisor.setupRuntimeOnCpu();
      await vi.waitFor(() => expect(internals.generation).toBeGreaterThan(before));
      await new Promise((resolve) => setTimeout(resolve, 5));
      const other = supervisor[action]();
      finish();
      await Promise.all([switching, other]);

      expect(process.env.OMNIVOICE_TORCH_VARIANT).toBeUndefined();
      expect(mocks.saveTorchVariant).not.toHaveBeenCalled();
    },
  );

  it('does not report a stuck install when shutdown came first', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('down');
      }),
    );
    mocks.install.mockImplementation(() => new Promise<void>(() => {}));
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    void supervisor.setupRuntime();
    await vi.waitFor(() => expect(mocks.install).toHaveBeenCalled());
    const internals = supervisor as unknown as {
      generation: number;
      installStopTimeoutMs: number;
      setupProgress: { snapshot(): Record<string, unknown> };
    };
    internals.installStopTimeoutMs = 30;
    vi.spyOn(internals.setupProgress, 'snapshot').mockReturnValue({
      completedDownloads: 0,
      downloadsComplete: false,
      stalled: true,
      stalledSeconds: 300,
    });
    const before = internals.generation;

    const switching = supervisor.setupRuntimeOnCpu();
    await vi.waitFor(() => expect(internals.generation).toBeGreaterThan(before));
    await new Promise((resolve) => setTimeout(resolve, 5));
    void supervisor.shutdown();
    await switching;

    expect(supervisor.status.stage).toBe('idle');
    expect(supervisor.status.setupIssue).toBeUndefined();
  });

  it('does nothing when it is not on offer', async () => {
    clearVariant();
    onTestFinished(clearVariant);
    const supervisor = new BackendSupervisor();
    onTestFinished(() => supervisor.shutdown());
    await supervisor.start();
    await supervisor.setupRuntimeOnCpu();
    expect(process.env.OMNIVOICE_TORCH_VARIANT).toBeUndefined();
    expect(mocks.saveTorchVariant).not.toHaveBeenCalled();
  });
});

it('reports the failed dependency host instead of the earlier large Torch download', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('no backend')));
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.hosts.mockResolvedValue(new Map([['torch', 'download-r2.pytorch.org']]));
  let supervisor: BackendSupervisor;
  mocks.install.mockImplementation(async () => {
    const internal = supervisor as unknown as {
      pushLog(stream: 'out' | 'err', line: string, fromChild?: boolean): void;
    };
    internal.pushLog('err', 'Downloading torch (3.2 GiB)', true);
    internal.pushLog('err', 'torch 3.0 GiB/3.2 GiB', true);
    internal.pushLog('err', 'Failed to fetch:', true);
    internal.pushLog(
      'err',
      '  `https://files.pythonhosted.org/packages/hash/antlr4-python3-runtime-4.9.3.tar.gz`',
      true,
    );
    internal.pushLog(
      'err',
      'error sending request for url (https://files.pythonhosted.org/packages/hash/antlr4-python3-runtime-4.9.3.tar.gz)',
      true,
    );
    internal.pushLog('err', 'dns error: No such host is known. (os error 11001)', true);
    throw new Error(
      'A download server returned a temporary error (Runtime setup exited with code 1).',
      {
        cause: Object.assign(new Error('Runtime setup exited with code 1'), {
          stderr:
            'error sending request for url (https://files.pythonhosted.org/packages/hash/antlr4-python3-runtime-4.9.3.tar.gz)\ndns error',
        }),
      },
    );
  });
  supervisor = new BackendSupervisor();
  onTestFinished(() => supervisor.shutdown());
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(supervisor.status.failure?.downloadHost).toBe('files.pythonhosted.org');
  expect(supervisor.status.failure?.downloadedBytes).toBeUndefined();
});

it('reports a later mirror stall using its current host rather than an earlier failure', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('no backend')));
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  mocks.hosts.mockResolvedValue(new Map([['scipy', 'mirrors.aliyun.com']]));
  let supervisor: BackendSupervisor;
  mocks.install.mockImplementation(async () => {
    const internal = supervisor as unknown as {
      pushLog(stream: 'out' | 'err', line: string, fromChild?: boolean): void;
    };
    internal.pushLog(
      'err',
      'error sending request for url (https://files.pythonhosted.org/packages/first.whl)',
      true,
    );
    internal.pushLog('err', 'Downloading scipy (10 MiB)', true);
    internal.pushLog('err', 'scipy 5 MiB/10 MiB', true);
    throw Object.assign(
      new Error('Download timed out: no data for 120 s from mirrors.aliyun.com'),
      { code: 'DOWNLOAD_STALLED' },
    );
  });
  supervisor = new BackendSupervisor();
  onTestFinished(() => supervisor.shutdown());
  await supervisor.start();
  await supervisor.setupRuntime();
  expect(supervisor.status.failure?.downloadHost).toBe('mirrors.aliyun.com');
  expect(supervisor.status.failure?.downloadedBytes).toBe(5 * 1024 ** 2);
});

it('does not take crash context from a backend process that was replaced', async () => {
  const { PassThrough } = await import('node:stream');
  const supervisor = new BackendSupervisor();
  onTestFinished(() => supervisor.shutdown());
  const internals = supervisor as unknown as {
    generation: number;
    crashes: { captureLine(line: string): void };
    attachLineReader(readable: NodeJS.ReadableStream, stream: 'err', gen: number): void;
  };
  const capture = vi.spyOn(internals.crashes, 'captureLine');
  const stderr = new PassThrough();
  internals.attachLineReader(stderr, 'err', internals.generation);
  stderr.write('from the current process\n');
  await vi.waitFor(() => expect(capture).toHaveBeenCalledOnce());

  internals.generation++;
  stderr.write('VOICESTUDIO_CRASH_CONTEXT={"kind":"late"}\n');
  await new Promise((resolve) => setTimeout(resolve, 20));

  expect(capture).toHaveBeenCalledOnce();
});

// The requirement must be available before any install attempt, not just ENOSPC.
it.each(['darwin', 'win32', 'linux'] as const)(
  'publishes the CPU runtime disk requirement on %s before installation',
  async (platform) => {
    vi.spyOn(process, 'platform', 'get').mockReturnValue(platform);
    vi.spyOn(process, 'arch', 'get').mockReturnValue(platform === 'darwin' ? 'arm64' : 'x64');
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    expect(supervisor.status.stage).toBe('setup_required');
    expect(supervisor.status.setupRequiredGib).toBe(5);
    expect(mocks.install).not.toHaveBeenCalled();
    await supervisor.shutdown();
  },
);

it('keeps the active download region when its settings cannot be saved', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('no backend')));
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    const dir = mkdtempSync(join(tmpdir(), 'vs-region-'));
    onTestFinished(() => rmSync(dir, { recursive: true, force: true }));
    const getPath = vi.spyOn(app, 'getPath').mockReturnValue(dir);
    const file = join(dir, 'runtime-preferences.json');
    expect(supervisor.setRuntimeRegion('global')).toBe('global');
    // A file cannot be used as the preferences directory on any desktop OS.
    getPath.mockReturnValue(file);
    expect(() => supervisor.setRuntimeRegion('china')).toThrow();
    expect(supervisor.status.runtimeRegion).toBe('global');
    expect(JSON.parse(readFileSync(file, 'utf8')).region).toBe('global');
    getPath.mockReturnValue(dir);
    expect(supervisor.setRuntimeRegion('china')).toBe('china');
    expect(JSON.parse(readFileSync(file, 'utf8')).region).toBe('china');
  } finally {
    await supervisor.shutdown();
  }
});

it('never puts the environment in the folder an update replaces (#4962)', async () => {
  const { app } = await import('electron');
  const { basename, join, resolve } = await import('node:path');
  const drive = resolve('/external');
  const getPath = vi
    .spyOn(app, 'getPath')
    .mockImplementation((name) =>
      name === 'exe' ? join(drive, 'VoiceStudio', 'VoiceStudio.exe') : '/private/voicestudio',
    );
  try {
    vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
    vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('no backend');
      }),
    );
    const supervisor = new BackendSupervisor();
    await supervisor.start();
    for (const inside of ['VoiceStudio', join('VoiceStudio', 'Environment')])
      expect(() => supervisor.setRuntimeLocation(join(drive, inside))).toThrow('inside_app_folder');
    // The guide says to pick the drive the app is on.
    const chosen = join(drive, 'VoiceStudio Data', 'VoiceStudio');
    expect(supervisor.setRuntimeLocation(drive).path).toBe(chosen);
    // Uninstall and reset recognise the app's folder by this name.
    expect(basename(chosen)).toBe('VoiceStudio');
  } finally {
    getPath.mockRestore();
  }
});

it('looks up the system proxy before the first setup download', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error('no backend');
    }),
  );
  vi.stubEnv('OMNIVOICE_BACKEND_CMD', '');
  vi.stubEnv('VOICESTUDIO_SKIP_BACKEND', '');
  for (const name of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY']) {
    vi.stubEnv(name, undefined);
    vi.stubEnv(name.toLowerCase(), undefined);
  }
  const listener = createServer((socket) => socket.end()).listen(0, '127.0.0.1');
  await vi.waitFor(() => expect(listener.listening).toBe(true));
  const address = `127.0.0.1:${(listener.address() as AddressInfo).port}`;
  setProxyResolver(async () => `PROXY ${address}`);
  let proxy: string | undefined;
  mocks.install.mockImplementation(async () => {
    proxy = downloadProxyEnv({}, 'linux').HTTPS_PROXY;
    throw new Error('offline');
  });
  const supervisor = new BackendSupervisor();
  try {
    await supervisor.start();
    await supervisor.setupRuntime();
    expect(proxy).toBe(`http://${address}`);
  } finally {
    setProxyResolver(undefined);
    useResolvedProxy(undefined);
    listener.close();
    await supervisor.shutdown();
  }
});
