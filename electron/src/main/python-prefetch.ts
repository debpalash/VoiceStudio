/**
 * Resumable download of the Python archive `uv python install` fetches.
 *
 * uv starts that file (about 30 MB) over whenever its connection drops, so a
 * line that never holds long enough for the whole file could not finish setup.
 * Used only after uv's own downloads failed: the archive uv names is fetched
 * in byte ranges from the same servers and offered to uv as a local mirror.
 * uv knows the archive's hash and refuses a copy that does not match it.
 */

import { mkdir, readdir, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import type { RuntimeRunner } from './runtime-project';
import { downloadSegmented, httpsRangeTransport, prefetchConnections } from './wheel-prefetch';

/** Beside the runtime, so the next attempt goes on from what this one received. */
export function pythonArchiveDir(project: string): string {
  return join(project, '..', '.tmp', 'python-archive');
}

/** `<release>/<file name>` below the release folder, as uv's mirror option expects. */
const ARCHIVE_RE = /\/python-build-standalone\/releases\/download\/(\d+)\/([\w.%+-]+\.tar\.gz)$/;

/** The download uv would pick for `request`, from `uv python list` JSON (first match wins). */
export function pythonArchive(
  listing: string,
): { url: string; release: string; file: string } | null {
  let entries: Array<{ implementation?: unknown; variant?: unknown; url?: unknown }>;
  try {
    // The quiet runner mixes stderr in, so a warning may surround the JSON.
    entries = JSON.parse(listing.slice(listing.indexOf('['), listing.lastIndexOf(']') + 1));
  } catch {
    return null;
  }
  const entry = entries.find((e) => e.implementation === 'cpython' && e.variant === 'default');
  const found = ARCHIVE_RE.exec(String(entry?.url));
  if (!found) return null;
  return { url: String(entry!.url), release: found[1]!, file: decodeURIComponent(found[2]!) };
}

/** Fetch the archive; returns the `file://` mirror that holds it, or null when it cannot. */
export async function fetchPythonArchive(options: {
  uv: string;
  request: string;
  project: string;
  /** Mirror prefixes to use, in order; null stands for the address uv names. */
  sources: readonly (string | null)[];
  env: NodeJS.ProcessEnv;
  run: RuntimeRunner;
  signal: AbortSignal;
  log?: (line: string) => void;
  /** Told which of `sources` the archive came from, once it is complete. */
  onFetched?: (source: string | null) => void;
}): Promise<string | null> {
  const { project, env, signal, log = () => {} } = options;
  const connections = prefetchConnections();
  if (connections < 2) return null;
  const listing = await options.run(
    options.uv,
    ['python', 'list', '--only-downloads', '--output-format', 'json', options.request],
    project,
    env,
    { timeoutMs: 60_000, quiet: true },
  );
  const archive = pythonArchive(String(listing ?? ''));
  if (!archive) return null;
  const candidates = options.sources
    .map((source) => ({
      source,
      url: source
        ? `${source.replace(/\/+$/, '')}/${archive.release}/${encodeURIComponent(archive.file)}`
        : archive.url,
    }))
    .filter(({ url }) => url.startsWith('https://'));
  const urls = candidates.map(({ url }) => url);
  let used = candidates[0];
  const { transport, probeSize, close } = httpsRangeTransport(env);
  try {
    let size = 0;
    for (const url of urls) {
      size = await probeSize(url, AbortSignal.any([signal, AbortSignal.timeout(60_000)])).catch(
        () => 0,
      );
      signal.throwIfAborted();
      if (size) break;
    }
    if (!size) return null;
    const dir = pythonArchiveDir(project);
    const folder = join(dir, archive.release);
    await mkdir(folder, { recursive: true });
    for (const entry of await readdir(dir))
      if (entry !== archive.release) await rm(join(dir, entry), { recursive: true, force: true });
    log(`Fetching Python (${Math.round(size / 1024 ** 2)} MB) in resumable parts.`);
    await downloadSegmented(join(folder, archive.file), {
      urls,
      sha256: null,
      size,
      connections,
      chunkBytes: 1024 ** 2,
      transport,
      signal,
      resumeKey: archive.url,
      onSourceSwitch: (from, to) => {
        used = candidates.find(({ url }) => new URL(url).host === to) ?? used;
        log(`Python is blocked or too slow from ${from}; switching to ${to}.`);
      },
    });
    if (used) options.onFetched?.(used.source);
    return pathToFileURL(dir).href;
  } finally {
    close();
  }
}
