import { createHash } from 'node:crypto';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * A second way to the packages of a source install (`bun run setup:api`).
 *
 * uv downloads the exact URLs in uv.lock, so where one of these servers is
 * blocked setup could only fail. Packaged setup already goes on from mirrors
 * with the same files (src/main/pypi-mirror.ts, runtime-project.ts); this is the
 * same for a checkout, and `source-mirrors.test.ts` keeps both alike. Hashes stay
 * those of uv.lock, which is never changed.
 */
const PYPI = 'https://files.pythonhosted.org/packages/';
const PYPI_MIRROR = 'https://mirrors.aliyun.com/pypi/packages/';
const PYTORCH = /^https:\/\/download(?:-r2)?\.pytorch\.org\/whl\/((?:cpu|cu\d+)\/[^/]+\.whl)$/;
const PYTORCH_MIRROR = 'https://mirrors.aliyun.com/pytorch-wheels/';
const GITHUB = /^https:\/\/github\.com\/[^/]+\/[^/]+\/releases\/download\//;
const GITHUB_PROXY = 'https://gh-proxy.com/';
const PYTHON_RELEASES = 'https://github.com/astral-sh/python-build-standalone/releases/download';

const SAMPLE_BYTES = 256 * 1024;
const SAMPLE_TIMEOUT_MS = 6_000;
const TOOL_TIMEOUT_MS = 60_000;
// mirrors.aliyun.com refuses requests without a User-Agent.
const HEADERS = { 'User-Agent': 'VoiceStudio-setup' };

/** Which server family a locked URL belongs to, and the same file on its mirror. */
function onMirror(url) {
  if (url.startsWith(PYPI)) return ['pypi', PYPI_MIRROR + url.slice(PYPI.length)];
  const torch = PYTORCH.exec(url);
  if (torch) return ['pytorch', PYTORCH_MIRROR + torch[1]];
  if (GITHUB.test(url)) return ['github', GITHUB_PROXY + url];
  return null;
}

/** *lock* with the files of *families* (a Set) on their mirrors. */
export function mirrorLock(lock, families) {
  return lock.replace(/(\burl = ")(https:\/\/[^"]+)/g, (all, prefix, url) => {
    const mirrored = onMirror(url);
    return mirrored && families.has(mirrored[0]) ? prefix + mirrored[1] : all;
  });
}

/** Whether the start of *url* arrives in time. */
async function answers(url, get) {
  try {
    const response = await get(url, {
      headers: { ...HEADERS, Range: `bytes=0-${SAMPLE_BYTES - 1}` },
      signal: AbortSignal.timeout(SAMPLE_TIMEOUT_MS),
    });
    if (!response.ok || !response.body) return false;
    const reader = response.body.getReader();
    let received = 0;
    while (received < SAMPLE_BYTES) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
    }
    await reader.cancel().catch(() => undefined);
    return received >= SAMPLE_BYTES;
  } catch {
    return false;
  }
}

/**
 * Server families that do not answer. Empty when no mirror answers either: then
 * the internet itself is gone. A mirror that is only slow is still used, as its
 * file's own server is no choice.
 */
export async function blockedFamilies(lock, get = fetch) {
  const samples = new Map();
  for (const [, url, size] of lock.matchAll(/\burl = "([^"]+\.whl)"(?:[^}\n]*?\bsize = (\d+))?/g)) {
    const mirrored = onMirror(url);
    if (!mirrored || samples.has(mirrored[0])) continue;
    if (size && Number(size) < SAMPLE_BYTES) continue;
    samples.set(mirrored[0], [url, mirrored[1]]);
  }
  const checked = await Promise.all(
    [...samples].map(async ([family, urls]) => {
      const [own, mirror] = await Promise.all(urls.map((url) => answers(url, get)));
      return { family, own, mirror };
    }),
  );
  if (!checked.some(({ mirror }) => mirror)) return new Set();
  return new Set(checked.filter(({ own }) => !own).map(({ family }) => family));
}

/**
 * Download what builds the app itself and return the uv arguments that use only
 * that. uv takes build tools from the package index, without a hash; they run
 * during setup, so a mirror may only deliver the pinned files.
 */
async function buildToolArgs(folder, families, get) {
  const pins = JSON.parse(
    readFileSync(fileURLToPath(new URL('./build-tools.json', import.meta.url)), 'utf8'),
  );
  mkdirSync(folder, { recursive: true });
  await Promise.all(
    pins.map(async ({ path, sha256 }) => {
      const url = `${PYPI}${path}-py3-none-any.whl`;
      const response = await get(families.has('pypi') ? onMirror(url)[1] : url, {
        headers: HEADERS,
        signal: AbortSignal.timeout(TOOL_TIMEOUT_MS),
      });
      const body = Buffer.from(await response.arrayBuffer());
      const name = url.split('/').pop();
      if (!response.ok || createHash('sha256').update(body).digest('hex') !== sha256)
        throw new Error(`${name} could not be downloaded or is not the pinned file`);
      writeFileSync(join(folder, name), body);
    }),
  );
  return ['--no-index', '--find-links', folder];
}

/**
 * After a failed `uv sync`: fetch the locked packages from the mirrors of the
 * servers that do not answer. True when the environment is complete.
 *
 * The packages go in from a copy of the project whose lock names the mirrors; the
 * app itself is then installed from the checkout, so uv.lock stays as it is.
 */
export async function syncFromMirrors({
  root,
  syncArgs,
  pythonArgs = [],
  env,
  run,
  log,
  get = fetch,
}) {
  if (env.UV_OFFLINE) return false;
  const lock = readFileSync(resolve(root, 'uv.lock'), 'utf8');
  log('[setup] The install failed. Checking which download servers answer...');
  const families = await blockedFamilies(lock, get);
  if (!families.size) return false;
  const names = { pypi: 'PyPI', pytorch: 'PyTorch', github: 'GitHub' };
  log(
    `[setup] No answer from ${[...families].map((family) => names[family]).join(', ')}. ` +
      'Trying the same files from a mirror (mirrors.aliyun.com, gh-proxy.com); ' +
      'each is checked against uv.lock. Finished downloads are kept.',
  );
  const copy = mkdtempSync(join(tmpdir(), 'voicestudio-setup-'));
  try {
    cpSync(resolve(root, 'pyproject.toml'), join(copy, 'pyproject.toml'));
    cpSync(resolve(root, 'vendor/wheels'), join(copy, 'vendor/wheels'), { recursive: true });
    writeFileSync(join(copy, 'uv.lock'), mirrorLock(lock, families));
    const venv = resolve(root, env.UV_PROJECT_ENVIRONMENT || '.venv');
    const mirrored = {
      // As in packaged setup: a slow connection is not a dead one.
      UV_HTTP_TIMEOUT: '60',
      UV_HTTP_CONNECT_TIMEOUT: '30',
      UV_HTTP_RETRIES: '5',
      ...env,
      UV_PROJECT_ENVIRONMENT: venv,
    };
    if (families.has('github') && !env.UV_PYTHON_INSTALL_MIRROR)
      mirrored.UV_PYTHON_INSTALL_MIRROR = GITHUB_PROXY + PYTHON_RELEASES;
    const tools = await buildToolArgs(join(copy, 'tools'), families, get);
    for (const args of [
      [
        'sync',
        '--frozen',
        '--no-install-project',
        ...syncArgs,
        ...pythonArgs,
        ...tools,
        '--project',
        copy,
      ],
      ['pip', 'install', '--no-deps', ...tools, '--python', venv, '--editable', root],
    ]) {
      const result = run('uv', args, { cwd: root, env: mirrored, stdio: 'inherit' });
      if (result.error) throw result.error;
      if (result.status !== 0) return false;
    }
    return true;
  } catch (error) {
    log(`[setup] The mirrors did not help: ${error.message}`);
    return false;
  } finally {
    rmSync(copy, { recursive: true, force: true, maxRetries: 3 });
  }
}
