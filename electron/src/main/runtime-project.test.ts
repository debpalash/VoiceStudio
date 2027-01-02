// @vitest-environment node
import { DOWNLOAD_ABORT_MS } from './setup-progress';
import { RuntimeLaunchRefusedError } from './runtime-launch-refusal';
import { runtimeProjectReady } from './runtime-readiness';
import { existsSync } from 'node:fs';
import {
  chmod,
  cp,
  mkdtemp,
  mkdir,
  readFile,
  readdir,
  realpath,
  rm,
  symlink,
  writeFile,
  statfs,
  utimes,
  stat,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { downloadRuntimeInstaller } from './runtime-download';
import { createHash } from 'node:crypto';
import {
  httpsRangeTransport,
  PREFETCH_MIN_BYTES,
  RangeUnsupportedError,
  type RangeTransport,
  HttpStatusError,
} from './wheel-prefetch';
import { CUDNN8_WHEELS } from './cudnn8-wheel';
import * as pthAscii from './pth-ascii';
import { PYPI_SPEED_SAMPLE_BYTES } from './pypi-mirror';
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import {
  installManagedPython,
  recoverMinorVersionLink,
  discardHalfMadeVenv,
  installRuntime,
  runtimeDownloadEnv,
  runtimeRequiredGib,
  promoteLegacyRuntimeCaches,
  CUDNN8_COMPAT_PIN,
  MISSING_SYSTEM_LIBRARY_CODE,
  OUTDATED_SYSTEM_LIBRARY_CODE,
  RUNTIME_FILES_LOCKED_CODE,
  msvcp140Outdated,
  supplyBundledLibraries,
  parseNativeDiagnosis,
  NATIVE_DIAGNOSTIC_PREFIX,
  ROCM_TORCH_INDEX,
  ROCM_TORCH_PINS,
  ROCM_TORCH_PROBE,
  ROCM_TORCH_PROBE_FAILURE,
  rocmTorchInstallArgs,
  rocmTorchOptIn,
  RUNTIME_IMPORT_PROBE,
  RUNTIME_NATIVE_DIAGNOSTIC_PROBE,
  lastImportAttempted,
  RUNTIME_NATIVE_IMPORT_PROBE,
  RUNTIME_REPAIR_PACKAGES,
  clearCtranslate2ExecutableStack,
  runtimePython,
  runtimeReady,
  runtimeCompatible,
  runtimeInstallInterrupted,
  stageRuntimeSources,
  makeOwnerWritable,
  LEGACY_CUDA_FALLBACK_MARKER,
  LIBCUDA_NOT_FOUND,
  UV_VERSION,
} from './runtime-project';

// The real one downloads from PyPI.
vi.mock('./build-tools', () => ({ pinnedBuildToolArgs: async () => ['--no-index'] }));

vi.mock('./runtime-download', () => ({ downloadRuntimeInstaller: vi.fn() }));

it.each([
  ['darwin', 'default', 5],
  ['darwin', 'cpu', 5],
  ['linux', 'cpu', 5],
  ['win32', 'cpu', 5],
  ['linux', 'default', 9],
  ['win32', 'default', 9],
  ['linux', 'rocm', 9],
  ['win32', 'rocm', 9],
] as const)(
  'publishes the %s/%s runtime preflight minimum as %s GiB',
  (platform, variant, expected) => {
    expect(runtimeRequiredGib(platform, variant)).toBe(expected);
  },
);
vi.mock('./wheel-prefetch', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./wheel-prefetch')>();
  return { ...actual, httpsRangeTransport: vi.fn(actual.httpsRangeTransport) };
});

vi.mock('node:fs/promises', async (importOriginal) => ({
  ...(await importOriginal<typeof import('node:fs/promises')>()),
  statfs: vi.fn(async () => ({ bavail: 100 * 1024 ** 3, bsize: 1 })),
  realpath: vi.fn((await importOriginal<typeof import('node:fs/promises')>()).realpath),
  writeFile: vi.fn((await importOriginal<typeof import('node:fs/promises')>()).writeFile),
}));
const roots: string[] = [];
async function fixture() {
  const root = await mkdtemp(join(tmpdir(), 'vs-runtime-test-'));
  roots.push(root);
  const bundle = join(root, 'bundle');
  const project = join(root, 'runtime');
  await mkdir(join(bundle, 'backend'), { recursive: true });
  await mkdir(join(bundle, 'config'), { recursive: true });
  await mkdir(join(bundle, 'frontend', 'dist'), { recursive: true });
  await mkdir(join(bundle, 'omnivoice'));
  await mkdir(join(bundle, 'scripts'));
  await mkdir(join(bundle, 'vendor', 'wheels'), { recursive: true });
  for (const file of [
    'pyproject.toml',
    'uv.lock',
    'README.md',
    'LICENSE',
    'backend/main.py',
    'config/app.json',
    'frontend/dist/index.html',
    'omnivoice/__init__.py',
    'scripts/windows-rocm-recipe.json',
    'scripts/smoke_windows_rocm.py',
    'vendor/wheels/docopt-0.6.2-py2.py3-none-any.whl',
  ]) {
    await writeFile(join(bundle, file), file);
  }
  return { bundle, project };
}
async function interpreter(project: string) {
  await mkdir(dirname(runtimePython(project)), { recursive: true });
  await writeFile(runtimePython(project), 'interpreter');
  await writeFile(join(project, '.venv', 'pyvenv.cfg'), 'home = managed');
}
/** A small stand-in for the pinned cuDNN wheel, served by a fake transport (no network). */
function fakeCudnnWheel(serve: (start: number, end: number) => Promise<AsyncIterable<Buffer>>) {
  const payload = Buffer.from('cudnn wheel');
  for (const key of ['linux-x64', 'win32-x64'])
    CUDNN8_WHEELS[key] = {
      filename: 'nvidia_cudnn_cu12-test.whl',
      url: `https://files.pythonhosted.org/packages/test/nvidia_cudnn_cu12-test.whl`,
      sha256: createHash('sha256').update(payload).digest('hex'),
      size: payload.length,
    };
  vi.mocked(httpsRangeTransport).mockImplementation(() => ({
    transport: async (_url, start, end) => serve(start, end),
    probeSize: async () => payload.length,
    close: () => {},
  }));
  return payload;
}
const servePayload = async (start: number, end: number) =>
  (async function* () {
    yield Buffer.from('cudnn wheel').subarray(start, end + 1);
  })();
const pinnedCudnnWheels = { ...CUDNN8_WHEELS };
function forcePlatform(platform: NodeJS.Platform) {
  vi.spyOn(process, 'platform', 'get').mockReturnValue(platform);
}
beforeEach(() => {
  // Runtime fixtures must not depend on live region-probe latency.
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true })),
  );
  // Installation fixtures exercise a supported host; the Intel case overrides it.
  if (process.platform === 'darwin') vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
  // The baseline fixtures model an NVIDIA host (the lock's default wheels) whatever
  // the machine running the tests has; CPU/ARM hosts are pinned explicitly below.
  vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cuda');
});
afterEach(async () => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.mocked(statfs).mockClear();
  vi.mocked(httpsRangeTransport).mockReset();
  Object.assign(CUDNN8_WHEELS, pinnedCudnnWheels);
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })));
});

describe('Linux ROCm install dependency selection', () => {
  const torchStack = ['torch', 'torchaudio', 'torchvision'];
  const cudaRuntime = ['nvidia-cublas-cu12', 'nvidia-cudnn-cu12'];
  const sharedDependencies = ['numpy', 'sympy', 'networkx', 'fsspec', 'nvidia-ml-py'];
  const locked = [...torchStack, ...cudaRuntime, ...sharedDependencies];

  async function setup(previous: 'fresh' | 'rocm' | 'cuda', broken = false) {
    forcePlatform('linux');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    const { bundle, project } = await fixture();
    const lock = locked
      .map((name) => `[[package]]\nname = "${name}"\nversion = "1.0.0"\n`)
      .join('\n');
    await writeFile(join(bundle, 'uv.lock'), lock);
    const installed = new Map<string, string>();
    if (previous !== 'fresh') {
      await interpreter(project);
      for (const name of locked)
        if (previous === 'cuda' || !cudaRuntime.includes(name))
          installed.set(name, torchStack.includes(name) ? previous : 'locked');
      await writeFile(join(project, '.runtime-torch'), previous === 'rocm' ? 'rocm' : 'default');
    }
    const planned: string[] = [];
    const downloaded: string[] = [];
    let synced = false;
    let syncRuns = 0;
    let interruptVerificationAt = -1;
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args.includes('sync')) {
        const omitted = new Set(
          args.flatMap((arg, index) => (arg === '--no-install-package' ? [args[index + 1]!] : [])),
        );
        const desired = locked.filter((name) => !omitted.has(name));
        // Model uv's exact/inexact package-set semantics at the actual runner:
        // omitted wheel payloads are not downloaded, but transitive deps remain.
        const changes = desired.filter(
          (name) =>
            !installed.has(name) || (torchStack.includes(name) && installed.get(name) !== 'cuda'),
        );
        if (args.includes('--dry-run')) {
          planned.push(...changes);
          return undefined;
        }
        if (!args.includes('--inexact'))
          for (const name of installed.keys()) if (!desired.includes(name)) installed.delete(name);
        for (const name of changes) {
          downloaded.push(name);
          installed.set(name, torchStack.includes(name) ? 'cuda' : 'locked');
        }
        synced = true;
        syncRuns++;
        await interpreter(project);
      } else if (args[0] === 'pip' && args[1] === 'install') {
        if (args.some((arg) => arg.includes('+rocm')))
          for (const name of torchStack) installed.set(name, 'rocm');
        if (args.some((arg) => arg.includes('+cpu')))
          for (const name of torchStack) installed.set(name, 'cpu');
      } else if (args[0] === 'pip' && args[1] === 'uninstall') {
        for (const name of cudaRuntime) if (args.includes(name)) installed.delete(name);
      } else if (args[0] === '-c') {
        if (args[1] === RUNTIME_IMPORT_PROBE && syncRuns === interruptVerificationAt) {
          interruptVerificationAt = -1;
          throw new Error('controlled interrupted post-sync verification');
        }
        if (
          broken &&
          !synced &&
          (args[1] === RUNTIME_IMPORT_PROBE || args[1] === RUNTIME_NATIVE_IMPORT_PROBE)
        )
          throw new Error('controlled broken native torch');
        if (args[1] === ROCM_TORCH_PROBE && installed.get('torch') !== 'rocm')
          throw new Error('expected installed HIP torch');
      }
      return undefined;
    });
    return {
      bundle,
      project,
      lock,
      installed,
      planned,
      downloaded,
      run,
      interruptNextVerification: () => {
        interruptVerificationAt = syncRuns + 1;
      },
    };
  }

  it.each(['fresh', 'rocm', 'cuda'] as const)(
    'never downloads a throwaway CUDA stack during a %s ROCm installation',
    async (previous) => {
      const f = await setup(previous);
      await installRuntime(
        f.bundle,
        f.project,
        'uv',
        f.run,
        new AbortController().signal,
        undefined,
        'global',
      );
      expect(
        f.planned.filter((name) => torchStack.includes(name) || cudaRuntime.includes(name)),
      ).toEqual([]);
      expect(
        f.downloaded.filter((name) => torchStack.includes(name) || cudaRuntime.includes(name)),
      ).toEqual([]);
      for (const name of torchStack) expect(f.installed.get(name)).toBe('rocm');
      for (const name of cudaRuntime) expect(f.installed.has(name)).toBe(false);
      for (const name of sharedDependencies) expect(f.installed.get(name)).toBe('locked');
      const sync = f.run.mock.calls.find(([, args]) => args[0] === 'sync')![1];
      expect(sync).toContain('--frozen');
      expect(sync.includes('--inexact')).toBe(previous === 'rocm');
      expect(await readFile(join(f.project, 'uv.lock'), 'utf8')).toBe(f.lock);
      expect(await runtimeReady(f.bundle, f.project)).toBe(true);
    },
  );

  it.each([false, true])(
    'repairs native ROCm wheels through the overlay (interrupted=%s)',
    async (interrupted) => {
      const f = await setup('rocm', true);
      if (interrupted)
        await writeFile(join(f.project, '.runtime-installing'), new Date().toISOString());
      await installRuntime(
        f.bundle,
        f.project,
        'uv',
        f.run,
        new AbortController().signal,
        undefined,
        'global',
      );
      expect(
        f.downloaded.filter((name) => torchStack.includes(name) || cudaRuntime.includes(name)),
      ).toEqual([]);
      const sync = f.run.mock.calls.find(([, args]) => args[0] === 'sync')![1];
      expect(sync).not.toContain('--reinstall-package');
      expect(f.run.mock.calls.some(([, args]) => args[0] === 'cache')).toBe(!interrupted);
      const overlay = f.run.mock.calls.find(
        ([, args]) => args[0] === 'pip' && args[1] === 'install',
      )![1];
      expect(overlay).toEqual(expect.arrayContaining(rocmTorchInstallArgs(ROCM_TORCH_INDEX)));
      expect(await runtimeInstallInterrupted(f.project)).toBe(false);
      expect(await runtimeReady(f.bundle, f.project)).toBe(true);
    },
  );

  it.each([
    ['linux', 'rocm'],
    ['linux', 'cpu'],
    ['win32', 'cpu'],
  ] as const)(
    'cleans CUDA packages after an interrupted switch away from %s/%s',
    async (platform, variant) => {
      const f = await setup('fresh');
      forcePlatform(platform);
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', variant);
      const install = () =>
        installRuntime(
          f.bundle,
          f.project,
          'uv',
          f.run,
          new AbortController().signal,
          undefined,
          'global',
        );
      await install();
      for (const name of torchStack) expect(f.installed.get(name)).toBe(variant);
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cuda');
      f.interruptNextVerification();
      await expect(install()).rejects.toThrow('controlled interrupted post-sync verification');
      // The last successful marker is stale, while the actual sync completed.
      expect(await readFile(join(f.project, '.runtime-torch'), 'utf8')).toBe(variant);
      for (const name of cudaRuntime) expect(f.installed.has(name)).toBe(true);
      for (const name of torchStack) expect(f.installed.get(name)).toBe('cuda');
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', variant);
      f.downloaded.length = 0;
      f.planned.length = 0;
      await install();
      for (const name of cudaRuntime) expect(f.installed.has(name)).toBe(false);
      for (const name of torchStack) expect(f.installed.get(name)).toBe(variant);
      for (const name of sharedDependencies) expect(f.installed.get(name)).toBe('locked');
      expect(
        f.planned.filter((name) => torchStack.includes(name) || cudaRuntime.includes(name)),
      ).toEqual([]);
      expect(
        f.downloaded.filter((name) => torchStack.includes(name) || cudaRuntime.includes(name)),
      ).toEqual([]);
      expect(await runtimeReady(f.bundle, f.project)).toBe(true);
    },
  );
});

it('estimates disk space without accepting unsupported Windows ARM64 ROCm installs', async () => {
  forcePlatform('win32');
  vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
  vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
  expect(runtimeRequiredGib()).toBe(9);
  const { bundle, project } = await fixture();
  const run = vi.fn();
  await expect(
    installRuntime(bundle, project, null, run, new AbortController().signal),
  ).rejects.toThrow('Windows ROCm requires Windows x64 Python 3.12 (cp312).');
  expect(run).not.toHaveBeenCalled();
  expect(downloadRuntimeInstaller).not.toHaveBeenCalled();
});

describe('packaged runtime setup', () => {
  it('lets uv retry a dead connection before the stall guard, and keeps explicit timeouts', () => {
    vi.stubEnv('UV_HTTP_TIMEOUT', '');
    vi.stubEnv('UV_HTTP_CONNECT_TIMEOUT', '');
    vi.stubEnv('UV_HTTP_RETRIES', '');
    for (const region of ['auto', 'global', 'china', 'russia', 'restricted'] as const) {
      expect(runtimeDownloadEnv(region)).toMatchObject({
        UV_HTTP_TIMEOUT: '60',
        UV_HTTP_CONNECT_TIMEOUT: '30',
        UV_HTTP_RETRIES: '5',
      });
      const timeoutMs = Number(runtimeDownloadEnv(region).UV_HTTP_TIMEOUT) * 1000;
      expect(timeoutMs).toBeLessThan(DOWNLOAD_ABORT_MS);
    }
    vi.stubEnv('UV_HTTP_TIMEOUT', '1800');
    expect(runtimeDownloadEnv('global').UV_HTTP_TIMEOUT).toBe('1800');
  });
  it('passes the timeout to both the mirrored sync and its origin fallback', async () => {
    vi.stubEnv('UV_HTTP_TIMEOUT', '');
    const { bundle, project } = await fixture();
    await writeFile(
      join(bundle, 'uv.lock'),
      'url = "https://files.pythonhosted.org/packages/test.whl"',
    );
    const environments: NodeJS.ProcessEnv[] = [];
    const run = vi.fn(
      async (_command: string, args: string[], _cwd: string, env?: NodeJS.ProcessEnv) => {
        if (args[0] !== 'sync' || args.includes('--dry-run')) return undefined;
        environments.push(env ?? {});
        if (environments.length === 1) throw new Error('mirror connection reset');
        await interpreter(project);
        return undefined;
      },
    );
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'china',
    );
    expect(environments).toHaveLength(2);
    for (const env of environments) expect(env.UV_HTTP_TIMEOUT).toBe('60');
  });
  it.each(['win32', 'linux'] as const)(
    'does not import torch for the CUDA compatibility probe on a %s CPU runtime',
    async (platform) => {
      forcePlatform(platform);
      vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
      const { bundle, project } = await fixture();
      const sitePackages = join(project, '.venv', 'Lib', 'site-packages');
      const run = vi.fn(async (_command: string, args: string[]) => {
        if (args[0] === 'sync') await interpreter(project);
        if (args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
          if (args[1].includes('import torch')) {
            throw new Error('Runtime setup exited with code 3221225477');
          }
          return `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'none', sitePackages })}\n`;
        }
        return undefined;
      });
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        'global',
      );
      expect(run.mock.calls.some(([, args]) => args.includes(CUDNN8_COMPAT_PIN))).toBe(false);
      expect(run.mock.calls.some(([, args]) => args[1] === RUNTIME_IMPORT_PROBE)).toBe(true);
      expect(await runtimeReady(bundle, project)).toBe(true);
    },
  );
  it('names the module whose native import crashed the final verification (#3293)', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
    const { bundle, project } = await fixture();
    const sitePackages = join(project, '.venv', 'Lib', 'site-packages');
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'sync') await interpreter(project);
      if (args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
        return `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'none', sitePackages })}\n`;
      }
      if (args[1] === RUNTIME_IMPORT_PROBE) {
        throw Object.assign(new Error('Runtime setup exited with code 3221225477'), {
          code: 3221225477,
          stdout: 'VOICESTUDIO_IMPORT=fastapi\nVOICESTUDIO_IMPORT=faster_whisper\n',
        });
      }
      return undefined;
    });
    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal, undefined, 'global'),
    ).rejects.toMatchObject({
      message: expect.stringContaining('while importing "faster_whisper"'),
      code: 3221225477,
    });
  });
  it.each([
    ['after printing its result', true],
    ['before printing anything', false],
  ])(
    'keeps setting up when the CUDA compatibility probe crashes natively %s',
    async (_name, printed) => {
      forcePlatform('win32');
      vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cuda');
      const { bundle, project } = await fixture();
      const sitePackages = join(project, '.venv', 'Lib', 'site-packages');
      const run = vi.fn(async (_command: string, args: string[]) => {
        if (args[0] === 'sync') await interpreter(project);
        if (args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
          throw Object.assign(new Error('Runtime setup exited with code 3221225477'), {
            stdout: printed
              ? `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'none', sitePackages })}\n`
              : '',
          });
        }
        return undefined;
      });
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        'global',
      );
      expect(run.mock.calls.some(([, args]) => args[1] === RUNTIME_IMPORT_PROBE)).toBe(true);
      expect(await runtimeReady(bundle, project)).toBe(true);
    },
  );
  it.each([0, 1])(
    'verifies the runtime when .pth repair attempt %i fails',
    async (failedAttempt) => {
      const { bundle, project } = await fixture();
      let attempt = 0;
      const heal = vi.spyOn(pthAscii, 'asciiSafePthFiles').mockImplementation(async () => {
        if (attempt++ === failedAttempt)
          throw Object.assign(new Error('file locked'), { code: 'EPERM' });
        return [];
      });
      const run = vi.fn(async () => {});

      await installRuntime(bundle, project, 'uv', run, new AbortController().signal);

      expect(heal).toHaveBeenCalledTimes(2);
      expect(run).toHaveBeenCalledWith(
        runtimePython(project),
        ['-c', RUNTIME_IMPORT_PROBE],
        project,
      );
      expect(await readFile(join(project, '.runtime-ready'), 'utf8')).not.toBe('');
    },
  );

  it('does not mark a runtime ready when verification fails after a .pth repair error', async () => {
    const { bundle, project } = await fixture();
    vi.spyOn(pthAscii, 'asciiSafePthFiles').mockRejectedValue(new Error('file locked'));
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args.includes(RUNTIME_IMPORT_PROBE)) throw new Error('Python import failed');
    });

    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal),
    ).rejects.toThrow('Python import failed');
    await expect(readFile(join(project, '.runtime-ready'))).rejects.toMatchObject({
      code: 'ENOENT',
    });
  });

  it("retries a refused certificate with the computer's own and keeps them", async () => {
    const { bundle, project } = await fixture();
    const trusted: (string | undefined)[] = [];
    const run = vi.fn(
      async (command: string, args: string[], _cwd: string, env?: NodeJS.ProcessEnv) => {
        if (command !== 'uv') return undefined;
        trusted.push(env?.UV_SYSTEM_CERTS);
        if (args[0] === 'sync' && !env?.UV_SYSTEM_CERTS)
          throw Object.assign(new Error('Runtime setup exited with code 2'), {
            stderr: 'error: invalid peer certificate: UnknownIssuer',
          });
        if (args[0] === 'sync') await interpreter(project);
        return undefined;
      },
    );

    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );

    const first = trusted.indexOf('1');
    expect(first).toBeGreaterThan(0);
    expect(trusted.slice(first).every((value) => value === '1')).toBe(true);
  });

  it('rejects Intel Macs before creating files or downloading dependencies', async () => {
    const { bundle, project } = await fixture();
    const platform = vi.spyOn(process, 'platform', 'get').mockReturnValue('darwin');
    const arch = vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    const run = vi.fn();
    try {
      await expect(
        installRuntime(bundle, project, null, run, new AbortController().signal),
      ).rejects.toMatchObject({ code: 'INTEL_MAC_UNSUPPORTED' });
      expect(run).not.toHaveBeenCalled();
      expect(statfs).not.toHaveBeenCalled();
    } finally {
      platform.mockRestore();
      arch.mockRestore();
    }
  });

  it('downloads the first-run installer with the same proxy environment as uv', async () => {
    const { bundle, project } = await fixture();
    vi.stubEnv('HTTPS_PROXY', 'socks5h://127.0.0.1:1080');
    vi.mocked(downloadRuntimeInstaller).mockResolvedValue('# installer');
    const run = vi.fn(async () => {});
    const signal = new AbortController().signal;
    await installRuntime(bundle, project, null, run, signal, undefined, 'global');
    expect(downloadRuntimeInstaller).toHaveBeenCalledWith(
      expect.stringContaining('https://astral.sh/uv/'),
      expect.objectContaining({ HTTPS_PROXY: 'socks5h://127.0.0.1:1080' }),
      signal,
    );
    const script = join(
      project,
      '.tools',
      process.platform === 'win32' ? 'install.ps1' : 'install.sh',
    );
    expect(await readFile(script, 'utf8')).toBe('# installer');
    expect(run.mock.calls[0]).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ HTTPS_PROXY: 'socks5h://127.0.0.1:1080' }),
      ]),
    );
  });
  it('never reuses an interrupted install as a compatible Tauri environment', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await interpreter(project);
    expect(await runtimeCompatible(bundle, project)).toBe(true);
    await expect(
      installRuntime(
        bundle,
        project,
        'uv',
        async () => {
          throw new Error('interrupted');
        },
        new AbortController().signal,
        undefined,
        'global',
      ),
    ).rejects.toThrow('interrupted');
    expect(await runtimeInstallInterrupted(project)).toBe(true);
    expect(await runtimeReady(bundle, project)).toBe(false);
    expect(await runtimeCompatible(bundle, project)).toBe(false);
    await installRuntime(
      bundle,
      project,
      'uv',
      async () => {},
      new AbortController().signal,
      undefined,
      'global',
    );
    expect(await runtimeReady(bundle, project)).toBe(true);
    expect(await runtimeCompatible(bundle, project)).toBe(true);
    expect(await runtimeInstallInterrupted(project)).toBe(false);
  });
  it('reinstalls after a libcuda fallback once the library is on LD_LIBRARY_PATH (#4765)', async () => {
    const { bundle, project } = await fixture();
    forcePlatform('linux');
    await interpreter(project);
    await installRuntime(
      bundle,
      project,
      'uv',
      async () => {},
      new AbortController().signal,
      undefined,
      'global',
    );
    expect(await runtimeReady(bundle, project)).toBe(true);
    // LD_LIBRARY_PATH splits on ':', so use a relative folder: no Windows drive letter.
    const driver = await mkdtemp('vs-driver-');
    roots.push(driver);
    await writeFile(join(driver, 'libcuda.so.1'), '');
    vi.stubEnv('LD_LIBRARY_PATH', driver);
    const marker = join(project, LEGACY_CUDA_FALLBACK_MARKER);
    // An unrelated fallback reason keeps reusing the CPU runtime.
    await writeFile(marker, 'no kernels for sm_61');
    expect(
      (await runtimeReady(bundle, project)) || (await runtimeCompatible(bundle, project)),
    ).toBe(true);
    // A libcuda fallback that is now resolved fails the shared decision.
    await writeFile(marker, LIBCUDA_NOT_FOUND);
    expect(await runtimeReady(bundle, project)).toBe(false);
    expect(await runtimeCompatible(bundle, project)).toBe(false);
    let why = '';
    expect(await runtimeProjectReady(bundle, project, (text) => (why = text))).toBe(false);
    expect(why).not.toBe('');
    // Still unresolved: keep the CPU runtime.
    vi.stubEnv('LD_LIBRARY_PATH', '');
    expect(
      (await runtimeReady(bundle, project)) || (await runtimeCompatible(bundle, project)),
    ).toBe(true);
  });
  it('requires successful installation, a complete venv and the current dependency graph', async () => {
    const { bundle, project } = await fixture();
    expect(await runtimeReady(bundle, project)).toBe(false);
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    const phase = vi.fn();
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal, phase);
    expect(phase.mock.calls.map(([value]) => value)).toEqual([
      'checking',
      'installing_deps',
      'verifying',
    ]);
    // Preparing and finding Python for the interpreter check, the dry run that
    // plans multi-connection downloads (#3411), the sync, the import check, and
    // off macOS the CUDA compatibility probe.
    expect(run.mock.calls).toHaveLength(process.platform === 'darwin' ? 5 : 6);
    expect(run.mock.calls[0]![1]).toEqual(expect.arrayContaining(['python', 'install']));
    expect(run.mock.calls[2]![1]).toEqual(expect.arrayContaining(['-v', 'sync', '--dry-run']));
    expect(await runtimeReady(bundle, project)).toBe(true);
    await writeFile(join(bundle, 'uv.lock'), 'updated dependencies');
    expect(await runtimeReady(bundle, project)).toBe(false);
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    await rm(join(project, '.venv', 'pyvenv.cfg'));
    expect(await runtimeReady(bundle, project)).toBe(false);
  });
  it('keeps reusable uv downloads outside the replaceable Python project', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );

    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );

    const syncEnv = run.mock.calls[0]?.[3];
    expect(syncEnv?.UV_CACHE_DIR).toBe(join(project, '..', '.uv-cache'));
    for (const key of ['TEMP', 'TMP', 'TMPDIR'])
      expect(syncEnv?.[key]).toBe(join(project, '..', '.tmp'));
    expect(syncEnv?.UV_PYTHON_INSTALL_DIR).toBe(join(project, '..', '.python'));
  });
  // #4835: a Store app's AppData writes land in its package folder, and uv's
  // junctions keep the unredirected path.
  it('gives uv the real folder when Windows redirects a Store app', async () => {
    forcePlatform('win32');
    const { bundle, project } = await fixture();
    const store = join(dirname(project), 'Packages', 'Yupcha_x', 'LocalCache', 'Roaming');
    const actual = await vi.importActual<typeof import('node:fs/promises')>('node:fs/promises');
    vi.mocked(realpath).mockImplementation((async (path: string) =>
      path.includes('.write-probe-')
        ? join(store, 'runtime', basename(path))
        : actual.realpath(path)) as typeof realpath);
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    try {
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        'global',
      );
    } finally {
      vi.mocked(realpath).mockImplementation(actual.realpath);
    }
    const env = run.mock.calls.find(([, args]) => args[0] === 'sync')?.[3];
    expect(env?.UV_PYTHON_INSTALL_DIR).toBe(join(store, '.python'));
    expect(env?.UV_CACHE_DIR).toBe(join(store, '.uv-cache'));
    expect(env?.UV_PROJECT_ENVIRONMENT).toBe(join(project, '.venv'));
  });
  // #3411: uv cannot resume, and a cancelled uv leaves its partial wheel in the
  // cache. Retry must drop those leftovers yet reuse every finished download.
  it('drops partial downloads from a cancelled attempt and keeps finished wheels', async () => {
    const { bundle, project } = await fixture();
    const cache = join(project, '..', '.uv-cache');
    await mkdir(join(cache, '.tmpHZ1msW', 'torch'), { recursive: true });
    await writeFile(join(cache, '.tmpHZ1msW', 'torch', 'partial.so'), 'partial');
    await mkdir(join(cache, 'archive-v0', 'finished'), { recursive: true });
    await writeFile(join(cache, 'archive-v0', 'finished', 'torch.so'), 'verified');
    let leftoverAtSync: boolean | undefined;
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'sync') leftoverAtSync = existsSync(join(cache, '.tmpHZ1msW'));
      await interpreter(project);
    });

    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );

    expect(leftoverAtSync).toBe(false);
    expect(await readFile(join(cache, 'archive-v0', 'finished', 'torch.so'), 'utf8')).toBe(
      'verified',
    );
  });
  it('uses managed Python for new runtime setup and verifies native tokenizer imports', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain('--managed-python');
    const verify = run.mock.calls.find(
      ([, args]) => args[0] === '-c' && args[1]?.includes('import fastapi'),
    );
    expect(verify?.[1][1]).toContain('sentencepiece');
  });
  it('syncs with the recovered interpreter path when the minor-version link stays broken (#4487)', async () => {
    const { bundle, project } = await fixture();
    const patch = join(project, '..', '.python', 'cpython-3.11.16-test-none');
    await mkdir(join(patch, 'bin'), { recursive: true });
    const python =
      process.platform === 'win32' ? join(patch, 'python.exe') : join(patch, 'bin', 'python3');
    await writeFile(python, '');
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'python' && args[1] === 'install') {
        throw new Error(
          `error: Missing expected target directory for Python minor version link at ${patch}\n`,
        );
      }
      await interpreter(project);
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).not.toContain('--managed-python');
    expect(sync?.[1]).toEqual(expect.arrayContaining(['--python', python]));
  });
  it('reinstalls the pinned ROCm stack only after an explicit opt-in', async () => {
    forcePlatform('linux');
    const { bundle, project } = await fixture();
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', ' ROCm ');
    vi.stubEnv('OMNIVOICE_TORCH_INDEX', 'https://mirror.invalid/rocm');
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    const reinstall = run.mock.calls.find(([, args]) => args[0] === 'pip');
    expect(reinstall?.[1]).toEqual([
      'pip',
      'install',
      '--python',
      runtimePython(project),
      ...rocmTorchInstallArgs('https://mirror.invalid/rocm'),
    ]);
    expect(ROCM_TORCH_INDEX).toContain('/rocm');
  });
  it.each([false, true])(
    'repairs executable-stack libraries after a ROCm swap (existing environment: %s)',
    async (existing) => {
      forcePlatform('linux');
      vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
      const { bundle, project } = await fixture();
      const sitePackages = join(project, '.venv', 'lib', 'python3.11', 'site-packages');
      const library = join(sitePackages, 'ctranslate2.libs', 'libctranslate2-d3638643.so.4.4.0');
      const installLibrary = async () => {
        await interpreter(project);
        await mkdir(dirname(library), { recursive: true });
        const elf = Buffer.alloc(120);
        elf.set([0x7f, 0x45, 0x4c, 0x46, 2, 1]);
        elf.writeBigUInt64LE(64n, 32);
        elf.writeUInt16LE(56, 54);
        elf.writeUInt16LE(1, 56);
        elf.writeUInt32LE(0x6474e551, 64);
        elf.writeUInt32LE(7, 68);
        await writeFile(library, elf);
      };
      if (existing) await installLibrary();
      let importFailures = 0;
      const run = vi.fn(async (_command: string, args: string[]) => {
        if (args[0] === 'sync' && !args.includes('--dry-run')) await installLibrary();
        if (args[0] === 'pip' && args[1] === 'install') {
          if (args.includes('--index-url') || args.includes('--reinstall')) {
            throw new Error('No solution found: only pillow<=12.3.0 is available');
          }
        }
        if (args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
          expect(args[1]).not.toContain('import torch');
          return `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'hip', sitePackages })}\n`;
        }
        // The torch-only native probe never imports faster_whisper/CTranslate2.
        if (args[1] === RUNTIME_IMPORT_PROBE) {
          if ((await readFile(library)).readUInt32LE(68) & 1) {
            importFailures += 1;
            throw new Error(
              'ImportError: libctranslate2-d3638643.so.4.4.0: cannot enable executable stack as shared object requires: Invalid argument',
            );
          }
        }
        return undefined;
      });
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        'global',
      );
      expect(importFailures).toBe(existing ? 1 : 0);
      for (const [, args] of run.mock.calls) {
        if (args[0] === 'sync') expect(args).not.toContain('--reinstall-package');
      }
      expect((await readFile(library)).readUInt32LE(68)).toBe(6);
      expect(await runtimeReady(bundle, project)).toBe(true);
    },
  );
  it('refuses to mark a non-ROCm torch ready after a ROCm install', async () => {
    forcePlatform('linux');
    const { bundle, project } = await fixture();
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    vi.stubEnv('OMNIVOICE_TORCH_INDEX', 'https://mirror.invalid/simple');
    const run = vi.fn(
      async (_command: string, args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
        if (args[0] === '-c' && args[1] === ROCM_TORCH_PROBE) throw new Error('exit 1');
      },
    );
    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal),
    ).rejects.toThrow(ROCM_TORCH_PROBE_FAILURE);
  });
  it('swaps only the torch stack and keeps the default index for its dependencies', () => {
    // #3158: `--index-url` + `--reinstall` forced Pillow onto PyTorch's index,
    // which has no Pillow 13, so the ROCm swap was unsatisfiable.
    const args = rocmTorchInstallArgs(ROCM_TORCH_INDEX);
    expect(args).not.toContain('--reinstall');
    expect(args).not.toContain('--index-url');
    expect(args).toEqual([
      '--reinstall-package',
      'torch',
      '--reinstall-package',
      'torchaudio',
      '--reinstall-package',
      'torchvision',
      'torch==2.10.0+rocm7.1',
      'torchaudio==2.10.0+rocm7.1',
      'torchvision==0.25.0+rocm7.1',
      '--extra-index-url',
      ROCM_TORCH_INDEX,
      '--index-strategy',
      'unsafe-best-match',
    ]);
    // A mirror without a rocm-style name keeps the bare pins.
    expect(rocmTorchInstallArgs('https://mirror.invalid/rocm/')).toContain('torch==2.10.0');
  });
  it('leaves macOS on its native stack when ROCm is requested', async () => {
    forcePlatform('darwin');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
    const { bundle, project } = await fixture();
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    expect(rocmTorchOptIn('win32')).toBe(true);
    expect(rocmTorchOptIn('darwin')).toBe(false);
    expect(rocmTorchOptIn('linux')).toBe(true);
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    // No Linux-only index lookup that would fail the whole bootstrap...
    const rocmLookups = run.mock.calls.filter(([, args]) =>
      args.some((arg) => arg === ROCM_TORCH_INDEX || ROCM_TORCH_PINS.some((pin) => arg === pin)),
    );
    expect(rocmLookups).toEqual([]);
    // ...and the default runtime stays reusable instead of being rebuilt forever.
    expect(await runtimeReady(bundle, project)).toBe(true);
  });
  it('does not reuse a default runtime after ROCm is selected', async () => {
    forcePlatform('linux');
    const { bundle, project } = await fixture();
    const run = vi.fn(
      async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) => {
        await interpreter(project);
      },
    );
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    expect(await runtimeReady(bundle, project)).toBe(true);
    expect(await runtimeCompatible(bundle, project)).toBe(true);

    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    expect(await runtimeReady(bundle, project)).toBe(false);
    expect(await runtimeCompatible(bundle, project)).toBe(false);
  });
  it('does not mark a runtime ready if the native tokenizer crashes during verification', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(async (_command: string, args: string[]) => {
      await interpreter(project);
      if (args[0] === '-c' && args[1]?.includes('import fastapi')) {
        throw new Error('native import failed');
      }
    });
    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal, undefined, 'global'),
    ).rejects.toThrow('native import failed');
    expect(await runtimeReady(bundle, project)).toBe(false);
    expect(await runtimeInstallInterrupted(project)).toBe(true);
  });
  it('keeps the selected interpreter when updating an existing runtime', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    const run = vi.fn(async (_command: string, _args: string[]) => {});
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).not.toContain('--managed-python');
    expect(sync?.[1]).not.toContain('--reinstall-package');
    expect(sync?.[1]).toContain(runtimePython(project));
  });
  // #5022: its Python still starts, as the shared one uv refuses to change.
  it.each([
    ['is missing', null],
    ['is empty', ''],
    ['was cut off', 'implementation = CPython\n'],
    ['has no value for home', 'home = \nversion_info = 3.11.9\n'],
  ])('makes the environment again when its pyvenv.cfg %s', async (_name, config) => {
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
    const { bundle, project } = await fixture();
    await writeFile(
      join(bundle, 'uv.lock'),
      '[[package]]\nname = "torch"\nversion = "1.0.0"\n\n[[package]]\nname = "nvidia-cublas-cu12"\nversion = "1.0.0"\n',
    );
    await interpreter(project);
    const cfg = join(project, '.venv', 'pyvenv.cfg');
    if (config === null) await rm(cfg);
    else await writeFile(cfg, config);
    const environment = () =>
      readFile(cfg, 'utf8').then(
        (text) => text.includes('home = managed'),
        () => false,
      );
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'sync') {
        // uv would install into the shared Python if the folder were still there.
        await expect(stat(join(project, '.venv'))).rejects.toThrow('ENOENT');
        await interpreter(project);
      }
      if (args[0] === 'pip' && !(await environment()))
        throw new Error('The interpreter is externally managed');
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain('--managed-python');
    expect(await environment()).toBe(true);
  });
  it('moves a half-made environment aside in a folder the user already had', async () => {
    const { project } = await fixture();
    await interpreter(project);
    await rm(join(project, '.venv', 'pyvenv.cfg'));
    await writeFile(join(project, '.venv', 'mine.txt'), 'kept');
    expect(await discardHalfMadeVenv(project, true)).toBe(true);
    const [aside, ...others] = await readdir(project);
    expect(others).toEqual([]);
    expect(aside).toMatch(/^\.venv-unfinished-/);
    expect(await readFile(join(project, aside!, 'mine.txt'), 'utf8')).toBe('kept');
  });
  it('accepts the key in capitals, as Python does', async () => {
    const { project } = await fixture();
    await interpreter(project);
    await writeFile(join(project, '.venv', 'pyvenv.cfg'), 'HOME = managed');
    expect(await discardHalfMadeVenv(project)).toBe(false);
  });
  it('leaves an environment alone when its pyvenv.cfg cannot be read', async () => {
    const { project } = await fixture();
    await interpreter(project);
    await rm(join(project, '.venv', 'pyvenv.cfg'));
    await mkdir(join(project, '.venv', 'pyvenv.cfg')); // EISDIR, as good as locked
    expect(await discardHalfMadeVenv(project)).toBe(false);
    expect((await stat(runtimePython(project))).isFile()).toBe(true);
  });
  it('does not reuse an existing interpreter with the wrong Python version', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[1]?.includes('sys.version_info')) throw new Error('broken interpreter');
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain('--managed-python');
    expect(sync?.[1]).not.toContain(runtimePython(project));
    const cleanIndex = run.mock.calls.findIndex(([, args]) => args[0] === 'cache');
    expect(cleanIndex).toBe(-1);
  });
  it('repairs a broken native PyTorch stack without replacing the interpreter', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    let repaired = false;
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') repaired = true;
      if (
        !repaired &&
        command === runtimePython(project) &&
        (args[1] === RUNTIME_IMPORT_PROBE || args[1] === RUNTIME_NATIVE_IMPORT_PROBE)
      ) {
        throw new Error('missing libtorchaudio.pyd');
      }
    });
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain(runtimePython(project));
    expect(sync?.[1]).not.toContain('--managed-python');
    for (const name of RUNTIME_REPAIR_PACKAGES) {
      expect(sync?.[1]).toContain(name);
    }
    expect(run.mock.calls.find(([, args]) => args[0] === 'cache')?.[1]).toEqual([
      'cache',
      'clean',
      ...RUNTIME_REPAIR_PACKAGES,
    ]);
  });
  it('reports a missing system library instead of reinstalling wheels that cannot supply it', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] !== '-c') return undefined;
      if (args[1] === RUNTIME_IMPORT_PROBE || args[1] === RUNTIME_NATIVE_IMPORT_PROBE) {
        throw new Error("Could not find module 'libtorchaudio.pyd' (or one of its dependencies).");
      }
      if (args[1] === RUNTIME_NATIVE_DIAGNOSTIC_PROBE) {
        return `${NATIVE_DIAGNOSTIC_PREFIX}${JSON.stringify({
          missing_system_libraries: ['vcomp140.dll'],
          extension_present: true,
        })}\n`;
      }
      return undefined;
    });

    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal),
    ).rejects.toMatchObject({
      code: MISSING_SYSTEM_LIBRARY_CODE,
      missingSystemLibraries: ['vcomp140.dll'],
    });
    // No wheel can supply a system library, so nothing is downloaded for it.
    expect(run.mock.calls.some(([, args]) => args[0] === 'sync')).toBe(false);
    expect(run.mock.calls.some(([, args]) => args[0] === 'cache')).toBe(false);
    expect(await runtimeReady(bundle, project)).toBe(false);
  });
  it('reports a missing system library when a fresh install fails verification', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] !== '-c') return undefined;
      if (args[1] === RUNTIME_IMPORT_PROBE) {
        throw new Error("Could not find module 'libtorchaudio.pyd' (or one of its dependencies).");
      }
      if (args[1] === RUNTIME_NATIVE_DIAGNOSTIC_PROBE) {
        return `${NATIVE_DIAGNOSTIC_PREFIX}${JSON.stringify({
          missing_system_libraries: ['msvcp140.dll'],
          extension_present: true,
        })}\n`;
      }
      return undefined;
    });

    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal),
    ).rejects.toMatchObject({ code: MISSING_SYSTEM_LIBRARY_CODE });
  });
  it('treats a finished runtime with a leftover install marker as ready, not interrupted (#3475)', async () => {
    const { bundle, project } = await fixture();
    await installRuntime(
      bundle,
      project,
      'uv',
      async () => interpreter(project),
      new AbortController().signal,
      undefined,
      'global',
    );
    // The marker survived the finished install (Windows refused its removal).
    const marker = join(project, '.runtime-installing');
    await writeFile(marker, '');
    const old = new Date(Date.now() - 60_000);
    await utimes(marker, old, old);

    expect(await runtimeInstallInterrupted(project)).toBe(false);
    expect(await runtimeReady(bundle, project)).toBe(true);
    expect(await runtimeCompatible(bundle, project)).toBe(true);
    expect(existsSync(marker)).toBe(false);
  });
  it('still reports an install that started after the last ready marker as interrupted', async () => {
    const { bundle, project } = await fixture();
    await installRuntime(
      bundle,
      project,
      'uv',
      async () => interpreter(project),
      new AbortController().signal,
      undefined,
      'global',
    );
    const old = new Date(Date.now() - 60_000);
    await utimes(join(project, '.runtime-ready'), old, old);
    await writeFile(join(project, '.runtime-installing'), new Date().toISOString());

    expect(await runtimeInstallInterrupted(project)).toBe(true);
    expect(await runtimeReady(bundle, project)).toBe(false);
  });
  it('resumes an interrupted install from the uv cache instead of evicting its wheels (#3475)', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    await writeFile(join(project, '.runtime-installing'), new Date().toISOString());
    let synced = false;
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') synced = true;
      if (
        !synced &&
        command === runtimePython(project) &&
        (args[1] === RUNTIME_IMPORT_PROBE || args[1] === RUNTIME_NATIVE_IMPORT_PROBE)
      ) {
        throw new Error("No module named 'torch'");
      }
    });
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    expect(run.mock.calls.some(([, args]) => args[0] === 'cache')).toBe(false);
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain(runtimePython(project));
    expect(await runtimeReady(bundle, project)).toBe(true);
    expect(await runtimeInstallInterrupted(project)).toBe(false);
  });
  it('keeps an installed CPU torch through a re-run instead of uninstalling it (#3475)', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
    const { bundle, project } = await fixture();
    const sitePackages = join(project, '.venv', 'Lib', 'site-packages');
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'sync') await interpreter(project);
      if (args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
        return `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'none', sitePackages })}\n`;
      }
      return undefined;
    });
    const install = () =>
      installRuntime(bundle, project, 'uv', run, new AbortController().signal, undefined, 'global');
    await install();
    const syncs = () => run.mock.calls.filter(([, args]) => args[0] === 'sync');
    // First install: exact, nothing CPU-specific to keep yet.
    expect(syncs()[0]?.[1]).not.toContain('--inexact');
    await install();
    const resync = syncs()[1]?.[1];
    expect(resync).toContain('--inexact');
    expect(resync).toEqual(expect.arrayContaining(['--no-install-package', 'torch']));
  });
  it('repairs sentencepiece without evicting healthy PyTorch wheels', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    let synced = false;
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') synced = true;
      if (!synced && command === runtimePython(project) && args[1]?.includes('sentencepiece')) {
        throw new Error('broken sentencepiece native library');
      }
    });
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    expect(run.mock.calls.find(([, args]) => args[0] === 'cache')?.[1]).toEqual([
      'cache',
      'clean',
      'sentencepiece',
    ]);
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).toContain('sentencepiece');
    for (const name of ['torch', 'torchaudio', 'torchvision']) {
      expect(sync?.[1]).not.toContain(name);
    }
  });
  it('repairs an unrelated missing dependency without evicting native wheels', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    let synced = false;
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') synced = true;
      if (!synced && command === runtimePython(project) && args[1] === RUNTIME_IMPORT_PROBE) {
        throw new Error('No module named fastapi');
      }
    });
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    const sync = run.mock.calls.find(([, args]) => args[0] === 'sync');
    expect(sync?.[1]).not.toContain('--reinstall-package');
    expect(run.mock.calls.some(([, args]) => args[0] === 'cache')).toBe(false);
    expect(
      run.mock.calls.some(
        ([command, args]) =>
          command === runtimePython(project) && args[1] === RUNTIME_NATIVE_IMPORT_PROBE,
      ),
    ).toBe(true);
  });
  it('does not continue a cancelled interpreter probe into dependency installation', async () => {
    const { bundle, project } = await fixture();
    await interpreter(project);
    const controller = new AbortController();
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[1]?.includes('sys.version_info')) {
        controller.abort();
        throw new Error('probe aborted');
      }
    });
    await expect(
      installRuntime(bundle, project, 'uv', run, controller.signal, undefined, 'global'),
    ).rejects.toThrow();
    expect(run.mock.calls.some(([, args]) => args[0] === 'sync')).toBe(false);
  });
  it('moves legacy in-project caches before a clean retry can remove them', async () => {
    const { project } = await fixture();
    await mkdir(join(project, '.uv-cache'), { recursive: true });
    await mkdir(join(project, '.python'), { recursive: true });
    await writeFile(join(project, '.uv-cache', 'wheel'), 'verified');
    await writeFile(join(project, '.python', 'interpreter'), 'managed');

    await promoteLegacyRuntimeCaches(project);

    expect(await readFile(join(project, '..', '.uv-cache', 'wheel'), 'utf8')).toBe('verified');
    expect(await readFile(join(project, '..', '.python', 'interpreter'), 'utf8')).toBe('managed');
    await expect(readFile(join(project, '.uv-cache', 'wheel'))).rejects.toThrow();
  });
  it('does not reuse an Electron runtime with an obsolete readiness schema', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await interpreter(project);
    expect(await runtimeCompatible(bundle, project)).toBe(true);
    await writeFile(join(project, '.runtime-ready'), 'legacy-manifest-only-stamp');
    expect(await runtimeCompatible(bundle, project)).toBe(false);
  });
  it('does not copy the web UI into the runtime project', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    // The backend serves the packaged build in place (OMNIVOICE_FRONTEND_DIST);
    // a staged copy would only ever be a stale second source of truth (#2599).
    expect(existsSync(join(project, 'frontend'))).toBe(false);
    expect(existsSync(join(project, 'backend', 'main.py'))).toBe(true);
    expect(await readFile(join(project, 'config', 'app.json'), 'utf8')).toBe('config/app.json');
  });
  it('replaces obsolete bundled modules without removing the interpreter or user files', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await interpreter(project);
    await writeFile(join(project, 'backend', 'obsolete.py'), 'old');
    await writeFile(join(project, 'personal.txt'), 'preserve');
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    await stageRuntimeSources(bundle, project);
    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
    await expect(readFile(join(project, 'backend', 'obsolete.py'))).rejects.toThrow();
    expect(await readFile(runtimePython(project), 'utf8')).toBe('interpreter');
    expect(await readFile(join(project, 'personal.txt'), 'utf8')).toBe('preserve');
  });
  // A Nix-store bundle is 0444 files in 0555 folders (#4764).
  async function makeReadOnly(path: string): Promise<void> {
    const { lstat, readdir } = await import('node:fs/promises');
    const info = await lstat(path);
    if (info.isDirectory()) {
      for (const entry of await readdir(path)) await makeReadOnly(join(path, entry));
      await chmod(path, 0o555);
    } else await chmod(path, 0o444);
  }
  const restoreWritable = (path: string) => makeOwnerWritable(path);
  it('stages a read-only bundle as a writable project and restages over it (#4764)', async () => {
    const { bundle, project } = await fixture();
    await makeReadOnly(bundle);
    try {
      await stageRuntimeSources(bundle, project);
      // The mirror rewrites the staged lock; a read-only copy fails with EACCES.
      await writeFile(join(project, 'uv.lock'), 'mirrored');
      await writeFile(join(project, 'backend', 'extra.py'), 'x');
      await stageRuntimeSources(bundle, project);
      expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe('uv.lock');
      expect(existsSync(join(project, 'backend', 'extra.py'))).toBe(false);
      expect(existsSync(join(project, '.previous-backend'))).toBe(false);
    } finally {
      await restoreWritable(bundle);
      await restoreWritable(project);
    }
  });
  it('repairs a read-only project and leftovers an older stage left behind (#4764)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await cp(join(project, 'vendor'), join(project, '.previous-vendor-wheels'), {
      recursive: true,
    });
    await makeReadOnly(join(project, '.previous-vendor-wheels'));
    await makeReadOnly(join(project, 'backend'));
    await makeReadOnly(join(project, 'uv.lock'));
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    try {
      await stageRuntimeSources(bundle, project);
      expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
      expect(existsSync(join(project, '.previous-vendor-wheels'))).toBe(false);
      await writeFile(join(project, 'uv.lock'), 'mirrored');
    } finally {
      await restoreWritable(project);
    }
  });
  it('falls back to an in-place copy when Windows keeps a folder locked (#3010, #2669)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await writeFile(join(project, 'backend', 'obsolete.py'), 'old');
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    const locked = async () => {
      throw Object.assign(new Error('EPERM: operation not permitted, rename'), { code: 'EPERM' });
    };
    await stageRuntimeSources(bundle, project, locked);
    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
    expect(existsSync(join(project, 'backend', 'obsolete.py'))).toBe(false);
    expect(existsSync(join(project, '.incoming-backend'))).toBe(false);
  });
  it('updates in place when a locked .previous folder blocks the swap (#3409)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    const previous = join(project, '.previous-backend');
    const lockedRm = (async (
      path: Parameters<typeof rm>[0],
      options?: Parameters<typeof rm>[1],
    ) => {
      if (path === previous) throw Object.assign(new Error('EPERM: unlink'), { code: 'EPERM' });
      return rm(path, options);
    }) as typeof rm;
    const rename = vi.fn(async (_from: string, _to: string) => {});
    await stageRuntimeSources(bundle, project, rename, {
      fs: { cp, rm: lockedRm },
      retry: { platform: 'win32', sleep: async () => {} },
    });
    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
    expect(rename.mock.calls.some(([from]) => String(from).includes('backend'))).toBe(false);
  });
  it.each([
    ['briefly', 2],
    ['through every retry', Infinity],
  ])('stages past a leftover whose files a scanner holds %s (#4926)', async (_label, held) => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    const leftover = join(project, '.incoming-backend');
    await mkdir(join(leftover, 'config'), { recursive: true });
    await writeFile(join(leftover, 'config', 'stale.py'), 'stale');
    let blocked = 0;
    const heldRm = (async (...args: Parameters<typeof rm>) => {
      if (args[0] === leftover && blocked++ < held) {
        throw Object.assign(new Error('ENOTEMPTY: directory not empty, rmdir'), {
          code: 'ENOTEMPTY',
          syscall: 'rmdir',
        });
      }
      return rm(...args);
    }) as typeof rm;
    await stageRuntimeSources(bundle, project, undefined, {
      fs: { cp, rm: heldRm },
      retry: { platform: 'win32', sleep: async () => {} },
    });
    expect(blocked).toBeGreaterThan(2);
    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
    expect(existsSync(join(project, 'backend', 'config', 'stale.py'))).toBe(false);
  });
  it('retries a copy that a scanner briefly blocks before giving up (#3409)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await writeFile(join(bundle, 'backend', 'main.py'), 'new');
    const locked = async () => {
      throw Object.assign(new Error('EPERM: operation not permitted, rename'), { code: 'EPERM' });
    };
    let blocked = 0;
    const flakyCp = (async (...args: Parameters<typeof cp>) => {
      if (args[1] === join(project, 'backend') && blocked++ < 2) {
        throw Object.assign(new Error('EBUSY: resource busy'), { code: 'EBUSY' });
      }
      return cp(...args);
    }) as typeof cp;
    await stageRuntimeSources(bundle, project, locked, {
      fs: { cp: flakyCp, rm },
      retry: { platform: 'win32', sleep: async () => {} },
    });
    expect(blocked).toBe(3);
    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new');
  });
  it('names the lock and the fix when a folder stays locked through every retry (#3409)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    const locked = async () => {
      throw Object.assign(new Error('EPERM: operation not permitted, rename'), { code: 'EPERM' });
    };
    const lockedCp = (async (...args: Parameters<typeof cp>) => {
      if (args[1] === join(project, 'backend')) {
        throw Object.assign(new Error('EPERM: operation not permitted, open'), { code: 'EPERM' });
      }
      return cp(...args);
    }) as typeof cp;
    const failure = stageRuntimeSources(bundle, project, locked, {
      fs: { cp: lockedCp, rm },
      retry: { platform: 'win32', sleep: async () => {} },
    });
    await expect(failure).rejects.toMatchObject({ code: RUNTIME_FILES_LOCKED_CODE });
    await expect(failure).rejects.toThrow(/OneDrive.*press Retry/s);
    expect(existsSync(join(project, '.incoming-backend'))).toBe(false);
  });
  it.each(['darwin', 'linux'] as const)(
    'keeps a %s permission error as-is instead of the Windows lock guidance',
    async (platform) => {
      const { bundle, project } = await fixture();
      await stageRuntimeSources(bundle, project);
      const denied = async () => {
        throw Object.assign(new Error('EACCES: permission denied, rename'), { code: 'EACCES' });
      };
      const deniedCp = (async (...args: Parameters<typeof cp>) => {
        if (args[1] === join(project, 'backend')) {
          throw Object.assign(new Error('EACCES: permission denied, open'), { code: 'EACCES' });
        }
        return cp(...args);
      }) as typeof cp;
      const failure = stageRuntimeSources(bundle, project, denied, {
        fs: { cp: deniedCp, rm },
        retry: { platform, sleep: async () => {} },
      });
      await expect(failure).rejects.toMatchObject({ code: 'EACCES' });
    },
  );
  it('still fails on a rename error that is not a lock', async () => {
    const { bundle, project } = await fixture();
    const broken = async () => {
      throw Object.assign(new Error('ENOSPC'), { code: 'ENOSPC' });
    };
    await expect(stageRuntimeSources(bundle, project, broken)).rejects.toThrow('ENOSPC');
  });
  it('falls back to streaming bytes when Windows Store copyfile fails with UNKNOWN (#4879)', async () => {
    const { bundle, project } = await fixture();
    await mkdir(join(bundle, 'backend', 'api'), { recursive: true });
    await mkdir(join(bundle, 'backend', '__pycache__'), { recursive: true });
    await writeFile(
      join(bundle, 'backend', 'api', 'dependencies.py'),
      'def require_local(): pass\n',
    );
    await writeFile(join(bundle, 'backend', 'empty.py'), '');
    await writeFile(join(bundle, 'backend', '__pycache__', 'stale.pyc'), 'bytecode');
    const wheelBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x00, 0xff, 0x10]);
    await writeFile(
      join(bundle, 'vendor', 'wheels', 'docopt-0.6.2-py2.py3-none-any.whl'),
      wheelBytes,
    );

    let cpCalls = 0;
    const storeEncryptedCp = (async (
      _src: Parameters<typeof cp>[0],
      dest: Parameters<typeof cp>[1],
    ) => {
      cpCalls += 1;
      // Leave a partial file behind before failing, as fs.cp does mid-tree.
      await mkdir(String(dest), { recursive: true });
      await writeFile(join(String(dest), 'partial.tmp'), 'stale');
      throw Object.assign(
        new Error(
          `UNKNOWN: unknown error, copyfile '${join(bundle, 'backend', 'api', 'dependencies.py')}' -> '${join(String(dest), 'api', 'dependencies.py')}'`,
        ),
        { code: 'UNKNOWN', syscall: 'copyfile' },
      );
    }) as typeof cp;

    await stageRuntimeSources(bundle, project, undefined, {
      fs: { cp: storeEncryptedCp, rm },
      retry: { platform: 'win32', sleep: async () => {} },
    });

    expect(cpCalls).toBe(1);
    expect(await readFile(join(project, 'backend', 'api', 'dependencies.py'), 'utf8')).toBe(
      'def require_local(): pass\n',
    );
    expect(await readFile(join(project, 'backend', 'empty.py'), 'utf8')).toBe('');
    expect(
      await readFile(join(project, 'vendor', 'wheels', 'docopt-0.6.2-py2.py3-none-any.whl')),
    ).toEqual(wheelBytes);
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe('uv.lock');
    expect(existsSync(join(project, 'backend', 'partial.tmp'))).toBe(false);
    expect(existsSync(join(project, 'backend', '__pycache__'))).toBe(false);
    expect(existsSync(join(project, 'frontend'))).toBe(false);
    expect(existsSync(join(project, '.incoming-backend'))).toBe(false);
  });
  it('falls back to streaming bytes during in-place mirror when Windows copyfile fails (#4879)', async () => {
    const { bundle, project } = await fixture();
    await stageRuntimeSources(bundle, project);
    await writeFile(join(project, 'backend', 'obsolete.py'), 'old');
    await writeFile(join(bundle, 'backend', 'main.py'), 'new-from-store');
    const locked = async () => {
      throw Object.assign(new Error('EPERM: operation not permitted, rename'), { code: 'EPERM' });
    };
    const mirrorCopyfileFails = (async (...args: Parameters<typeof cp>) => {
      if (args[1] === join(project, 'backend')) {
        throw Object.assign(new Error('UNKNOWN: unknown error, copyfile'), {
          code: 'UNKNOWN',
          syscall: 'copyfile',
        });
      }
      return cp(...args);
    }) as typeof cp;

    await stageRuntimeSources(bundle, project, locked, {
      fs: { cp: mirrorCopyfileFails, rm },
      retry: { platform: 'win32', sleep: async () => {} },
    });

    expect(await readFile(join(project, 'backend', 'main.py'), 'utf8')).toBe('new-from-store');
    expect(existsSync(join(project, 'backend', 'obsolete.py'))).toBe(false);
  });
  it('does not mask non-copyfile UNKNOWN errors or non-Windows copyfile failures (#4879)', async () => {
    const { bundle, project } = await fixture();
    const mkdirUnknown = (async () => {
      throw Object.assign(new Error('UNKNOWN: unknown error, mkdir'), {
        code: 'UNKNOWN',
        syscall: 'mkdir',
      });
    }) as typeof cp;
    await expect(
      stageRuntimeSources(bundle, project, undefined, {
        fs: { cp: mkdirUnknown, rm },
        retry: { platform: 'win32', sleep: async () => {} },
      }),
    ).rejects.toMatchObject({ code: 'UNKNOWN', syscall: 'mkdir' });

    const copyfileUnknown = (async () => {
      throw Object.assign(new Error('UNKNOWN: unknown error, copyfile'), {
        code: 'UNKNOWN',
        syscall: 'copyfile',
      });
    }) as typeof cp;
    await expect(
      stageRuntimeSources(bundle, project, undefined, {
        fs: { cp: copyfileUnknown, rm },
        retry: { platform: 'linux', sleep: async () => {} },
      }),
    ).rejects.toMatchObject({ code: 'UNKNOWN', syscall: 'copyfile' });
  });
  it('does not leave a ready marker after a failed repair', async () => {
    const { bundle, project } = await fixture();
    await installRuntime(
      bundle,
      project,
      'uv',
      async () => interpreter(project),
      new AbortController().signal,
    );
    await expect(
      installRuntime(
        bundle,
        project,
        'uv',
        async () => {
          throw new Error('offline');
        },
        new AbortController().signal,
      ),
    ).rejects.toThrow('offline');
    expect(await runtimeReady(bundle, project)).toBe(false);
  });
  it('does not download or run commands after cancellation', async () => {
    const { bundle, project } = await fixture();
    const controller = new AbortController();
    controller.abort();
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const run = vi.fn();
    await expect(installRuntime(bundle, project, null, run, controller.signal)).rejects.toThrow();
    expect(fetch).not.toHaveBeenCalled();
    expect(run).not.toHaveBeenCalled();
  });
  it('rejects insufficient space before downloads or commands', async () => {
    const { bundle, project } = await fixture();
    vi.mocked(statfs).mockResolvedValueOnce({ bavail: 1024, bsize: 1024 } as Awaited<
      ReturnType<typeof statfs>
    >);
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const run = vi.fn();
    await expect(
      installRuntime(bundle, project, null, run, new AbortController().signal),
    ).rejects.toThrow(/needs at least \d+ GB/);
    expect(fetch).not.toHaveBeenCalled();
    expect(run).not.toHaveBeenCalled();
  });
  it('drops partial downloads before checking free space', async () => {
    const { bundle, project } = await fixture();
    const partial = join(project, '..', '.uv-cache', '.tmpHZ1msW');
    await mkdir(partial, { recursive: true });
    await writeFile(join(partial, 'torch.so'), 'partial');
    let partialAtCheck: boolean | undefined;
    vi.mocked(statfs).mockImplementationOnce(async () => {
      partialAtCheck = existsSync(partial);
      return { bavail: 1024, bsize: 1024 } as Awaited<ReturnType<typeof statfs>>;
    });
    await expect(
      installRuntime(bundle, project, null, vi.fn(), new AbortController().signal),
    ).rejects.toThrow('GB of free disk space');
    expect(partialAtCheck).toBe(false);
  });
  it('reuses the app-private uv after a cancelled or failed installation', async () => {
    const { bundle, project } = await fixture();
    await mkdir(join(project, '.tools'), { recursive: true });
    const executable = join(project, '.tools', process.platform === 'win32' ? 'uv.exe' : 'uv');
    await writeFile(executable, 'uv');
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const run = vi.fn(async (_command: string) => interpreter(project));
    await installRuntime(
      bundle,
      project,
      null,
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    expect(fetch).not.toHaveBeenCalled();
    expect(run.mock.calls[0]?.[0]).toBe(executable);
  });
  async function cudaHost(complete = true) {
    forcePlatform('linux');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    const { bundle, project } = await fixture();
    const sitePackages = join(project, '.venv', 'lib', 'python3.11', 'site-packages');
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') await interpreter(project);
      if (command === runtimePython(project) && args[1]?.includes('VOICESTUDIO_CUDNN8_PROBE=')) {
        return `VOICESTUDIO_CUDNN8_PROBE=${JSON.stringify({ device: 'cuda', sitePackages })}\n`;
      }
      if (args[0] === 'pip' && complete) {
        const libDir = join(sitePackages, 'cudnn8_compat', 'nvidia', 'cudnn', 'lib');
        await mkdir(libDir, { recursive: true });
        await Promise.all(
          Array.from({ length: 5 }, (_, index) =>
            writeFile(join(libDir, `libcudnn-${index}.so.8`), 'library'),
          ),
        );
      }
      return undefined;
    });
    const logs: string[] = [];
    const install = (signal = new AbortController().signal) =>
      installRuntime(bundle, project, 'uv', run, signal, undefined, 'global', {
        log: (line) => logs.push(line),
      });
    const pip = () =>
      run.mock.calls.filter(([, args]) => args[0] === 'pip').map(([, args]) => args);
    const downloads = join(project, '..', '.tmp', 'cudnn8-wheel');
    return { bundle, project, sitePackages, run, logs, install, pip, downloads };
  }

  it('installs cuDNN 8 from the hash-verified download, not from an index (#4901)', async () => {
    fakeCudnnWheel(servePayload);
    const host = await cudaHost();
    await host.install();
    expect(host.pip()).toHaveLength(1);
    expect(host.pip()[0]!.at(-1)).toMatch(/nvidia_cudnn_cu12-test\.whl$/);
    expect(host.pip()[0]).toContain(join(host.sitePackages, 'cudnn8_compat'));
    expect(await runtimeReady(host.bundle, host.project)).toBe(true);
  });

  it.each([
    ['the download fails', async () => Promise.reject(new HttpStatusError(503, 'host'))],
    [
      'the file does not match its hash',
      async (start: number, end: number) =>
        (async function* () {
          yield Buffer.alloc(end - start + 1);
        })(),
    ],
  ])(
    'finishes setup and records the reason when %s (#4901)',
    async (_name, serve) => {
      vi.useFakeTimers({
        toFake: ['setTimeout'],
        shouldAdvanceTime: true,
        advanceTimeDelta: 1_000,
      });
      fakeCudnnWheel(serve);
      const host = await cudaHost();
      try {
        await host.install();
      } finally {
        vi.useRealTimers();
      }
      expect(host.pip()).toEqual([]);
      expect(host.logs.join('\n')).toContain('Setup continues');
      expect(await runtimeReady(host.bundle, host.project)).toBe(true);
    },
    30_000,
  );

  it('asks uv for the pin when a proxy strips byte ranges, without a long timeout', async () => {
    fakeCudnnWheel(async () => Promise.reject(new RangeUnsupportedError('https://proxy.test/x')));
    const host = await cudaHost();
    await host.install();
    expect(host.pip()[0]!.at(-1)).toBe(CUDNN8_COMPAT_PIN);
    const env = (host.run.mock.calls.find(([, args]) => args[0] === 'pip') as unknown[])[3];
    expect(env).toMatchObject({ UV_HTTP_TIMEOUT: '60' });
  });

  it('keeps setup going when uv leaves a partial library set', async () => {
    fakeCudnnWheel(servePayload);
    const host = await cudaHost(false);
    await host.install();
    expect(await runtimeReady(host.bundle, host.project)).toBe(true);
  });

  it('stops on cancel during the cuDNN download instead of finishing setup', async () => {
    const controller = new AbortController();
    fakeCudnnWheel(async () => {
      controller.abort(new Error('cancelled'));
      throw new Error('cancelled');
    });
    const host = await cudaHost();
    await expect(host.install(controller.signal)).rejects.toThrow('cancelled');
    expect(await runtimeReady(host.bundle, host.project)).toBe(false);
  });

  it('adds the skipped libraries the next time setup runs, and clears old downloads (#4901)', async () => {
    fakeCudnnWheel(async () => Promise.reject(new HttpStatusError(404, 'host')));
    const host = await cudaHost();
    await host.install();
    expect(host.pip()).toHaveLength(0);
    // A wheel left over from an earlier pin must not stay beside the new one.
    await mkdir(host.downloads, { recursive: true });
    await writeFile(join(host.downloads, 'nvidia_cudnn_cu12-old.whl.part'), 'stale');
    fakeCudnnWheel(async () => Promise.reject(new HttpStatusError(404, 'host')));
    await host.install();
    expect(existsSync(join(host.downloads, 'nvidia_cudnn_cu12-old.whl.part'))).toBe(false);
    fakeCudnnWheel(servePayload);
    await host.install();
    expect(host.pip()).toHaveLength(1);
    expect(existsSync(host.downloads)).toBe(false);
  });

  it('pins one PyPI wheel per NVIDIA platform', () => {
    for (const [platform, artifact] of Object.entries(pinnedCudnnWheels)) {
      expect(['linux-x64', 'win32-x64']).toContain(platform);
      expect(artifact!.url.startsWith('https://files.pythonhosted.org/packages/')).toBe(true);
      expect(artifact!.sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(artifact!.filename).toContain('8.9.7.29');
    }
  });
  it('clears CTranslate2 executable-stack requests in Linux ELF libraries', async () => {
    const { project } = await fixture();
    const sitePackages = join(project, '.venv', 'lib', 'python3.11', 'site-packages');
    const libraryDir = join(sitePackages, 'ctranslate2.libs');
    await mkdir(libraryDir, { recursive: true });
    const library = join(libraryDir, 'libctranslate2-test.so.4.4.0');
    const elf = Buffer.alloc(120);
    elf.set([0x7f, 0x45, 0x4c, 0x46, 2, 1]);
    elf.writeBigUInt64LE(64n, 32);
    elf.writeUInt16LE(56, 54);
    elf.writeUInt16LE(1, 56);
    elf.writeUInt32LE(0x6474e551, 64);
    elf.writeUInt32LE(7, 68);
    await writeFile(library, elf);
    expect(await clearCtranslate2ExecutableStack(sitePackages, 'linux')).toBe(1);
    expect((await readFile(library)).readUInt32LE(68)).toBe(6);
    expect(await clearCtranslate2ExecutableStack(sitePackages, 'linux')).toBe(0);
  });
  it('does not mark a cancelled dependency install ready or run its import check', async () => {
    const { bundle, project } = await fixture();
    const controller = new AbortController();
    const run = vi.fn(async () => {
      await interpreter(project);
      controller.abort();
    });
    await expect(installRuntime(bundle, project, 'uv', run, controller.signal)).rejects.toThrow();
    expect(run).toHaveBeenCalledTimes(1);
    expect(await runtimeReady(bundle, project)).toBe(false);
  });
  it('checks every Visual C++ library the locked wheels import', () => {
    // From the import tables of the wheels in uv.lock: msvcp140_1 is onnxruntime's.
    for (const dll of ['msvcp140', 'msvcp140_1', 'vcruntime140', 'vcruntime140_1', 'vcomp140'])
      expect(RUNTIME_NATIVE_DIAGNOSTIC_PROBE).toContain(`"${dll}.dll"`);
  });
  it('reports missing Windows libraries before the first large download (#5150)', async () => {
    forcePlatform('win32');
    const { bundle, project } = await fixture(); // has no bundled libraries
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'python' && args[1] === 'find') return '/managed/python';
      if (args.includes(RUNTIME_NATIVE_DIAGNOSTIC_PROBE))
        return (
          NATIVE_DIAGNOSTIC_PREFIX +
          JSON.stringify({ missing_system_libraries: ['msvcp140.dll', 'vcomp140.dll'] })
        );
    });
    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal, undefined, 'global'),
    ).rejects.toMatchObject({
      code: MISSING_SYSTEM_LIBRARY_CODE,
      missingSystemLibraries: ['msvcp140.dll', 'vcomp140.dll'],
    });
    expect(run.mock.calls.some(([, args]) => args.includes('sync'))).toBe(false);
  });
  it.each(['missing', 'onnxruntime', 'outdated', 'late', 'existing', 'tampered', 'external'])(
    'supplies the Windows libraries that come with the app (%s, #5150)',
    async (scenario) => {
      forcePlatform('win32');
      const { bundle, project } = await fixture();
      const managed = join(dirname(project), '.python');
      await mkdir(managed);
      // A Python that setup did not install is never changed.
      const home = join(
        scenario === 'external' ? dirname(project) : managed,
        'cpython-3.11.16-windows-x86_64-none',
      );
      const python = join(home, 'python.exe');
      await mkdir(home, { recursive: true });
      await writeFile(python, '');
      await mkdir(join(bundle, 'bin'));
      const dll =
        { outdated: 'msvcp140.dll', onnxruntime: 'msvcp140_1.dll' }[scenario] ?? 'vcomp140.dll';
      await writeFile(join(bundle, 'bin', dll), scenario === 'tampered' ? 'altered' : 'runtime');
      await writeFile(
        join(bundle, 'bin', 'checksums.sha256'),
        createHash('sha256').update('runtime').digest('hex') + '  ' + dll + '\n',
      );
      if (scenario === 'existing') await interpreter(project);
      let synced = false;
      const run = vi.fn(async (_command: string, args: string[]) => {
        if (args[0] === 'python' && args[1] === 'find') return python;
        const lacking = !existsSync(join(home, dll));
        if (args.includes(RUNTIME_NATIVE_DIAGNOSTIC_PROBE)) {
          const old = scenario === 'outdated' && lacking;
          const seen = scenario !== 'late' || synced; // uv then used another private Python
          return (
            NATIVE_DIAGNOSTIC_PREFIX +
            JSON.stringify({
              missing_system_libraries: lacking && !old && seen ? [dll] : [],
              msvcp140: old
                ? { path: 'C:/Windows/System32/msvcp140.dll', version: '14.29.0.0' }
                : null,
              base_executable: python,
            })
          );
        }
        if (args[0] === 'sync') {
          synced = true;
          await interpreter(project);
        }
        if (args[1] === RUNTIME_IMPORT_PROBE && lacking) throw new Error('DLL load failed');
      });
      const signal = new AbortController().signal;
      const setup = installRuntime(bundle, project, 'uv', run, signal, undefined, 'global');
      if (scenario === 'tampered' || scenario === 'external') {
        await expect(setup).rejects.toMatchObject({ code: MISSING_SYSTEM_LIBRARY_CODE });
        expect(existsSync(join(home, dll))).toBe(false);
        expect(synced).toBe(false);
        return;
      }
      await setup;
      expect(await readFile(join(home, dll), 'utf8')).toBe('runtime');
      expect(await runtimeReady(bundle, project)).toBe(true);
    },
  );
  it('leaves no damaged library behind when copying one is interrupted (#5150)', async () => {
    const { bundle, project } = await fixture();
    const managed = join(dirname(project), '.python');
    const home = join(managed, 'cpython-3.11.16-windows-x86_64-none');
    await mkdir(home, { recursive: true });
    await writeFile(join(home, 'python.exe'), '');
    await mkdir(join(bundle, 'bin'));
    await writeFile(join(bundle, 'bin', 'vcomp140.dll'), 'runtime');
    await writeFile(
      join(bundle, 'bin', 'checksums.sha256'),
      createHash('sha256').update('runtime').digest('hex') + '  vcomp140.dll\n',
    );
    const diagnosis = {
      missingSystemLibraries: ['vcomp140.dll'],
      extensionPresent: true,
      baseExecutable: join(home, 'python.exe'),
    };
    vi.mocked(writeFile).mockImplementationOnce(async (file) => {
      await writeFile(file, 'run');
      throw new Error('ENOSPC: no space left on device');
    });
    expect(await supplyBundledLibraries(bundle, managed, diagnosis)).toBe(false);
    expect(await readdir(home)).toEqual(['python.exe']);
    // Retry then supplies the whole file.
    expect(await supplyBundledLibraries(bundle, managed, diagnosis)).toBe(true);
    expect(await readFile(join(home, 'vcomp140.dll'), 'utf8')).toBe('runtime');
    // A file that is already there is kept.
    await writeFile(join(home, 'vcomp140.dll'), 'own');
    expect(await supplyBundledLibraries(bundle, managed, diagnosis)).toBe(false);
    expect(await readFile(join(home, 'vcomp140.dll'), 'utf8')).toBe('own');
  });
  it('replaces an ARM64 interpreter instead of asking for its libraries (#5150)', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('arm64');
    const { bundle, project } = await fixture();
    await interpreter(project);
    let synced = false;
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'sync') synced = true;
      if (command !== runtimePython(project) || synced) return;
      if (args[1]?.includes('platform.machine()')) throw new Error('AssertionError');
      if (args.includes(RUNTIME_NATIVE_DIAGNOSTIC_PROBE))
        return (
          NATIVE_DIAGNOSTIC_PREFIX + JSON.stringify({ missing_system_libraries: ['vcomp140.dll'] })
        );
    });
    const signal = new AbortController().signal;
    await installRuntime(bundle, project, 'uv', run, signal, undefined, 'global');
    expect(run.mock.calls.find(([, args]) => args[0] === 'sync')?.[1]).toContain(
      '--managed-python',
    );
  });
  it('stops before any wheel downloads when the interpreter is refused', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(async (command: string, args: string[]) => {
      if (args[0] === 'python' && args[1] === 'find')
        return 'warning: something minor\n/managed/python\nwarning: another\n';
      if (command === '/managed/python')
        throw Object.assign(new Error('Could not start /managed/python: spawn UNKNOWN'), {
          code: 'UNKNOWN',
        });
    });
    const refused = await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
    ).catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(RuntimeLaunchRefusedError);
    expect((refused as RuntimeLaunchRefusedError).program).toBe('/managed/python');
    expect((refused as Error).message).toBe('spawn UNKNOWN');
    expect(run.mock.calls.some(([, args]) => args.includes('sync'))).toBe(false);
    expect(run.mock.calls[0]![1]).toEqual(expect.arrayContaining(['--no-bin', '--no-registry']));
  });
  it('leaves other interpreter check problems for the sync to report', async () => {
    const { bundle, project } = await fixture();
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === 'python') throw new Error('download failed');
      await interpreter(project);
    });
    await installRuntime(bundle, project, 'uv', run, new AbortController().signal);
    expect(run.mock.calls.some(([, args]) => args.includes('sync'))).toBe(true);
  });
  it('pins the release workflow installer version', async () => {
    const release = await readFile(
      new URL('../../../.github/workflows/electron-release.yml', import.meta.url),
      'utf8',
    );
    expect(release).toContain(`version: '${UV_VERSION}'`);
  });
});

it('hands explicit download proxies and loopback bypasses to uv', async () => {
  const { bundle, project } = await fixture();
  vi.stubEnv('HTTPS_PROXY', 'socks5h://127.0.0.1:10808');
  vi.stubEnv('NO_PROXY', 'internal.example');
  vi.stubEnv('PYTHONPATH', '/must-not-leak-into-runtime-overrides');
  const run = vi.fn(
    async (_command: string, _args: string[], _cwd: string, _env?: NodeJS.ProcessEnv) =>
      interpreter(project),
  );
  await installRuntime(
    bundle,
    project,
    'uv',
    run,
    new AbortController().signal,
    undefined,
    'global',
  );
  const env = run.mock.calls.find(([, args]) => args[0] === 'sync')?.[3];
  expect(env?.HTTPS_PROXY).toBe('socks5h://127.0.0.1:10808');
  expect(env?.NO_PROXY).toContain('localhost,127.0.0.1,::1');
  expect(env?.PYTHONPATH).toBeUndefined();
});

describe('import verification names the module that crashed (#3293)', () => {
  it('announces each runtime module before importing it', () => {
    expect(RUNTIME_IMPORT_PROBE.split('\n')).toEqual([
      "print('VOICESTUDIO_IMPORT=fastapi', flush=True)",
      'import fastapi',
      "print('VOICESTUDIO_IMPORT=uvicorn', flush=True)",
      'import uvicorn',
      "print('VOICESTUDIO_IMPORT=omnivoice', flush=True)",
      'import omnivoice',
      "print('VOICESTUDIO_IMPORT=faster_whisper', flush=True)",
      'import faster_whisper',
      "print('VOICESTUDIO_IMPORT=sentencepiece', flush=True)",
      'import sentencepiece',
      "print('VOICESTUDIO_IMPORT=torch', flush=True)",
      'import torch',
      "print('VOICESTUDIO_IMPORT=torchaudio', flush=True)",
      'import torchaudio',
      "print('VOICESTUDIO_IMPORT=torchvision', flush=True)",
      'import torchvision',
    ]);
  });

  it('reads the last announced module from partial output', () => {
    expect(lastImportAttempted('VOICESTUDIO_IMPORT=fastapi\nVOICESTUDIO_IMPORT=torch\n')).toBe(
      'torch',
    );
    expect(lastImportAttempted('no markers here')).toBeNull();
    expect(lastImportAttempted(undefined)).toBeNull();
  });
});

describe('regional PyPI mirror for the frozen sync (#3444)', () => {
  const WHEEL = 'packages/a8/db/253133d7/accelerate-1.14.0-py3-none-any.whl';
  const LOCK = [
    '[[package]]',
    'name = "accelerate"',
    'source = { registry = "https://pypi.org/simple" }',
    `wheels = [{ url = "https://files.pythonhosted.org/${WHEEL}", hash = "sha256:e943", size = 1 }]`,
    '[[package]]',
    'name = "torch"',
    'wheels = [{ url = "https://download-r2.pytorch.org/whl/cu128/torch.whl", hash = "sha256:aa" }]',
    '',
  ].join('\n');
  async function lockedFixture() {
    const paths = await fixture();
    await writeFile(join(paths.bundle, 'uv.lock'), LOCK);
    return paths;
  }
  function recordingRun(project: string, fail = 0) {
    const seen: string[] = [];
    let failures = fail;
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] !== 'sync') return undefined;
      seen.push(await readFile(join(project, 'uv.lock'), 'utf8'));
      if (failures-- > 0) throw new Error('Runtime setup exited with code 2');
      await interpreter(project);
      return undefined;
    });
    return { run, seen };
  }

  it('syncs the china region from the aliyun mirror and restores the bundled lock', async () => {
    const { bundle, project } = await lockedFixture();
    const { run, seen } = recordingRun(project);
    const log = vi.fn();
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'china',
      {
        log,
      },
    );
    expect(seen).toHaveLength(1);
    expect(seen[0]).toContain(
      `url = "https://mirrors.aliyun.com/pypi/${WHEEL}", hash = "sha256:e943"`,
    );
    expect(seen[0]).toContain('https://mirrors.aliyun.com/pytorch-wheels/cu128/torch.whl');
    expect(seen[0]).not.toContain('files.pythonhosted.org');
    expect(log).toHaveBeenCalledWith(expect.stringContaining('mirrors.aliyun.com'));
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(LOCK);
    expect(await runtimeReady(bundle, project)).toBe(true);
    expect(await runtimeCompatible(bundle, project)).toBe(true);
  });

  it('Auto recovers a later source-archive DNS failure through the pinned mirror', async () => {
    const { bundle, project } = await fixture();
    const archive = 'packages/hash/antlr4-python3-runtime-4.9.3.tar.gz';
    const lock = `${LOCK}\n[[package]]\nname = "antlr4-python3-runtime"\nsdist = { url = "https://files.pythonhosted.org/${archive}", hash = "sha256:archive" }\n`;
    await writeFile(join(bundle, 'uv.lock'), lock);
    const seen: string[] = [];
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] !== 'sync' || args.includes('--dry-run')) return undefined;
      seen.push(await readFile(join(project, 'uv.lock'), 'utf8'));
      expect(args).toContain('--frozen');
      if (seen.length === 1)
        throw Object.assign(new Error('Runtime setup exited with code 1'), {
          stderr: `error sending request for url (https://files.pythonhosted.org/${archive})\ndns error: No such host is known`,
        });
      await interpreter(project);
      return undefined;
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'auto',
    );
    expect(seen).toHaveLength(2);
    expect(seen[0]).toBe(lock);
    expect(seen[1]).toContain(
      `https://mirrors.aliyun.com/pypi/${archive}", hash = "sha256:archive"`,
    );
    // PyTorch's server did not fail, so its wheels stay there.
    expect(seen[1]).toContain('https://download-r2.pytorch.org/whl/cu128/torch.whl');
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(lock);
    expect(await runtimeReady(bundle, project)).toBe(true);
  });

  it.each(['global', 'russia', 'restricted'] as const)(
    'leaves the lock byte-identical for the %s region',
    async (region) => {
      const { bundle, project } = await lockedFixture();
      const { run, seen } = recordingRun(project);
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        region,
      );
      expect(seen).toEqual([LOCK]);
    },
  );

  describe('the auto region', () => {
    // Big enough for the speed check to sample.
    const SAMPLED = LOCK.replace('size = 1 }', 'size = 1048576 }');
    async function autoInstall(fetchImpl: (url: string) => Promise<Response>) {
      vi.stubGlobal('fetch', vi.fn(fetchImpl));
      const { bundle, project } = await fixture();
      await writeFile(join(bundle, 'uv.lock'), SAMPLED);
      const { run, seen } = recordingRun(project);
      const log = vi.fn();
      await installRuntime(
        bundle,
        project,
        'uv',
        run,
        new AbortController().signal,
        undefined,
        'auto',
        {
          log,
        },
      );
      return { seen, log };
    }
    const body = () => new Response(new Uint8Array(PYPI_SPEED_SAMPLE_BYTES), { status: 206 });

    it('uses the aliyun mirror when it answers and PyPI does not', async () => {
      const { seen, log } = await autoInstall(async (url) => {
        if (url.includes('files.pythonhosted.org')) throw new Error('ETIMEDOUT');
        return body();
      });
      expect(seen).toHaveLength(1);
      expect(seen[0]).toContain(`url = "https://mirrors.aliyun.com/pypi/${WHEEL}"`);
      expect(log).toHaveBeenCalledWith(expect.stringContaining('PyPI speed check'));
    });

    it('stays on PyPI when the mirror does not answer', async () => {
      const { seen } = await autoInstall(async (url) => {
        if (url.includes('mirrors.aliyun.com')) throw new Error('ECONNREFUSED');
        return body();
      });
      expect(seen).toEqual([SAMPLED]);
    });
  });

  it('retries once from the original URLs when the mirrored sync fails', async () => {
    const { bundle, project } = await lockedFixture();
    const { run, seen } = recordingRun(project, 1);
    const log = vi.fn();
    const pypiHost = vi.fn();
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'china',
      {
        log,
        pypiHost,
      },
    );
    expect(seen).toHaveLength(2);
    expect(seen[0]).toContain('mirrors.aliyun.com');
    expect(seen[1]).toBe(LOCK);
    expect(pypiHost).toHaveBeenLastCalledWith('files.pythonhosted.org', undefined);
    expect(log).toHaveBeenCalledWith(
      expect.stringContaining('retrying from files.pythonhosted.org'),
    );
    expect(await runtimeReady(bundle, project)).toBe(true);
  });

  it('restores the bundled lock when both attempts fail', async () => {
    const { bundle, project } = await lockedFixture();
    const { run, seen } = recordingRun(project, 2);
    await expect(
      installRuntime(bundle, project, 'uv', run, new AbortController().signal, undefined, 'china'),
    ).rejects.toThrow('code 2');
    expect(seen).toHaveLength(2);
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(LOCK);
  });

  it('treats a lock left on the mirror as the same dependency graph', async () => {
    const { bundle, project } = await lockedFixture();
    await installRuntime(
      bundle,
      project,
      'uv',
      recordingRun(project).run,
      new AbortController().signal,
      undefined,
      'global',
    );
    await writeFile(
      join(project, 'uv.lock'),
      LOCK.replace('https://files.pythonhosted.org/', 'https://mirrors.aliyun.com/pypi/'),
    );
    expect(await runtimeCompatible(bundle, project)).toBe(true);
    await writeFile(join(project, 'uv.lock'), LOCK.replace('sha256:e943', 'sha256:0000'));
    expect(await runtimeCompatible(bundle, project)).toBe(false);
  });
});

describe('multi-connection download of large locked wheels (#3411)', () => {
  const data = Buffer.alloc(PREFETCH_MIN_BYTES + 5, 7);
  const digest = createHash('sha256').update(data).digest('hex');
  const URL_ =
    'https://download-r2.pytorch.org/whl/cu128/torch-2.8.0%2Bcu128-cp311-cp311-win_amd64.whl';
  const LOCK = [
    '[[package]]',
    'name = "torch"',
    'version = "2.8.0+cu128"',
    'source = { registry = "https://download.pytorch.org/whl/cu128" }',
    'wheels = [',
    `    { url = "${URL_}", hash = "sha256:${digest}", upload-time = "2025-10-01T23:49:30Z" },`,
    ']',
    '',
  ].join('\n');
  const DRY_RUN = [
    'Using CPython 3.11.16 interpreter at: C:\\rt\\.python\\python.exe',
    'DEBUG Identified uncached distribution: torch==2.8.0+cu128',
  ].join('\n');

  function transportFor(fail: boolean): RangeTransport {
    return async (url, start, end) => {
      if (fail) throw new RangeUnsupportedError(url);
      return (async function* () {
        yield data.subarray(start, end + 1);
      })();
    };
  }

  async function install(fail = false) {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.mocked(httpsRangeTransport).mockReturnValue({
      transport: transportFor(fail),
      probeSize: async () => data.length,
      close: () => undefined,
    });
    const { bundle, project } = await fixture();
    await writeFile(join(bundle, 'uv.lock'), LOCK);
    const seen: string[] = [];
    const planning: Array<{ timeoutMs: number; quiet?: boolean } | undefined> = [];
    const run = vi.fn(
      async (
        _command: string,
        args: string[],
        _cwd: string,
        _env?: NodeJS.ProcessEnv,
        options?: { timeoutMs: number; quiet?: boolean },
      ) => {
        if (args[0] === '-v' && args.includes('--dry-run')) {
          planning.push(options);
          return DRY_RUN;
        }
        if (args[0] !== 'sync') return undefined;
        seen.push(await readFile(join(project, 'uv.lock'), 'utf8'));
        await interpreter(project);
        return undefined;
      },
    );
    const transfer = vi.fn();
    const log = vi.fn();
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
      { transfer, log },
    );
    return { bundle, project, seen, planning, transfer, log };
  }

  it('hands uv the verified local copy, then restores the lock and frees the space', async () => {
    const { bundle, project, seen, planning, transfer } = await install();
    expect(planning).toEqual([expect.objectContaining({ quiet: true })]);
    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatch(
      new RegExp(
        `url = "file://[^"]+/torch-2\\.8\\.0%2Bcu128-cp311-cp311-win_amd64\\.whl", hash = "sha256:${digest}"`,
      ),
    );
    expect(seen[0]).not.toContain(URL_);
    expect(transfer).toHaveBeenLastCalledWith(
      'torch',
      data.length,
      data.length,
      expect.any(String),
    );
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(LOCK);
    expect(existsSync(join(project, '..', '.wheel-prefetch'))).toBe(false);
    expect(await runtimeReady(bundle, project)).toBe(true);
  });

  it('leaves the wheel to uv when the fast download fails', async () => {
    const { seen, log } = await install(true);
    expect(seen).toEqual([LOCK]);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('uv will download it instead'));
  });

  it('lets uv download the wheel itself when it cannot use the local copy', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.mocked(httpsRangeTransport).mockReturnValue({
      transport: transportFor(false),
      probeSize: async () => data.length,
      close: () => undefined,
    });
    const { bundle, project } = await fixture();
    await writeFile(join(bundle, 'uv.lock'), LOCK);
    const seen: string[] = [];
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === '-v') return DRY_RUN;
      if (args[0] !== 'sync') return undefined;
      const lock = await readFile(join(project, 'uv.lock'), 'utf8');
      seen.push(lock);
      if (lock.includes('file://')) throw new Error('Runtime setup exited with code 2');
      await interpreter(project);
      return undefined;
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    expect(seen).toHaveLength(2);
    expect(seen[1]).toBe(LOCK);
    expect(await runtimeReady(bundle, project)).toBe(true);
  });

  it('fetches a smaller wheel itself once uv lost its connection', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    const small = Buffer.alloc(5 * 1024 ** 2, 3);
    vi.mocked(httpsRangeTransport).mockReturnValue({
      transport: async (_url, start, end) =>
        (async function* () {
          yield small.subarray(start, end + 1);
        })(),
      probeSize: async () => small.length,
      close: () => undefined,
    });
    const { bundle, project } = await fixture();
    const lock = LOCK.replace(digest, createHash('sha256').update(small).digest('hex'));
    await writeFile(join(bundle, 'uv.lock'), lock);
    const seen: string[] = [];
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === '-v') return DRY_RUN;
      if (args[0] !== 'sync') return undefined;
      const now = await readFile(join(project, 'uv.lock'), 'utf8');
      seen.push(now);
      // What uv 0.11 prints; it starts over and is cut at the same place again.
      if (!now.includes('file://'))
        throw Object.assign(new Error('Runtime setup exited with code 1'), {
          stderr:
            '  x Failed to download `torch==2.8.0+cu128`\n  |-> error decoding response body\n' +
            '  |-> error reading a body from connection\n  `-> end of file before message length reached',
        });
      await interpreter(project);
      return undefined;
    });
    await installRuntime(
      bundle,
      project,
      'uv',
      run,
      new AbortController().signal,
      undefined,
      'global',
    );
    expect(seen).toHaveLength(2);
    expect(seen[0]).toBe(lock);
    expect(seen[1]).toContain('url = "file://');
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(lock);
    expect(await runtimeReady(bundle, project)).toBe(true);
  }, 30_000);

  it('fetches the package uv lost before leaving any download to uv', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    const small = Buffer.alloc(5 * 1024 ** 2, 3);
    const smallUrl =
      'https://files.pythonhosted.org/packages/a8/db/253133d7/accelerate-1.14.0-py3-none-any.whl';
    const sizeOf = (url: string) => (url.includes('accelerate') ? small : data);
    vi.mocked(httpsRangeTransport).mockReturnValue({
      transport: async (url, start, end) =>
        (async function* () {
          yield sizeOf(url).subarray(start, end + 1);
        })(),
      probeSize: async (url) => sizeOf(url).length,
      close: () => undefined,
    });
    const { bundle, project } = await fixture();
    const lock = `${LOCK}[[package]]\nname = "accelerate"\nversion = "1.14.0"\nwheels = [{ url = "${smallUrl}", hash = "sha256:${createHash('sha256').update(small).digest('hex')}" }]\n`;
    await writeFile(join(bundle, 'uv.lock'), lock);
    const seen: string[] = [];
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === '-v')
        return `${DRY_RUN}\nDEBUG Identified uncached distribution: accelerate==1.14.0`;
      if (args[0] !== 'sync') return undefined;
      seen.push(await readFile(join(project, 'uv.lock'), 'utf8'));
      if (seen.at(-1)!.includes(smallUrl))
        throw Object.assign(new Error('Runtime setup exited with code 1'), {
          stderr: '  x Failed to download `accelerate==1.14.0`\n  |-> error decoding response body',
        });
      await interpreter(project);
      return undefined;
    });
    const log = vi.fn();
    const signal = new AbortController().signal;
    await installRuntime(bundle, project, 'uv', run, signal, undefined, 'global', { log });
    expect(seen).toHaveLength(2);
    expect(seen[1]!.match(/url = "file:/g)).toHaveLength(2);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('The connection dropped'));
    expect(log).not.toHaveBeenCalledWith(expect.stringContaining('letting uv download them'));
    expect(await readFile(join(project, 'uv.lock'), 'utf8')).toBe(lock);
  }, 30_000);

  it('leaves everything to uv when the prefetch itself breaks', async () => {
    forcePlatform('win32');
    vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
    vi.mocked(httpsRangeTransport).mockImplementation(() => {
      throw Object.assign(new Error('EPERM: operation not permitted'), { code: 'EPERM' });
    });
    const { bundle, project } = await fixture();
    await writeFile(join(bundle, 'uv.lock'), LOCK);
    const seen: string[] = [];
    const run = vi.fn(async (_command: string, args: string[]) => {
      if (args[0] === '-v') return DRY_RUN;
      if (args[0] !== 'sync') return undefined;
      seen.push(await readFile(join(project, 'uv.lock'), 'utf8'));
      await interpreter(project);
      return undefined;
    });
    const signal = new AbortController().signal;
    await installRuntime(bundle, project, 'uv', run, signal, undefined, 'global');
    expect(seen).toEqual([LOCK]);
  });

  it('can be turned off with OMNIVOICE_SETUP_CONNECTIONS=1', async () => {
    vi.stubEnv('OMNIVOICE_SETUP_CONNECTIONS', '1');
    const { seen, planning } = await install();
    expect(planning).toEqual([]);
    expect(seen).toEqual([LOCK]);
  });
});

describe('outdated Visual C++ runtime behind a native import crash (#3293)', () => {
  const crash = () =>
    Object.assign(new Error('Runtime setup exited with code 3221225477'), {
      code: 3221225477,
      stdout: 'VOICESTUDIO_IMPORT=fastapi\nVOICESTUDIO_IMPORT=sentencepiece\n',
    });
  const diagnosis = (version: string) =>
    `${NATIVE_DIAGNOSTIC_PREFIX}${JSON.stringify({
      missing_system_libraries: [],
      extension_present: true,
      msvcp140: { path: 'C:\\Windows\\System32\\MSVCP140.dll', version },
    })}\n`;
  function runner(version: string, failure: () => Error) {
    return vi.fn(async (_command: string, args: string[]) => {
      if (args[0] !== '-c') return undefined;
      if (args[1] === RUNTIME_IMPORT_PROBE) throw failure();
      if (args[1] === RUNTIME_NATIVE_DIAGNOSTIC_PROBE) return diagnosis(version);
      return undefined;
    });
  }

  it('compares MSVCP140 versions against the 14.40 floor', () => {
    expect(msvcp140Outdated('14.29.30133.0')).toBe(true);
    expect(msvcp140Outdated('14.36.32532.0')).toBe(true);
    expect(msvcp140Outdated('14.40.33810.0')).toBe(false);
    expect(msvcp140Outdated('14.44.35211.0')).toBe(false);
    expect(msvcp140Outdated(undefined)).toBe(false);
    expect(msvcp140Outdated('garbage')).toBe(false);
  });

  it('reads the loaded MSVCP140 from the diagnostic and tolerates its absence', () => {
    expect(parseNativeDiagnosis(diagnosis('14.29.30133.0'))?.msvcp140).toEqual({
      path: 'C:\\Windows\\System32\\MSVCP140.dll',
      version: '14.29.30133.0',
    });
    expect(
      parseNativeDiagnosis(
        `${NATIVE_DIAGNOSTIC_PREFIX}${JSON.stringify({ missing_system_libraries: [] })}`,
      )?.msvcp140,
    ).toBeNull();
    expect(RUNTIME_NATIVE_DIAGNOSTIC_PROBE).toContain('GetFileVersionInfoW');
  });

  it('explains an access violation on an outdated runtime instead of a bare exit code', async () => {
    const { bundle, project } = await fixture();
    const failure = installRuntime(
      bundle,
      project,
      'uv',
      runner('14.29.30133.0', crash),
      new AbortController().signal,
    );
    await expect(failure).rejects.toMatchObject({ code: OUTDATED_SYSTEM_LIBRARY_CODE });
    await expect(failure).rejects.toThrow(/"sentencepiece".*14\.29\.30133\.0.*Visual C\+\+/s);
    expect(await runtimeReady(bundle, project)).toBe(false);
  });

  it('names an outdated runtime behind torch WinError 1114 on c10.dll (#4230)', async () => {
    const { bundle, project } = await fixture();
    const failure = installRuntime(
      bundle,
      project,
      'uv',
      runner('14.23.27820.0', () =>
        Object.assign(new Error('Runtime setup exited with code 1'), {
          code: 1,
          stdout: 'VOICESTUDIO_IMPORT=fastapi\nVOICESTUDIO_IMPORT=faster_whisper\n',
          stderr:
            'OSError: [WinError 1114] A dynamic link library (DLL) initialization routine failed. Error loading "C:\\x\\torch\\lib\\c10.dll" or one of its dependencies.',
        }),
      ),
      new AbortController().signal,
    );
    await expect(failure).rejects.toMatchObject({ code: OUTDATED_SYSTEM_LIBRARY_CODE });
    await expect(failure).rejects.toThrow(/"faster_whisper".*14\.23\.27820\.0.*Visual C\+\+/s);
  });

  const dllInit =
    (dir = 'C:\\x') =>
    () =>
      Object.assign(new Error('Runtime setup exited with code 1'), {
        code: 1,
        stdout: 'VOICESTUDIO_IMPORT=fastapi\nVOICESTUDIO_IMPORT=faster_whisper\n',
        stderr: `OSError: [WinError 1114] A dynamic link library (DLL) initialization routine failed. Error loading "${dir}\\torch\\lib\\c10.dll" or one of its dependencies.`,
      });

  it('matches WinError 1114 even when the runtime path is very long (#4230)', async () => {
    const { bundle, project } = await fixture();
    await expect(
      installRuntime(
        bundle,
        project,
        'uv',
        runner('14.23.27820.0', dllInit(`D:\\${'a'.repeat(400)}`)),
        new AbortController().signal,
      ),
    ).rejects.toMatchObject({ code: OUTDATED_SYSTEM_LIBRARY_CODE });
  });

  it.each([
    ['a current runtime', '14.44.35211.0', /\(14\.44\.35211\.0\) looks current/],
    ['an unreadable runtime version', '', /version could not be read/],
  ])('does not blame the runtime for WinError 1114 with %s (#4230)', async (_n, version, text) => {
    const { bundle, project } = await fixture();
    const failure = installRuntime(
      bundle,
      project,
      'uv',
      runner(version, dllInit()),
      new AbortController().signal,
    );
    await expect(failure).rejects.toMatchObject({ code: 'TORCH_DLL_INIT_FAILED' });
    await expect(failure).rejects.toThrow(text);
    await expect(failure).rejects.toThrow(/not established/);
  });

  it('keeps the plain import failure when the runtime is current or the error is not a crash', async () => {
    const current = await fixture();
    await expect(
      installRuntime(
        current.bundle,
        current.project,
        'uv',
        runner('14.44.35211.0', crash),
        new AbortController().signal,
      ),
    ).rejects.toThrow('the import check stopped while importing "sentencepiece"');
    const notACrash = await fixture();
    await expect(
      installRuntime(
        notACrash.bundle,
        notACrash.project,
        'uv',
        runner('14.29.30133.0', () =>
          Object.assign(new Error("No module named 'sentencepiece'"), { code: 1, stdout: '' }),
        ),
        new AbortController().signal,
      ),
    ).rejects.not.toMatchObject({ code: OUTDATED_SYSTEM_LIBRARY_CODE });
  });
});

describe('retryTransientDownload (#3882)', () => {
  const gateway = Object.assign(new Error('Runtime setup exited with code 2'), {
    stderr:
      'Failed to download `en-core-web-sm`\n  Request failed after 5 retries in 30.6s\n  HTTP status server error (504 Gateway Timeout)',
  });
  const noWait = async () => {};
  const signal = () => new AbortController().signal;

  it('settles cancellation during backoff before its timer and starts no second sync', async () => {
    const { retryTransientDownload } = await import('./runtime-project');
    const controller = new AbortController();
    const reason = new Error('setup cancelled');
    const sync = vi.fn().mockRejectedValue(gateway);
    let settled = false;
    const work = retryTransientDownload(
      sync,
      controller.signal,
      () => queueMicrotask(() => controller.abort(reason)),
      [200],
    ).catch((error) => {
      settled = true;
      return error;
    });
    try {
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(settled).toBe(true);
      expect(await work).toBe(reason);
      expect(sync).toHaveBeenCalledTimes(1);
    } finally {
      controller.abort(reason);
      await work;
    }
  });

  it('does not start a sync when cancellation already won', async () => {
    const { retryTransientDownload } = await import('./runtime-project');
    const controller = new AbortController();
    controller.abort();
    const sync = vi.fn().mockResolvedValue(undefined);
    await expect(retryTransientDownload(sync, controller.signal)).rejects.toBe(
      controller.signal.reason,
    );
    expect(sync).not.toHaveBeenCalled();
  });

  it('repeats the sync after a 5xx and succeeds', async () => {
    const sync = vi.fn().mockRejectedValueOnce(gateway).mockResolvedValue(undefined);
    const { retryTransientDownload } = await import('./runtime-project');
    await retryTransientDownload(sync, signal(), undefined, [1, 1], noWait);
    expect(sync).toHaveBeenCalledTimes(2);
  });

  it('retries when uv times out reading a wheel body', async () => {
    const timeout = Object.assign(new Error('Runtime setup exited with code 1'), {
      stderr:
        'Failed to download distribution due to network timeout. Try increasing UV_HTTP_TIMEOUT (current value: 900s).',
    });
    const sync = vi.fn().mockRejectedValueOnce(timeout).mockResolvedValue(undefined);
    const { retryTransientDownload } = await import('./runtime-project');
    await retryTransientDownload(sync, signal(), undefined, [1], noWait);
    expect(sync).toHaveBeenCalledTimes(2);
  });

  it('explains a persistent server error and points to Retry', async () => {
    const sync = vi.fn().mockRejectedValue(gateway);
    const { retryTransientDownload } = await import('./runtime-project');
    const failure = await retryTransientDownload(sync, signal(), undefined, [1, 1], noWait).catch(
      (error: Error) => error,
    );
    expect((failure as Error).message).toMatch(/temporary error.*press Retry/s);
    expect(sync).toHaveBeenCalledTimes(3);
  });

  it('says the connection dropped, not that the server failed, for a cut transfer', async () => {
    const cut = Object.assign(new Error('Runtime setup exited with code 1'), {
      stderr: 'error decoding response body\n  end of file before message length reached',
    });
    const { retryTransientDownload } = await import('./runtime-project');
    const log = vi.fn();
    const failure = await retryTransientDownload(
      vi.fn().mockRejectedValue(cut),
      signal(),
      log,
      [1],
      noWait,
    ).catch((error: Error) => error);
    expect(log).toHaveBeenCalledWith(expect.stringMatching(/^The connection dropped/));
    expect((failure as Error).message).toMatch(/^The connection dropped.*press Retry/s);
  });

  it('does not treat a status-like number in a path as a server error', async () => {
    const { isTransientDownloadFailure } = await import('./runtime-project');
    expect(
      isTransientDownloadFailure(
        Object.assign(new Error('Permission denied'), {
          stderr: 'error: /home/u/504/.venv: denied',
        }),
      ),
    ).toBe(false);
    expect(isTransientDownloadFailure(gateway)).toBe(true);
  });

  it('keeps the original error code when giving up', async () => {
    const sync = vi
      .fn()
      .mockRejectedValue(
        Object.assign(new Error('Request failed: operation timed out'), { code: 'EACCES' }),
      );
    const { retryTransientDownload } = await import('./runtime-project');
    const failure = await retryTransientDownload(sync, signal(), undefined, [1], noWait).catch(
      (error: Error) => error,
    );
    expect(failure).toMatchObject({ code: 'EACCES' });
  });

  it('does not retry a lock timeout', async () => {
    const { isTransientDownloadFailure } = await import('./runtime-project');
    expect(isTransientDownloadFailure(new Error('lock timed out'))).toBe(false);
    // uv's own words when neither its list nor the computer trusts the issuer.
    expect(
      isTransientDownloadFailure(
        new Error(
          'error sending request for url (https://pypi.org/simple/six/)\n' +
            '  Caused by: client error (Connect)\n' +
            '  Caused by: invalid peer certificate: UnknownIssuer',
        ),
      ),
    ).toBe(false);
  });

  it('does not repeat a non-network failure', async () => {
    const sync = vi.fn().mockRejectedValue(new Error('No solution found'));
    const { retryTransientDownload } = await import('./runtime-project');
    const failure = await retryTransientDownload(sync, signal(), undefined, [1, 1], noWait).catch(
      (error: Error) => error,
    );
    expect((failure as Error).message).toBe('No solution found');
    expect(sync).toHaveBeenCalledTimes(1);
  });
});

describe('installManagedPython', () => {
  const stalled = Object.assign(
    new Error('Download timed out: no data for 120 s from github.com'),
    { code: 'DOWNLOAD_STALLED' },
  );
  const mirror =
    'https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download';

  it('retries a stalled GitHub download from the mirror and keeps the mirror for setup', async () => {
    const env: NodeJS.ProcessEnv = {};
    const seen: (string | undefined)[] = [];
    const log = vi.fn();
    const run = vi.fn(async (_c: string, _a: string[], _p: string, e?: NodeJS.ProcessEnv) => {
      seen.push(e?.UV_PYTHON_INSTALL_MIRROR);
      if (seen.length === 1) throw stalled;
    });
    await installManagedPython(
      'uv',
      ['python', 'install'],
      '/p',
      env,
      run,
      new AbortController().signal,
      true,
      log,
    );
    expect(seen).toEqual([undefined, mirror]);
    expect(env.UV_PYTHON_INSTALL_MIRROR).toBe(mirror);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('retrying from gh-proxy.com'));
  });

  it('falls back from the mirror to GitHub, and restores the source when both fail', async () => {
    const env: NodeJS.ProcessEnv = { UV_PYTHON_INSTALL_MIRROR: mirror };
    const seen: (string | undefined)[] = [];
    const run = vi.fn(async (_c: string, _a: string[], _p: string, e?: NodeJS.ProcessEnv) => {
      seen.push(e?.UV_PYTHON_INSTALL_MIRROR);
      throw stalled;
    });
    await expect(
      installManagedPython('uv', [], '/p', env, run, new AbortController().signal, true),
    ).rejects.toBe(stalled);
    expect(seen).toEqual([mirror, undefined]);
    expect(env.UV_PYTHON_INSTALL_MIRROR).toBe(mirror);
  });

  it('tries the resumable fetch before the second source only when the transfer was cut', async () => {
    const cut = Object.assign(new Error('Runtime setup exited with code 1'), {
      stderr: 'Caused by: error reading a body from connection',
    });
    const attempt = async (failure: Error, installed: boolean) => {
      const order: string[] = [];
      const run = vi.fn(async () => {
        order.push('uv');
        if (order.length === 1) throw failure;
      });
      const resume = async () => {
        order.push('parts');
        return installed;
      };
      const signal = new AbortController().signal;
      await installManagedPython('uv', [], '/p', {}, run, signal, true, () => {}, resume);
      return order;
    };
    expect(await attempt(cut, true)).toEqual(['uv', 'parts']);
    expect(await attempt(cut, false)).toEqual(['uv', 'parts', 'uv']);
    // Blocked, unresolvable or untrusted: the other server is the answer, as before.
    for (const stderr of [
      'error sending request for url (https://github.com/x)\ndns error',
      'invalid peer certificate: UnknownIssuer',
      'HTTP status client error (407 Proxy Authentication Required)',
    ])
      expect(await attempt(Object.assign(new Error('failed'), { stderr }), true)).toEqual([
        'uv',
        'uv',
      ]);
  });

  it('keeps a chosen region, a cancelled setup and a refused launch on the first attempt', async () => {
    const run = vi.fn(async () => {
      throw stalled;
    });
    await expect(
      installManagedPython('uv', [], '/p', {}, run, new AbortController().signal, false),
    ).rejects.toBe(stalled);
    const controller = new AbortController();
    controller.abort();
    await expect(
      installManagedPython('uv', [], '/p', {}, run, controller.signal, true),
    ).rejects.toBeDefined();
    const refused = vi.fn(async () => {
      throw Object.assign(new Error('spawn EPERM'), { code: 'EPERM', syscall: 'spawn' });
    });
    await expect(
      installManagedPython('uv', [], '/p', {}, refused, new AbortController().signal, true),
    ).rejects.toMatchObject({ code: 'EPERM' });
    expect(run).toHaveBeenCalledTimes(2);
    expect(refused).toHaveBeenCalledTimes(1);
  });
});

describe('Python archive fetched in parts', () => {
  const file = 'cpython-3.11.16+20260901-x86_64-pc-windows-msvc-install_only_stripped.tar.gz';
  const base = 'https://releases.astral.sh/github/python-build-standalone/releases/download';
  const listing = `warning: something\n${JSON.stringify([
    { implementation: 'pypy', variant: 'default', url: 'https://example.org/pypy.tar.gz' },
    {
      implementation: 'cpython',
      variant: 'default',
      url: `${base}/20260901/${encodeURIComponent(file)}`,
    },
  ])}\n`;
  const data = Buffer.alloc(3 * 1024 ** 2 + 7, 5);
  const lost = Object.assign(new Error('Runtime setup exited with code 1'), {
    stderr: 'error: Failed to install cpython\n  Caused by: Request failed after 5 retries in 9s',
  });

  async function install(refuse: false | string = false) {
    const asked: string[] = [];
    vi.mocked(httpsRangeTransport).mockReturnValue({
      transport: async (url, start, end) => {
        asked.push(url);
        return (async function* () {
          yield data.subarray(start, end + 1);
        })();
      },
      probeSize: async () => data.length,
      close: () => undefined,
    });
    const { bundle, project } = await fixture();
    const mirrors: (string | undefined)[] = [];
    let copy: Buffer | undefined;
    const run = vi.fn(async (_c: string, args: string[], _p: string, env?: NodeJS.ProcessEnv) => {
      if (args[0] === 'python' && args[1] === 'list') return listing;
      if (args[0] === 'python' && args[1] === 'install') {
        const mirror = env?.UV_PYTHON_INSTALL_MIRROR;
        mirrors.push(mirror);
        if (!mirror?.startsWith('file:')) throw lost;
        copy = await readFile(join(fileURLToPath(mirror), '20260901', file));
        if (refuse) throw new Error(refuse);
        return undefined;
      }
      if (args[0] === 'sync') await interpreter(project);
      return undefined;
    });
    const log = vi.fn();
    const signal = new AbortController().signal;
    await installRuntime(bundle, project, 'uv', run, signal, undefined, 'global', { log });
    return { project, mirrors, asked, log, copy };
  }

  it('offers uv the archive its own download kept losing', async () => {
    const { project, mirrors, asked, copy } = await install();
    expect(mirrors).toEqual([undefined, expect.stringMatching(/^file:\/\//)]);
    expect(copy?.equals(data)).toBe(true);
    // A chosen region names one source; nothing else is asked.
    expect(new Set(asked)).toEqual(new Set([`${base}/20260901/${encodeURIComponent(file)}`]));
    expect(existsSync(join(project, '..', '.tmp', 'python-archive'))).toBe(false);
  });

  it('asks the mirror the user set', async () => {
    vi.stubEnv('UV_PYTHON_INSTALL_MIRROR', 'https://mirror.example/python');
    const { asked } = await install();
    expect(new Set(asked)).toEqual(
      new Set([`https://mirror.example/python/20260901/${encodeURIComponent(file)}`]),
    );
  });

  describe('with a second server to fall back to', () => {
    async function auto(failure: Error | null, ranges = true, blocked = '') {
      // github.com answers the region probe; nothing else does.
      vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string) => {
          if (String(url) !== 'https://github.com') throw new Error('ECONNREFUSED');
          return new Response(null);
        }),
      );
      vi.mocked(httpsRangeTransport).mockReturnValue({
        transport: async (url, start, end) => {
          if (blocked && url.startsWith(blocked)) throw new RangeUnsupportedError(url);
          return (async function* () {
            yield data.subarray(start, end + 1);
          })();
        },
        probeSize: async () => (ranges ? data.length : 0),
        close: () => undefined,
      });
      const { bundle, project } = await fixture();
      const installs: string[] = [];
      let listed = 0;
      let after: string | undefined;
      const run = vi.fn(async (_c: string, args: string[], _p: string, env?: NodeJS.ProcessEnv) => {
        if (args[0] === 'python' && args[1] === 'list') {
          listed++;
          return listing;
        }
        if (args[0] === 'python' && args[1] === 'install') {
          const mirror = env?.UV_PYTHON_INSTALL_MIRROR;
          installs.push(!mirror ? 'github' : mirror.startsWith('file:') ? 'parts' : 'proxy');
          if (failure && !mirror?.startsWith('file:')) throw failure;
          return undefined;
        }
        if (args[0] === 'sync') {
          after = env?.UV_PYTHON_INSTALL_MIRROR;
          await interpreter(project);
        }
        return undefined;
      });
      const signal = new AbortController().signal;
      await installRuntime(bundle, project, 'uv', run, signal, undefined, 'auto');
      return { installs, listed, after };
    }
    const cut = Object.assign(new Error('Runtime setup exited with code 1'), {
      stderr:
        'Caused by: Request failed after 5 retries\n  Caused by: error decoding response body',
    });

    it('fetches in parts right after a cut download', async () => {
      const { installs, after } = await auto(cut);
      expect(installs).toEqual(['github', 'parts']);
      expect(after).toBeUndefined();
    });

    it('keeps the second server for later GitHub files when only it had the parts', async () => {
      const { installs, after } = await auto(cut, true, base);
      expect(installs).toEqual(['github', 'parts']);
      expect(after).toMatch(/^https:\/\/gh-proxy\.com\//);
    });

    it('goes on to the second server when the parts cannot be had', async () => {
      const { installs, listed } = await auto(cut, false);
      expect(installs).toEqual(['github', 'proxy']);
      // Once before the second server and once after both, as before.
      expect(listed).toBe(2);
    });

    it('asks nothing extra on a line that works', async () => {
      expect(await auto(null)).toMatchObject({ installs: ['github'], listed: 0 });
    });
  });

  it('leaves a broken version link to its own repair', async () => {
    const { log } = await install(
      'Missing expected target directory for Python minor version link at /rt/cpython-3.11.16',
    );
    expect(log).not.toHaveBeenCalledWith(expect.stringContaining('in parts either'));
  });

  it('drops a copy uv refuses and goes on as before', async () => {
    const { project, log } = await install('Hash mismatch');
    expect(log).toHaveBeenCalledWith(expect.stringContaining('Hash mismatch'));
    expect(log).toHaveBeenCalledWith(expect.stringContaining('Skipping the interpreter check'));
    expect(existsSync(join(project, '..', '.tmp', 'python-archive'))).toBe(false);
  });
});

describe('recoverMinorVersionLink (#4487)', () => {
  it('removes only stale minor-version links and returns the patch interpreter path', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'vs-minor-'));
    try {
      const patch = join(dir, 'cpython-3.11.16-linux-x86_64-none');
      await mkdir(join(patch, 'bin'), { recursive: true });
      await writeFile(join(patch, 'bin', 'python3'), '');
      const link = join(dir, 'cpython-3.11-linux-x86_64-none');
      await symlink(patch, link, 'dir');
      const error = new Error(
        `error: Missing expected target directory for Python minor version link at ${patch}\n`,
      );
      const log = vi.fn();
      const result = await recoverMinorVersionLink(error, dir, log);
      expect(result).toEqual({ python: join(patch, 'bin', 'python3') });
      expect(existsSync(link)).toBe(false);
      expect(existsSync(join(patch, 'bin', 'python3'))).toBe(true);
      expect(log).toHaveBeenCalledWith(expect.stringContaining('uv#19622'));
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it('ignores unrelated failures', async () => {
    expect(await recoverMinorVersionLink(new Error('network down'), '/nope')).toBeNull();
  });
});
