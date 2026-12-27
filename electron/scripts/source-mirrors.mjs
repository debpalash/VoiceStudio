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
/** uv's index: only asked for what builds the app, which is pinned here instead. */
const INDEX_HOST = 'pypi.org';
const INDEX_SAMPLE = 'https://pypi.org/simple/hatchling/';
const PYTHON_RELEASES = 'https://github.com/astral-sh/python-build-standalone/releases/download';

const SAMPLE_BYTES = 256 * 1024;
const SAMPLE_TIMEOUT_MS = 6_000;
const TOOL_TIMEOUT_MS = 60_000;
// mirrors.aliyun.com refuses requests without a User-Agent.
const HEADERS = { 'User-Agent': 'VoiceStudio-setup' };

/** The same file on a mirror, or null for a file no mirror carries. */
function onMirror(url) {
  if (url.startsWith(PYPI)) return PYPI_MIRROR + url.slice(PYPI.length);
  const torch = PYTORCH.exec(url);
  if (torch) return PYTORCH_MIRROR + torch[1];
  return GITHUB.test(url) ? GITHUB_PROXY + url : null;
}

/** *text* (uv.lock or pyproject.toml) with the files of *hosts* (a Set) on their mirrors. */
export function mirrorLock(text, hosts) {
  return text.replace(/(\burl = "|"[\w.-]+ @ )(https:\/\/[^"]+)/g, (all, prefix, url) => {
    const mirrored = hosts.has(new URL(url).host) && onMirror(url);
    return mirrored ? prefix + mirrored : all;
  });
}

/** 'yes' when the start of *url* arrives in time, 'slow' when only some of it does, else 'no'. */
async function answers(url, get) {
  let received = 0;
  try {
    const response = await get(url, {
      headers: { ...HEADERS, Range: `bytes=0-${SAMPLE_BYTES - 1}` },
      signal: AbortSignal.timeout(SAMPLE_TIMEOUT_MS),
    });
    if (!response.ok || !response.body) return 'no';
    const reader = response.body.getReader();
    while (received < SAMPLE_BYTES) {
      const { done, value } = await reader.read();
      if (done) return received ? 'yes' : 'no';
      received += value.byteLength;
    }
    await reader.cancel().catch(() => undefined);
    return 'yes';
  } catch {
    return received ? 'slow' : 'no';
  }
}

/**
 * Hosts to replace. One that sends nothing is replaced even by a slow mirror, as
 * it is no choice itself; a slow one only when its mirror is fast. Empty when no
 * mirror answers: then the internet itself is gone.
 */
export async function blockedHosts(lock, get = fetch) {
  const samples = new Map();
  for (const [, url, size] of lock.matchAll(/\burl = "([^"]+\.whl)"(?:[^}\n]*?\bsize = (\d+))?/g)) {
    const mirror = onMirror(url);
    if (!mirror || samples.has(new URL(url).host)) continue;
    if (size && Number(size) < SAMPLE_BYTES) continue;
    samples.set(new URL(url).host, [url, mirror]);
  }
  const [index, ...checked] = await Promise.all([
    answers(INDEX_SAMPLE, get),
    ...[...samples].map(async ([host, urls]) => {
      const [own, mirror] = await Promise.all(urls.map((url) => answers(url, get)));
      return { host, own, mirror };
    }),
  ]);
  if (!checked.some(({ mirror }) => mirror !== 'no')) return new Set();
  const blocked = checked
    .filter(({ own, mirror }) => own === 'no' || (own === 'slow' && mirror === 'yes'))
    .map(({ host }) => host);
  return new Set(index === 'no' ? [INDEX_HOST, ...blocked] : blocked);
}

/**
 * Download what builds the app itself and return the uv arguments that use only
 * that. uv takes build tools from the package index, without a hash; they run
 * during setup, so a mirror may only deliver the pinned files.
 */
async function buildToolArgs(folder, hosts, get) {
  const pins = JSON.parse(
    readFileSync(fileURLToPath(new URL('./build-tools.json', import.meta.url)), 'utf8'),
  );
  mkdirSync(folder, { recursive: true });
  await Promise.all(
    pins.map(async ({ path, sha256 }) => {
      const url = `${PYPI}${path}-py3-none-any.whl`;
      const response = await get(hosts.has(new URL(url).host) ? onMirror(url) : url, {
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
  if (/^(?:1|t|true|y|yes|on)$/i.test(env.UV_OFFLINE ?? '')) return false;
  const lock = readFileSync(resolve(root, 'uv.lock'), 'utf8');
  log('[setup] The install failed. Checking which download servers answer...');
  const hosts = await blockedHosts(lock, get);
  if (!hosts.size) return false;
  log(
    `[setup] No usable answer from ${[...hosts].join(', ')}. ` +
      'Trying the same files from a mirror (mirrors.aliyun.com, gh-proxy.com); ' +
      'each is checked against uv.lock. Finished downloads are kept.',
  );
  const copy = mkdtempSync(join(tmpdir(), 'voicestudio-setup-'));
  try {
    const project = readFileSync(resolve(root, 'pyproject.toml'), 'utf8');
    writeFileSync(join(copy, 'pyproject.toml'), mirrorLock(project, hosts));
    // The later steps run in the checkout and must find the Python it asks for.
    cpSync(resolve(root, '.python-version'), join(copy, '.python-version'));
    cpSync(resolve(root, 'vendor/wheels'), join(copy, 'vendor/wheels'), { recursive: true });
    writeFileSync(join(copy, 'uv.lock'), mirrorLock(lock, hosts));
    const venv = resolve(root, env.UV_PROJECT_ENVIRONMENT || '.venv');
    const mirrored = {
      // As in packaged setup: a slow connection is not a dead one.
      UV_HTTP_TIMEOUT: '60',
      UV_HTTP_CONNECT_TIMEOUT: '30',
      UV_HTTP_RETRIES: '5',
      ...env,
      UV_PROJECT_ENVIRONMENT: venv,
    };
    if (hosts.has('github.com') && !env.UV_PYTHON_INSTALL_MIRROR)
      mirrored.UV_PYTHON_INSTALL_MIRROR = GITHUB_PROXY + PYTHON_RELEASES;
    // `--locked` cannot go with the pinned tools, so ask first: a lock that no
    // longer fits pyproject.toml must fail here as it does without a mirror.
    const check = run('uv', ['lock', '--check', ...pythonArgs, '--project', copy], {
      cwd: root,
      env: mirrored,
      stdio: 'inherit',
    });
    if (check.error) throw check.error;
    if (check.status !== 0) {
      log('[setup] uv.lock does not fit pyproject.toml, or that could not be checked.');
      return false;
    }
    const tools = await buildToolArgs(join(copy, 'tools'), hosts, get);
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
