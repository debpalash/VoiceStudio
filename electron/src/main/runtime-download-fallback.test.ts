import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { afterEach, expect, it, vi } from 'vitest';
import { runtimeDownloadEnv, syncLockedWithMirror } from './runtime-project';
import {
  AUTO_PYPI_INDEX,
  AUTO_PYPI_MIRROR,
  PYPI_FILES_ORIGIN,
  PYTORCH_FILES_MIRROR,
  PYTORCH_FILES_ORIGIN,
} from './pypi-mirror';
import { failedDownloadSource } from './setup-downloads';

const roots: string[] = [];
afterEach(async () => {
  await Promise.all(roots.splice(0).map((p) => rm(p, { recursive: true, force: true })));
});

const artifact = '3e/38/hash/antlr4-python3-runtime-4.9.3.tar.gz';
const source = `[[package]]\nname = "antlr4-python3-runtime"\nversion = "4.9.3"\nsdist = { url = "${PYPI_FILES_ORIGIN}${artifact}", hash = "sha256:fixed" }\n`;
const dnsFailure = Object.assign(new Error('Runtime setup exited with code 1'), {
  stderr: `Failed to fetch:\n  \`${PYPI_FILES_ORIGIN}${artifact}\`\nerror sending request for url (${PYPI_FILES_ORIGIN}${artifact})\ndns error\nNo such host is known. (os error 11001)`,
});

it('Auto retries the actual failed PyPI source archive at the hash-pinned mirror', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const locks: string[] = [];
  const sync = vi.fn(async () => {
    locks.push(await readFile(join(root, 'uv.lock'), 'utf8'));
    if (locks.length === 1) throw dnsFailure;
  });
  await syncLockedWithMirror(root, null, sync, new AbortController().signal, {
    allowOriginMirrorFallback: true,
  });
  expect(locks).toHaveLength(2);
  expect(locks[0]).toBe(source);
  expect(locks[1]).toContain(`${AUTO_PYPI_MIRROR}${artifact}`);
  expect(locks[1]).toContain('sha256:fixed');
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(source);
});

it('Auto retries a PyTorch wheel at the mirror after PyTorch cannot be reached', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  const wheel = 'cu128/torch-2.10.0%2Bcu128-cp311-cp311-win_amd64.whl';
  const lock = `${source}[[package]]\nname = "torch"\nwheels = [{ url = "${PYTORCH_FILES_ORIGIN}${wheel}", hash = "sha256:torch" }]\n`;
  await writeFile(join(root, 'uv.lock'), lock);
  const failure = Object.assign(new Error('dns error'), {
    stderr: `error sending request for url (${PYTORCH_FILES_ORIGIN}${wheel})\ndns error`,
  });
  const locks: string[] = [];
  const pypiHost = vi.fn();
  const sync = vi.fn(async () => {
    locks.push(await readFile(join(root, 'uv.lock'), 'utf8'));
    if (locks.length === 1) throw failure;
  });
  // PyPI's mirror was chosen earlier; PyTorch's was not needed until now.
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    allowOriginMirrorFallback: true,
    pypiHost,
  });
  expect(locks).toHaveLength(2);
  // Only PyTorch moves; what was already on a mirror stays there.
  expect(locks[1]).toContain(`${AUTO_PYPI_MIRROR}${artifact}`);
  expect(locks[1]).toContain(`${PYTORCH_FILES_MIRROR}${wheel}", hash = "sha256:torch"`);
  expect(pypiHost).toHaveBeenLastCalledWith('mirrors.aliyun.com', 'mirrors.aliyun.com');
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(lock);

  // Tried first and failed: it is not tried again.
  const again = vi.fn().mockRejectedValue(failure);
  await expect(
    syncLockedWithMirror(root, null, again, new AbortController().signal, {
      allowOriginMirrorFallback: true,
      torchMirror: PYTORCH_FILES_MIRROR,
    }),
  ).rejects.toBe(failure);
  expect(again).toHaveBeenCalledTimes(2);
});

it('does not go back to a mirror that failed when the other server fails next', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  const wheel = 'cu128/torch-2.10.0%2Bcu128-cp311-cp311-win_amd64.whl';
  const lock = `${source}[[package]]\nname = "torch"\nwheels = [{ url = "${PYTORCH_FILES_ORIGIN}${wheel}", hash = "sha256:torch" }]\n`;
  await writeFile(join(root, 'uv.lock'), lock);
  const failing = (url: string) =>
    Object.assign(new Error('failed'), { stderr: `error sending request for url (${url})` });
  const seen: Array<{ lock: string; index?: string; args: readonly string[] }> = [];
  const sync = vi.fn(async (index: NodeJS.ProcessEnv, args: readonly string[]) => {
    seen.push({
      lock: await readFile(join(root, 'uv.lock'), 'utf8'),
      index: index.UV_DEFAULT_INDEX,
      args,
    });
    if (seen.length === 1) throw failing(`${AUTO_PYPI_MIRROR}${artifact}`);
    if (seen.length === 2) throw failing(`${PYTORCH_FILES_ORIGIN}${wheel}`);
  });
  vi.stubEnv('UV_INDEX_URL', '');
  vi.stubEnv('UV_DEFAULT_INDEX', '');
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    allowOriginMirrorFallback: true,
    buildTools: async () => ['--no-index', '--find-links', 'tools'],
  });
  vi.unstubAllEnvs();
  expect(seen).toHaveLength(3);
  // The mirror delivers files, but its index never decides what builds packages.
  expect(seen.map(({ index }) => index)).toEqual([undefined, undefined, undefined]);
  expect(seen.map(({ args }) => args.length)).toEqual([3, 0, 0]);
  expect(seen[2]!.lock).toContain(`${PYPI_FILES_ORIGIN}${artifact}`);
  expect(seen[2]!.lock).toContain(`${PYTORCH_FILES_MIRROR}${wheel}`);
});

it('takes the China region index back out when its mirror fails', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  vi.stubEnv('UV_DEFAULT_INDEX', '');
  vi.stubEnv('UV_INDEX_URL', '');
  const env = runtimeDownloadEnv('china');
  expect(env.UV_DEFAULT_INDEX).toBe(AUTO_PYPI_INDEX);
  const seen: Array<string | undefined> = [];
  await syncLockedWithMirror(
    root,
    AUTO_PYPI_MIRROR,
    async (index) => {
      seen.push({ ...env, ...index }.UV_DEFAULT_INDEX);
      if (seen.length === 1) throw new Error('mirror is down');
    },
    new AbortController().signal,
    { buildTools: async () => ['--no-index'] },
  );
  vi.unstubAllEnvs();
  expect(seen).toEqual([AUTO_PYPI_INDEX, undefined]);
});

it('builds with the pinned tools where only the index of PyPI is blocked', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  vi.stubEnv('UV_DEFAULT_INDEX', '');
  vi.stubEnv('UV_INDEX_URL', '');
  const stderr =
    'cause: Failed to fetch: https://pypi.org/simple/hatchling/\ncause: error sending request for url (https://pypi.org/simple/hatchling/)';
  const seen: Array<readonly string[]> = [];
  await syncLockedWithMirror(
    root,
    null,
    async (_index, args) => {
      seen.push(args);
      if (!args.length) throw Object.assign(new Error('failed'), { stderr });
    },
    new AbortController().signal,
    { allowOriginMirrorFallback: true, buildTools: async (mirror) => ['--no-index', `${mirror}`] },
  );
  vi.unstubAllEnvs();
  expect(seen).toEqual([[], ['--no-index', 'null']]);
});

it('never lets the China mirror choose build tools when the pinned ones fail', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  vi.stubEnv('UV_DEFAULT_INDEX', '');
  vi.stubEnv('UV_INDEX_URL', '');
  const env = runtimeDownloadEnv('china');
  const sync = vi.fn(async (_index: NodeJS.ProcessEnv, _args: readonly string[]) => undefined);
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    buildTools: async () => {
      throw new Error('hash mismatch');
    },
  });
  vi.unstubAllEnvs();
  const [index, args] = sync.mock.calls[0]!;
  expect({ ...env, ...index }.UV_DEFAULT_INDEX).toBeUndefined();
  expect(args).toEqual([]);
});

it('keeps an index the user chose', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  vi.stubEnv('UV_DEFAULT_INDEX', 'https://packages.example/simple');
  const sync = vi.fn(async (_index: NodeJS.ProcessEnv, _args: readonly string[]) => undefined);
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    buildTools: async () => ['--no-index'],
  });
  expect(sync).toHaveBeenCalledWith({}, []);
  // uv ignores this one where pyproject.toml names a default index.
  vi.stubEnv('UV_DEFAULT_INDEX', '');
  vi.stubEnv('UV_INDEX_URL', 'https://packages.example/simple');
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    buildTools: async () => ['--no-index'],
  });
  expect(sync).toHaveBeenLastCalledWith(
    { UV_DEFAULT_INDEX: 'https://packages.example/simple' },
    [],
  );
  vi.unstubAllEnvs();
});

it('keeps an explicit origin choice and restores its lock on failure', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const sync = vi.fn().mockRejectedValue(dnsFailure);
  await expect(syncLockedWithMirror(root, null, sync, new AbortController().signal)).rejects.toBe(
    dnsFailure,
  );
  expect(sync).toHaveBeenCalledTimes(1);
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(source);
});

it.each([
  [
    'lookalike host',
    Object.assign(new Error('dns error'), {
      stderr:
        'error sending request for url (https://files.pythonhosted.org.example/packages/a.tar.gz)\ndns error',
    }),
  ],
  [
    'authentication',
    Object.assign(new Error('HTTP 403 Forbidden'), {
      stderr: `Failed to fetch:\n\`${PYPI_FILES_ORIGIN}${artifact}\`\nRequest failed after 5 retries\nHTTP 403 Forbidden`,
    }),
  ],
  ['integrity failure', new Error('Hash mismatch for antlr4-python3-runtime')],
  [
    'certificate failure',
    Object.assign(new Error('error sending request'), {
      stderr: `error sending request for url (${PYPI_FILES_ORIGIN}${artifact})\ninvalid peer certificate: UnknownIssuer`,
    }),
  ],
])('does not select a mirror for %s', async (_label, error) => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const sync = vi.fn().mockRejectedValue(error);
  await expect(
    syncLockedWithMirror(root, null, sync, new AbortController().signal, {
      allowOriginMirrorFallback: true,
    }),
  ).rejects.toBe(error);
  expect(sync).toHaveBeenCalledTimes(1);
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(source);
});

it('restores the lock and stops after the fallback fails', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const mirrorError = new Error('mirror unavailable');
  const sync = vi.fn().mockRejectedValueOnce(dnsFailure).mockRejectedValueOnce(mirrorError);
  await expect(
    syncLockedWithMirror(root, null, sync, new AbortController().signal, {
      allowOriginMirrorFallback: true,
    }),
  ).rejects.toBe(mirrorError);
  expect(sync).toHaveBeenCalledTimes(2);
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(source);
});

it('fetches in parts once after a cut transfer, then still leaves it all to uv', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  const other = 'https://example.org/other.whl';
  const lock = `${source}wheels = [{ url = "${other}", hash = "sha256:other" }]\n`;
  await writeFile(join(root, 'uv.lock'), lock);
  const url = `${PYPI_FILES_ORIGIN}${artifact}`;
  const cut = Object.assign(new Error('Runtime setup exited with code 1'), {
    stderr: 'error decoding response body',
  });
  const locks: string[] = [];
  const sync = vi.fn(async () => {
    locks.push(await readFile(join(root, 'uv.lock'), 'utf8'));
    if (locks.length < 3) throw cut;
  });
  const resumeDownloads = vi.fn(async () => {
    // The plan reads the real addresses, not the local copies.
    expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(lock);
    return new Map([[url, 'file:///parts/antlr4']]);
  });
  const earlier = new Map([[other, 'file:///other.whl']]);
  await syncLockedWithMirror(
    root,
    null,
    sync,
    new AbortController().signal,
    { resumeDownloads },
    earlier,
  );
  expect(resumeDownloads).toHaveBeenCalledTimes(1);
  expect(locks).toHaveLength(3);
  expect(locks[1]).toContain('file:///parts/antlr4');
  expect(locks[2]).toBe(lock);

  // Nothing new to offer uv, or not a cut transfer: the plain pass comes next.
  for (const [failure, asked] of [
    [cut, 1],
    [new Error('failed to remove file: Access is denied'), 0],
  ] as const) {
    const again = vi.fn().mockRejectedValueOnce(failure).mockResolvedValue(undefined);
    const nothing = vi.fn(async () => new Map<string, string>());
    await syncLockedWithMirror(
      root,
      null,
      again,
      new AbortController().signal,
      { resumeDownloads: nothing },
      earlier,
    );
    expect(nothing).toHaveBeenCalledTimes(asked);
    expect(again).toHaveBeenCalledTimes(2);
  }
});

it('resumes a cut transfer from the mirror in use before it switches servers', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const url = `${PYPI_FILES_ORIGIN}${artifact}`;
  const cut = Object.assign(new Error('Runtime setup exited with code 1'), {
    stderr: 'error decoding response body',
  });
  const locks: string[] = [];
  const sync = vi.fn(async () => {
    locks.push(await readFile(join(root, 'uv.lock'), 'utf8'));
    if (locks.length < 3) throw cut;
  });
  const resumeDownloads = vi.fn(async () => new Map([[url, 'file:///parts/antlr4']]));
  await syncLockedWithMirror(root, AUTO_PYPI_MIRROR, sync, new AbortController().signal, {
    resumeDownloads,
  });
  expect(locks[0]).toContain(AUTO_PYPI_MIRROR);
  expect(locks[1]).toContain('file:///parts/antlr4');
  // Cut once more: the switch to the package's own server is still there.
  expect(resumeDownloads).toHaveBeenCalledTimes(1);
  expect(locks).toHaveLength(3);
  expect(locks[2]).not.toContain(AUTO_PYPI_MIRROR);
});

it('does not start the fallback after cancellation', async () => {
  const root = await mkdtemp(join(tmpdir(), 'voice-runtime-fallback-'));
  roots.push(root);
  await writeFile(join(root, 'uv.lock'), source);
  const controller = new AbortController();
  const sync = vi.fn(async () => {
    controller.abort();
    throw dnsFailure;
  });
  await expect(
    syncLockedWithMirror(root, null, sync, controller.signal, { allowOriginMirrorFallback: true }),
  ).rejects.toBe(dnsFailure);
  expect(sync).toHaveBeenCalledTimes(1);
  expect(await readFile(join(root, 'uv.lock'), 'utf8')).toBe(source);
});

it('records only the actual failed host and excludes URL credentials and tokens', () => {
  const data = failedDownloadSource(
    'Downloaded https://earlier.example/a.whl\n' +
      'error sending request for url (https://name:private@files.pythonhosted.org/packages/a.tar.gz?token=private)',
  );
  expect(data).toEqual({ host: 'files.pythonhosted.org', pypiArchive: true });
  expect(JSON.stringify(data)).not.toContain('private');
  expect(failedDownloadSource('Downloaded https://earlier.example/a.whl')).toBeNull();
});
