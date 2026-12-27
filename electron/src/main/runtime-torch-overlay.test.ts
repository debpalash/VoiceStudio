// @vitest-environment node
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdtemp, mkdir, readdir, rm, statfs, writeFile } from 'node:fs/promises';
import { createServer, get as httpGet, type IncomingMessage, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  CPU_TORCH_PINS,
  LEGACY_CUDA_PINS,
  LEGACY_CUDA_WHEELS,
  installRuntime,
  runtimePython,
  runtimeWheelPrefetchDir,
} from './runtime-project';
import { pytorchMirrorUrl } from './pypi-mirror';
import { torchOverlayDir } from './torch-overlay-prefetch';

// Every https request (index page and wheel) goes to the local fake server.
const server = vi.hoisted(() => ({ port: 0 }));
// The real one downloads from PyPI.
vi.mock('./build-tools', () => ({ pinnedBuildToolArgs: async () => ['--no-index'] }));

vi.mock('node:https', async (importOriginal) => ({
  ...(await importOriginal<typeof import('node:https')>()),
  get: (url: string, options: object, done: (response: IncomingMessage) => void) =>
    httpGet(
      url.replace('https://', `http://127.0.0.1:${server.port}/`),
      { ...options, agent: undefined },
      done,
    ),
}));
vi.mock('node:fs/promises', async (importOriginal) => ({
  ...(await importOriginal<typeof import('node:fs/promises')>()),
  statfs: vi.fn(async () => ({ bavail: 100 * 1024 ** 3, bsize: 1 })),
}));

const CHUNK = 8 * 1024 ** 2;
const WHEEL = Buffer.alloc(65 * 1024 ** 2, 7);
const SHA = createHash('sha256').update(WHEEL).digest('hex');
const NAME = 'torch-2.10.0+cpu-cp311-cp311-manylinux_2_28_x86_64.whl';

let http: Server;
let hash: string;
/** Start offsets of every ranged wheel request after the size probe. */
let starts: number[];
/** Cut the connection half way through a chunk while this says so. */
let drop: (start: number) => boolean | 'refuse';
let onChunk: () => void;
/** Every requested URL, and whether PyTorch's own servers refuse this network. */
let requested: string[];
let pytorchBlocked: boolean;
const roots: string[] = [];

beforeEach(async () => {
  hash = `#sha256=${SHA}`;
  starts = [];
  drop = () => false;
  onChunk = () => {};
  requested = [];
  pytorchBlocked = false;
  http = createServer((request, response) => {
    requested.push(request.url!);
    if (pytorchBlocked && /^\/[^/]*pytorch\.org\//.test(request.url!))
      return void request.socket.destroy();
    if (request.url!.endsWith('/whl/cpu/torch/')) {
      const href = `https://files.test/${encodeURIComponent(NAME)}${hash}`;
      response.end(`<a href="${href}">${NAME}</a>`);
      return;
    }
    const [, from, to] = /bytes=(\d+)-(\d+)/.exec(request.headers.range!)!;
    const start = Number(from);
    const body = WHEEL.subarray(start, Number(to) + 1);
    response.writeHead(206, {
      'Content-Range': `bytes ${from}-${to}/${WHEEL.length}`,
      'Content-Length': body.length,
    });
    if (body.length === 1) return void response.end(body);
    starts.push(start);
    onChunk();
    const dropped = drop(start);
    if (dropped === 'refuse') return void response.destroy();
    if (dropped)
      return void response.write(body.subarray(0, body.length / 2), () => response.destroy());
    response.end(body);
  });
  await new Promise<void>((resolve) => http.listen(0, '127.0.0.1', resolve));
  server.port = (http.address() as AddressInfo).port;
  vi.spyOn(process, 'platform', 'get').mockReturnValue('linux');
  vi.spyOn(process, 'arch', 'get').mockReturnValue('x64');
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true })),
  );
  vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
  vi.stubEnv('OMNIVOICE_SETUP_CONNECTIONS', '');
  vi.stubEnv('UV_OFFLINE', '');
});

afterEach(async () => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  http.closeAllConnections();
  await new Promise((resolve) => http.close(resolve));
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })));
});

async function setup(region: 'global' | 'auto' = 'global', lock = 'version = 1\n') {
  const root = await mkdtemp(join(tmpdir(), 'vs torch overlay-'));
  roots.push(root);
  const bundle = join(root, 'bundle');
  const project = join(root, 'runtime');
  for (const file of [
    'pyproject.toml',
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
    await mkdir(dirname(join(bundle, file)), { recursive: true });
    await writeFile(join(bundle, file), file);
  }
  await writeFile(join(bundle, 'uv.lock'), lock);
  /** Every real (not dry-run) `uv pip install`, with whether its local wheel existed. */
  const installs: Array<{ args: string[]; present: boolean }> = [];
  const uv = { failInstall: false, failProbe: '', installed: [] as string[] };
  const syncs: string[][] = [];
  let indexTries = 0;
  const run = vi.fn(async (_command: string, args: string[]) => {
    await mkdir(dirname(runtimePython(project)), { recursive: true });
    await writeFile(runtimePython(project), 'interpreter');
    await writeFile(
      join(project, '.venv', 'pyvenv.cfg'),
      'home = managed\nversion_info = 3.11.9\n',
    );
    if (args[0] === 'sync') {
      syncs.push(args);
      for (const name of uv.installed)
        await mkdir(
          join(project, '.venv', 'lib', 'python3.11', 'site-packages', `${name}.dist-info`),
          { recursive: true },
        );
    }
    if (uv.failProbe && args[0] === '-c' && args[1]!.includes(uv.failProbe) && installs.length)
      throw new Error('check failed');
    // uv cannot resolve anything while an index it was given is unreachable.
    if (pytorchBlocked && args.includes('--extra-index-url')) {
      indexTries += 1;
      throw new Error(
        'error sending request for url (https://download.pytorch.org/whl/cpu/torch/)',
      );
    }
    if (args[0] === '-v' && args[1] === 'pip')
      return 'DEBUG Identified uncached distribution: torch==2.10.0+cpu\n';
    if (args[0] === 'pip' && args[1] === 'install') {
      const local = args.find((arg) => arg.startsWith('file:'));
      installs.push({ args, present: !!local && existsSync(fileURLToPath(local)) });
      if (uv.failInstall) throw new Error('uv failed');
    }
    return undefined;
  });
  const log = vi.fn();
  const install = (signal = new AbortController().signal) =>
    installRuntime(bundle, project, 'uv', run, signal, undefined, region, { log });
  const logged = () => log.mock.calls.join('\n');
  const leftovers = () => readdir(torchOverlayDir(project)).catch(() => [] as string[]);
  return {
    project,
    install,
    installs,
    syncs,
    uv,
    logged,
    leftovers,
    indexTries: () => indexTries,
  };
}

/** A lock naming the CPU builds the way uv.lock does. */
const CPU_LOCK = CPU_TORCH_PINS.map((pin) => {
  const [name, version] = pin.split('==') as [string, string];
  const file = `${name}-${encodeURIComponent(version)}-cp311-cp311-manylinux_2_28_x86_64.whl`;
  return [
    '[[package]]',
    `name = "${name}"`,
    `version = "${version}"`,
    'wheels = [',
    `    { url = "https://download-r2.pytorch.org/whl/cpu/${file}", hash = "sha256:${SHA}" },`,
    ']',
  ].join('\n');
}).join('\n');

describe('PyTorch from the regional mirror', () => {
  const fromMirror = () => requested.filter((url) => url.startsWith('/mirrors.aliyun.com/'));

  it("installs without PyTorch's servers when the speed check finds them blocked", async () => {
    pytorchBlocked = true;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (String(url).includes('pytorch.org')) throw new Error('ECONNREFUSED');
        return new Response(new Uint8Array(256 * 1024), { status: 206 });
      }),
    );
    const host = await setup('auto', CPU_LOCK);
    await host.install();
    expect(host.logged()).toContain('PyTorch speed check: download-r2.pytorch.org no answer');
    expect(host.installs).toHaveLength(1);
    expect(host.installs[0]!.args).not.toContain('--extra-index-url');
    expect(host.installs[0]!.args.filter((arg) => arg.startsWith('file:'))).toHaveLength(3);
    // Nothing but the checked files: no index has a say in what is installed.
    expect(host.installs[0]!.args).toEqual(expect.arrayContaining(['--no-index', '--no-deps']));
    expect(host.indexTries()).toBe(0);
    expect(
      requested.every((url) => url.startsWith('/mirrors.aliyun.com/pytorch-wheels/cpu/')),
    ).toBe(true);
  }, 60_000);

  it('leaves the blocked index out when some PyTorch packages are installed already', async () => {
    pytorchBlocked = true;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (String(url).includes('pytorch.org')) throw new Error('ECONNREFUSED');
        return new Response(new Uint8Array(256 * 1024), { status: 206 });
      }),
    );
    const host = await setup('auto', CPU_LOCK);
    host.uv.installed = ['torchaudio-2.10.0+cpu', 'torchvision-0.25.0+cpu'];
    await host.install();
    expect(host.installs[0]!.args.filter((arg) => arg.startsWith('file:'))).toHaveLength(1);
    expect(host.indexTries()).toBe(0);
  }, 60_000);

  it('moves to the mirror when PyTorch stops answering after the check', async () => {
    pytorchBlocked = true;
    const host = await setup('auto', CPU_LOCK);
    await host.install();
    expect(fromMirror().length).toBeGreaterThan(0);
    expect(host.logged()).toContain('switching to mirrors.aliyun.com');
    const last = host.installs.at(-1)!;
    expect(last.args).not.toContain('--extra-index-url');
    expect(last.args.filter((arg) => arg.startsWith('file:'))).toHaveLength(3);
  }, 60_000);

  it('never leaves PyTorch when the user chose the global region', async () => {
    pytorchBlocked = true;
    const host = await setup('global', CPU_LOCK);
    await expect(host.install()).rejects.toThrow();
    expect(fromMirror()).toEqual([]);
  }, 60_000);

  it('knows each older-NVIDIA wheel by hash, for both systems', () => {
    for (const system of ['win_amd64', 'manylinux_2_28_x86_64'])
      expect(
        LEGACY_CUDA_WHEELS.filter((wheel) => wheel.filename.includes(system)).map(
          (wheel) => `${wheel.name}==${wheel.version}`,
        ),
      ).toEqual([...LEGACY_CUDA_PINS]);
    for (const wheel of LEGACY_CUDA_WHEELS) {
      expect(wheel.sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(pytorchMirrorUrl(wheel.url)).toBe(
        `https://mirrors.aliyun.com/pytorch-wheels/cu126/${encodeURIComponent(wheel.filename)}`,
      );
    }
  });
});

describe('resumable PyTorch overlay download', () => {
  it('resumes a dropped connection by Range and installs the verified file', async () => {
    let dropped = false;
    drop = (start) => start === CHUNK && !dropped && (dropped = true);
    const host = await setup();
    await host.install();
    // The second request asks only for what the first did not deliver.
    const asked = starts.filter((start) => start >= CHUNK && start < 2 * CHUNK);
    expect(asked).toHaveLength(2);
    expect(asked[0]).toBe(CHUNK);
    expect(asked[1]).toBeGreaterThan(CHUNK);
    expect(host.installs).toHaveLength(1);
    expect(host.installs[0]!.present).toBe(true);
    expect(host.installs[0]!.args).not.toContain(CPU_TORCH_PINS[0]);
    expect(host.installs[0]!.args).toContain(CPU_TORCH_PINS[1]);
    expect(await host.leftovers()).toEqual([]);
  }, 30_000);

  it('keeps what arrived for the next setup attempt', async () => {
    drop = (start) => (start > 8 * CHUNK ? 'refuse' : start === 8 * CHUNK);
    const host = await setup();
    host.uv.failInstall = true;
    await expect(host.install()).rejects.toThrow('uv failed');
    // The fallback was today's install, by name.
    expect(host.installs[0]!.args).toContain(CPU_TORCH_PINS[0]);
    drop = () => false;
    starts = [];
    host.uv.failInstall = false;
    await host.install();
    expect(starts).toHaveLength(1);
    expect(starts[0]).toBeGreaterThan(8 * CHUNK);
    expect(host.installs.at(-1)!.present).toBe(true);
  }, 30_000);

  it('rejects a file that does not match the index hash and lets uv download it', async () => {
    hash = `#sha256=${'0'.repeat(64)}`;
    const host = await setup();
    await host.install();
    expect(host.installs.map((i) => i.args.includes(CPU_TORCH_PINS[0]))).toEqual([true]);
    expect(host.logged()).toContain('does not match the hash pinned for it');
    expect(await host.leftovers()).toEqual([]);
  }, 30_000);

  it('leaves a wheel without a published hash to uv', async () => {
    hash = '';
    const host = await setup();
    await host.install();
    expect(starts).toEqual([]);
    expect(host.installs.map((i) => i.args.includes(CPU_TORCH_PINS[0]))).toEqual([true]);
    expect(host.logged()).toContain('No hashed torch wheel');
  });

  it('stops at once on Cancel without starting uv', async () => {
    const cancel = new AbortController();
    // Every connection hangs half way, so only Cancel can end the download.
    drop = () => false;
    onChunk = () => setTimeout(() => cancel.abort(new Error('cancelled')), 20);
    http.removeAllListeners('request');
    http.on('request', (request, response) => {
      if (request.url!.endsWith('/torch/'))
        return void response.end(`<a href="https://files.test/${NAME}#sha256=${SHA}">x</a>`);
      response.writeHead(206, { 'Content-Range': `bytes 0-0/${WHEEL.length}` });
      if (request.headers.range === 'bytes=0-0') return void response.end('x');
      onChunk();
    });
    const host = await setup();
    await expect(host.install(cancel.signal)).rejects.toThrow('cancelled');
    expect(host.installs).toEqual([]);
  });

  it('does not download an installed local wheel again on a later ROCm setup', async () => {
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    const host = await setup();
    await host.install();
    const info = join(
      host.project,
      '.venv/lib/python3.11/site-packages/torch-2.10.0+rocm7.1.dist-info',
    );
    await mkdir(info, { recursive: true });
    await writeFile(
      join(info, 'direct_url.json'),
      JSON.stringify({ url: 'file:///x/.tmp/torch-overlay-wheels/a/torch.whl' }),
    );
    await host.install();
    const flags = (args: string[]) => args.filter((_, i) => args[i - 1] === '--reinstall-package');
    expect(flags(host.installs[0]!.args)).toEqual(['torch', 'torchaudio', 'torchvision']);
    expect(flags(host.installs[1]!.args)).toEqual(['torchaudio', 'torchvision']);
  });

  it('keeps the installed PyTorch when only the check after it failed', async () => {
    const host = await setup();
    host.uv.failProbe = 'import';
    await expect(host.install()).rejects.toThrow();
    expect(host.installs).toHaveLength(1);
    expect(host.syncs.at(-1)).not.toContain('--inexact');
    host.uv.failProbe = '';
    await host.install();
    // An exact sync here would uninstall PyTorch and download it again.
    expect(host.syncs.at(-1)).toContain('--inexact');
    // Another build must still be removed.
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    await host.install();
    expect(host.syncs.at(-1)).not.toContain('--inexact');
  });

  it.each([false, true])(
    'replaces ordinary PyTorch after a failed ROCm check (previously verified: %s)',
    async (previouslyVerified) => {
      vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
      const host = await setup();
      if (previouslyVerified) await host.install();
      host.uv.failProbe = "getattr(torch.version, 'hip'";
      await expect(host.install()).rejects.toThrow('ROCm');
      host.uv.failProbe = '';
      await host.install();
      expect(host.syncs.at(-1)).not.toContain('--inexact');
    },
  );

  it('prefers the installed overlay over a stale verification after a switch', async () => {
    const host = await setup();
    await host.install();
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'rocm');
    host.uv.failProbe = 'import';
    await expect(host.install()).rejects.toThrow();
    vi.stubEnv('OMNIVOICE_TORCH_VARIANT', 'cpu');
    host.uv.failProbe = '';
    await host.install();
    expect(host.syncs.at(-1)).not.toContain('--inexact');
  });

  it('gives up saved downloads when they are what keeps a retry from starting', async () => {
    const { project, install, installs } = await setup();
    const saved = [torchOverlayDir(project), runtimeWheelPrefetchDir(project)];
    for (const dir of saved) {
      await mkdir(dir, { recursive: true });
      await writeFile(join(dir, 'torch.part'), 'saved');
    }
    const room = (gib: number) => ({ bavail: gib * 1024 ** 3, bsize: 1 }) as never;
    vi.mocked(statfs).mockImplementation(async () =>
      room(saved.some((dir) => existsSync(dir)) ? 1 : 100),
    );
    await install();
    expect(installs).toHaveLength(1);
    expect(saved.some((dir) => existsSync(dir))).toBe(false);
  });
});
