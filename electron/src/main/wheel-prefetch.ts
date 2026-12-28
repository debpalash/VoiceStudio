/**
 * Multi-connection download of the largest locked wheels (#3411, #3444).
 *
 * `uv sync --frozen` downloads each artifact over a single HTTP connection.
 * Networks and CDNs that cap the rate of each connection (common behind ISP
 * shaping, VPNs and on long international routes) make a speed test, which
 * opens many connections, look fast while setup crawls at about 1 MB/s. On
 * Windows the CUDA `torch` wheel is one ~3 GB file, so that one connection
 * sets the total time; uv's file-level parallelism cannot help it.
 *
 * Before the sync, the wheels uv would actually download (it says which ones
 * in `--dry-run -v` output, cache hits excluded) that are large enough to
 * matter are fetched here in byte ranges over several connections, verified
 * against the sha256 pinned in uv.lock, and handed to uv through `file://`
 * URLs in the staged lock. uv still checks every file against the lock.
 *
 * Every step is an optimisation: a server without range support, an
 * unexpected dry-run format or any download error falls back to uv's own
 * download of that wheel. Unfinished downloads are kept beside the runtime
 * and resumed by the next attempt; Cancel and Retry no longer start a 3 GB
 * wheel from zero. The URLs come from uv.lock or the regional mirror of the
 * same file: chosen by the user, by the Auto speed check, or, in Auto, because
 * the first source is blocked or too slow.
 */

import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import type { FileHandle } from 'node:fs/promises';
import { mkdir, open, readFile, readdir, rm, stat, statfs, writeFile } from 'node:fs/promises';
import { get as httpsGet } from 'node:https';
import type { IncomingMessage } from 'node:http';
import { join } from 'node:path';
import { getCACertificates } from 'node:tls';
import { pathToFileURL } from 'node:url';
import { ProxyAgent } from 'proxy-agent';
import { setupProxyForUrl } from './runtime-download';
import { PYPI_FILES_ORIGIN, pytorchMirrorUrl } from './pypi-mirror';
import { FILE_RENAME, renameWithRetry } from './rename-retry';

/** Wheels smaller than this gain little from extra connections; uv fetches them. */
export const PREFETCH_MIN_BYTES = 64 * 1024 ** 2;
/** The limit once uv lost a download: it starts a cut file over, the prefetch goes on. */
export const PREFETCH_RETRY_MIN_BYTES = 1024 ** 2;
export const PREFETCH_CHUNK_BYTES = 8 * 1024 ** 2;
export const DEFAULT_PREFETCH_CONNECTIONS = 8;
const MAX_PREFETCH_CONNECTIONS = 16;
const CHUNK_ATTEMPTS = 4;
const IDLE_TIMEOUT_MS = 30_000;
/**
 * No byte on any connection for this long fails the wheel. Socket timeouts
 * cannot see a proxy tunnel, DNS lookup or agent queue that never answers,
 * which left a 0 KB download looping forever (#4476).
 */
export const PREFETCH_STALL_MS = 60_000;

/**
 * A source that delivers less than this, sustained over
 * {@link PREFETCH_SLOW_WINDOW_MS}, is abandoned for the next candidate URL
 * (mirror <-> origin). The zero-byte stall guard cannot see a link that
 * trickles a few bytes at a time, which left a ~3 GB wheel crawling for an
 * hour (#4712).
 */
export const PREFETCH_MIN_BYTES_PER_SECOND = 50 * 1024;
export const PREFETCH_SLOW_WINDOW_MS = 60_000;
/**
 * Once every source proved slow, the line itself is slow. Giving up below the
 * limit above then only hands the file to uv, which starts over and cannot
 * resume, so the fastest source continues unless it is slower than this.
 */
export const PREFETCH_SLOWEST_BYTES_PER_SECOND = 4 * 1024;
/** How often unfinished ranges are recorded; a crash loses no more. */
const STATE_INTERVAL_MS = 2_000;

/** Raised when a download receives no bytes for the stall window. */
export class DownloadStalledError extends Error {
  constructor(host: string, seconds: number, message = `No data from ${host} for ${seconds} s`) {
    super(message);
  }
}

/**
 * Raised when the last candidate source stays below the throughput floor: a
 * trickle resets the idle timer, so without it a crawling link would hold
 * setup for hours instead of handing the wheel to uv (#4712).
 */
export class DownloadTooSlowError extends DownloadStalledError {
  constructor(host: string, seconds: number, minBytesPerSecond: number) {
    super(
      host,
      seconds,
      `${host} delivered under ${Math.round(minBytesPerSecond / 1024)} KB/s for ${seconds} s`,
    );
  }
}
const PROGRESS_INTERVAL_MS = 500;

/** Connections per wheel from `OMNIVOICE_SETUP_CONNECTIONS`; 0 or 1 turns the prefetch off. */
export function prefetchConnections(value = process.env.OMNIVOICE_SETUP_CONNECTIONS): number {
  if (value === undefined || value.trim() === '') return DEFAULT_PREFETCH_CONNECTIONS;
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed) || parsed < 0) return DEFAULT_PREFETCH_CONNECTIONS;
  return Math.min(parsed, MAX_PREFETCH_CONNECTIONS);
}

export interface LockedWheel {
  name: string;
  version: string;
  url: string;
  filename: string;
  sha256: string;
  /** Bytes, or 0 when the lock does not say (PyTorch's index publishes no sizes). */
  size: number;
}

export interface WheelHost {
  platform: NodeJS.Platform;
  arch: string;
  /** CPython minor version, e.g. 11 for 3.11. */
  pythonMinor: number;
  /** The macOS version, e.g. 15.5, where it is known. */
  macVersion?: string;
}

/** This Mac's version, or undefined elsewhere and outside Electron. */
export function hostMacVersion(): string | undefined {
  return process.platform === 'darwin' ? process.getSystemVersion?.() : undefined;
}

function normalizeName(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[-_.]+/g, '-');
}

/** Every wheel artifact in a uv.lock, with the name and version of its package. */
export function lockedWheels(lockText: string): LockedWheel[] {
  const wheels: LockedWheel[] = [];
  for (const block of lockText.split(/^\[\[package\]\]\s*$/m).slice(1)) {
    const name = /^name = "([^"]+)"$/m.exec(block)?.[1];
    const version = /^version = "([^"]+)"$/m.exec(block)?.[1];
    if (!name || !version) continue;
    for (const match of block.matchAll(
      /\{ url = "([^"]+\.whl)", hash = "sha256:([0-9a-f]{64})"(?:, size = (\d+))?/g,
    )) {
      const url = match[1]!;
      let filename: string;
      try {
        filename = decodeURIComponent(new URL(url).pathname.split('/').at(-1) ?? '');
      } catch {
        continue;
      }
      wheels.push({ name, version, url, filename, sha256: match[2]!, size: Number(match[3] ?? 0) });
    }
  }
  return wheels;
}

/** The interpreter and the uncached distributions a `uv -v sync --dry-run` reported. */
export function parseDryRun(output: string): {
  pythonMinor: number | null;
  uncached: Array<{ name: string; version: string }>;
} {
  const python = /Using CPython 3\.(\d+)/.exec(output);
  const uncached = [
    ...output.matchAll(/Identified uncached distribution: ([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)/g),
  ].map((match) => ({ name: match[1]!, version: match[2]! }));
  return { pythonMinor: python ? Number(python[1]) : null, uncached };
}

function platformTagMatches(tag: string, host: WheelHost): boolean {
  if (tag === 'any') return true;
  if (host.platform === 'win32') return tag === 'win_amd64';
  if (host.platform === 'linux') {
    const machine = host.arch === 'arm64' ? 'aarch64' : host.arch === 'x64' ? 'x86_64' : null;
    if (!machine) return false;
    return new RegExp(`^(manylinux(_\\d+_\\d+|1|2010|2014)|linux)_${machine}$`).test(tag);
  }
  if (host.platform === 'darwin') {
    return host.arch === 'arm64' && /^macosx_\d+_\d+_(arm64|universal2)$/.test(tag);
  }
  return false;
}

/**
 * Whether a wheel filename installs on this host. Only the common tag shapes
 * are recognised; anything else counts as "not this host", which leaves that
 * wheel to uv.
 */
export function wheelMatchesHost(filename: string, host: WheelHost): boolean {
  const parts = filename.replace(/\.whl$/, '').split('-');
  if (parts.length < 5) return false;
  const [pythonTags, abiTags, platformTags] = parts.slice(-3).map((part) => part.split('.'));
  const cp = `cp3${host.pythonMinor}`;
  const abiOk = abiTags!.some((abi) => abi === 'none' || abi === 'abi3' || abi === cp);
  const pythonOk = pythonTags!.some((tag) => {
    if (tag === cp || tag === 'py3' || tag === `py3${host.pythonMinor}`) return true;
    const stable = /^cp3(\d+)$/.exec(tag);
    return Boolean(stable && abiTags!.includes('abi3') && Number(stable[1]) <= host.pythonMinor);
  });
  return abiOk && pythonOk && platformTags!.some((tag) => platformTagMatches(tag, host));
}

/** How well a wheel's Python and ABI tags fit, best first, in uv's order. */
function pythonFit(filename: string, pythonMinor: number): number {
  const [pythonTags, abiTags] = filename
    .replace(/\.whl$/, '')
    .split('-')
    .slice(-3)
    .map((part) => part.split('.'));
  const cp = `cp3${pythonMinor}`;
  if (pythonTags!.includes(cp)) {
    if (abiTags!.includes(cp)) return 1000;
    return abiTags!.includes('abi3') ? 999 : 998;
  }
  const stable = pythonTags!
    .map((tag) => Number(/^cp3(\d+)$/.exec(tag)?.[1] ?? 0))
    .filter((minor) => minor <= pythonMinor);
  if (abiTags!.includes('abi3') && Math.max(...stable) > 0) return 100 + Math.max(...stable);
  return pythonTags!.includes(`py3${pythonMinor}`) ? 2 : 1;
}

/** The newest macOS level of a wheel this Mac runs (arm64 before universal2), or null. */
function macFit(filename: string, macVersion: string): number | null {
  const [hostMajor = 0, hostMinor = 0] = macVersion.split('.').map(Number);
  const fits = filename
    .replace(/\.whl$/, '')
    .split('-')
    .at(-1)!
    .split('.')
    .map((tag) => /^macosx_(\d+)_(\d+)_(arm64|universal2)$/.exec(tag))
    .filter((match) => match !== null)
    .map((match) => ({
      major: Number(match[1]),
      minor: Number(match[2]),
      arm: match[3] === 'arm64',
    }))
    .filter(({ major, minor }) => major < hostMajor || (major === hostMajor && minor <= hostMinor))
    .map(({ major, minor, arm }) => major * 1000 + minor * 2 + (arm ? 1 : 0));
  return fits.length ? Math.max(...fits) : null;
}

/** The optional build number of a wheel (`torch-2.10.0-2-cp311-…`); none sorts first. */
function buildNumber(filename: string): number {
  const parts = filename.replace(/\.whl$/, '').split('-');
  return parts.length === 6 ? Number.parseInt(parts[2]!, 10) : -1;
}

/**
 * The wheel uv installs out of several that fit this host: the closest Python
 * tag, then the newest macOS level, then the highest build number. Null where
 * that cannot be told (two manylinux levels depend on the C library).
 */
export function chooseWheel(
  candidates: readonly LockedWheel[],
  host: WheelHost,
): LockedWheel | null {
  const platform = (wheel: LockedWheel) =>
    wheel.filename
      .replace(/\.whl$/, '')
      .split('-')
      .at(-1)!;
  const best = <T extends LockedWheel>(wheels: T[], rank: (wheel: T) => number) => {
    const top = Math.max(...wheels.map(rank));
    return wheels.filter((wheel) => rank(wheel) === top);
  };
  let left = [...candidates];
  const { macVersion } = host;
  const byLevel = host.platform === 'darwin' && macVersion !== undefined;
  // `any` wheels carry no macOS level and always run.
  const level = (wheel: LockedWheel) =>
    platform(wheel) === 'any' ? 0 : (macFit(wheel.filename, macVersion!) ?? -1);
  if (byLevel) left = left.filter((wheel) => level(wheel) >= 0);
  // Before ranking: the best Python tag may be on a level this computer cannot run.
  else if (new Set(left.map(platform)).size > 1) return null;
  if (!left.length) return null;
  left = best(left, (wheel) => pythonFit(wheel.filename, host.pythonMinor));
  if (byLevel) left = best(left, level);
  if (new Set(left.map(platform)).size > 1) return null;
  left = best(left, (wheel) => buildNumber(wheel.filename));
  return left.length === 1 ? left[0]! : null;
}

/**
 * The large wheels uv is about to download, each the file uv itself would
 * choose. A distribution whose choice cannot be told is left to uv: a wrong
 * guess would download the same package twice.
 */
export function planWheelPrefetch(
  lockText: string,
  dryRunOutput: string,
  host: Omit<WheelHost, 'pythonMinor'> & { pythonMinor?: number },
  minBytes = PREFETCH_MIN_BYTES,
): LockedWheel[] {
  const { pythonMinor, uncached } = parseDryRun(dryRunOutput);
  const minor = pythonMinor ?? host.pythonMinor;
  if (minor === undefined || !uncached.length) return [];
  const resolvedHost: WheelHost = { ...host, pythonMinor: minor };
  const wheels = lockedWheels(lockText);
  const plan: LockedWheel[] = [];
  for (const { name, version } of uncached) {
    const key = normalizeName(name);
    const candidates = wheels.filter(
      (wheel) =>
        normalizeName(wheel.name) === key &&
        wheel.version === version &&
        wheelMatchesHost(wheel.filename, resolvedHost),
    );
    // An unknown size (0) is measured before downloading.
    const wheel = chooseWheel(candidates, resolvedHost);
    if (wheel && (wheel.size === 0 || wheel.size >= minBytes)) plan.push(wheel);
  }
  return plan;
}

/** Point the given locked artifact URLs at local files; nothing else changes. */
export function localizeLockUrls(lock: string, local: ReadonlyMap<string, string>): string {
  let result = lock;
  for (const [url, fileUrl] of local) {
    result = result.split(`url = "${url}"`).join(`url = "${fileUrl}"`);
  }
  return result;
}

/** A readable body for bytes `start..end` (inclusive) of `url`, or a rejection. */
export type RangeTransport = (
  url: string,
  start: number,
  end: number,
  signal: AbortSignal,
) => Promise<AsyncIterable<Buffer>>;

/** The total size of `url` in bytes. */
export type SizeProbe = (url: string, signal: AbortSignal) => Promise<number>;

/** The server answered a range request with the whole file: segmenting cannot work. */
export class RangeUnsupportedError extends Error {
  constructor(url: string) {
    super(`${new URL(url).host} does not serve byte ranges`);
  }
}

export class HttpStatusError extends Error {
  constructor(
    readonly status: number,
    host: string,
  ) {
    super(`${host} answered HTTP ${status}`);
  }
}

/** The server is not who it claims to be: neither a retry nor another server answers that. */
function isCertificateError(error: unknown): boolean {
  const code = String((error as { code?: unknown } | null)?.code ?? '');
  return /^(?:ERR_TLS_CERT|CERT_|CRL_|ERROR_IN_C|UNABLE_TO_|SELF_SIGNED|DEPTH_ZERO|INVALID_(?:CA|PURPOSE)|PATH_LENGTH|HOSTNAME_MISMATCH)/.test(
    code,
  );
}

/** An issuer the built-in list does not know: a company proxy or antivirus brings its own. */
function isUnknownIssuer(error: unknown): boolean {
  const code = String((error as { code?: unknown } | null)?.code ?? '');
  return /^(?:UNABLE_TO_|SELF_SIGNED_CERT|DEPTH_ZERO_SELF_SIGNED)/.test(code);
}

/** The built-in issuers and the ones this computer trusts; undefined when it adds none. */
function computerCertificates(): string[] | undefined {
  try {
    const system = getCACertificates('system');
    return system.length ? [...getCACertificates('default'), ...system] : undefined;
  } catch {
    return undefined;
  }
}

/**
 * HTTPS range requests through the same proxy settings uv receives. Like uv
 * (`withSystemCertificates`), a server with an unknown issuer is asked once more
 * trusting what this computer trusts, unless the user turned that off for uv.
 */
export function httpsRangeTransport(
  env: NodeJS.ProcessEnv,
  request: typeof httpsGet = httpsGet,
  systemCertificates: () => string[] | undefined = computerCertificates,
): { transport: RangeTransport; probeSize: SizeProbe; close: () => void } {
  const proxied = (ca?: string[]) =>
    new ProxyAgent({
      getProxyForUrl: (target) => setupProxyForUrl(target, env),
      ...(ca && { ca }), // for a proxy that is itself reached over HTTPS
    });
  let agent = proxied();
  const agents = [agent];
  let ca: string[] | undefined;
  // Setup hands over download settings only, so the user's own choice is in process.env.
  const setting = (name: string) => env[name] ?? process.env[name];
  let looked = /^(?:0|false|no|off)$/i.test(
    setting('UV_SYSTEM_CERTS') ?? setting('UV_NATIVE_TLS') ?? '',
  );
  const ranged = async (...call: Parameters<typeof rangedOnce>): ReturnType<typeof rangedOnce> => {
    const before = ca;
    try {
      return await rangedOnce(...call);
    } catch (error) {
      if (!isUnknownIssuer(error)) throw error;
      if (!looked) {
        looked = true;
        ca = systemCertificates();
        if (ca) agents.push((agent = proxied(ca)));
      }
      // Another connection may have looked them up while this one was failing.
      if (ca === before) throw error;
      return rangedOnce(...call);
    }
  };
  const rangedOnce = (
    url: string,
    start: number,
    end: number,
    signal: AbortSignal,
  ): Promise<{ body: IncomingMessage; total: number }> => {
    const fetchRange = (
      target: string,
      redirects: number,
    ): Promise<{ body: IncomingMessage; total: number }> =>
      new Promise((resolve, reject) => {
        const parsed = new URL(target);
        if (parsed.protocol !== 'https:') {
          reject(new Error('Wheel downloads require HTTPS'));
          return;
        }
        const req = request(
          target,
          {
            agent,
            signal,
            ...(ca && { ca }),
            // Some mirrors (mirrors.aliyun.com) refuse requests without a User-Agent.
            headers: { Range: `bytes=${start}-${end}`, 'User-Agent': 'VoiceStudio-setup' },
          },
          (response) => {
            // A size probe and the handoff to an async iterator both leave a
            // gap before a consumer can observe a reset/timeout on this stream.
            response.on('error', reject);
            const status = response.statusCode ?? 0;
            if ([301, 302, 303, 307, 308].includes(status) && response.headers.location) {
              response.resume();
              if (redirects >= 5) reject(new Error('Too many redirects'));
              else
                resolve(fetchRange(new URL(response.headers.location, target).href, redirects + 1));
              return;
            }
            if (status === 200) {
              response.destroy();
              reject(new RangeUnsupportedError(target));
              return;
            }
            if (status !== 206) {
              response.resume();
              reject(new HttpStatusError(status, parsed.host));
              return;
            }
            const range = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(
              String(response.headers['content-range']).trim(),
            );
            if (!range || Number(range[1]) !== start || Number(range[2]) !== end) {
              response.destroy();
              reject(new RangeUnsupportedError(target));
              return;
            }
            response.setTimeout(IDLE_TIMEOUT_MS, () =>
              response.destroy(new Error(`No data from ${parsed.host} for 30 s`)),
            );
            resolve({ body: response, total: Number(range[3]) });
          },
        );
        req.setTimeout(IDLE_TIMEOUT_MS, () =>
          req.destroy(new Error(`No answer from ${parsed.host} for 30 s`)),
        );
        req.on('error', reject);
      });
    return fetchRange(url, 0);
  };
  return {
    transport: async (url, start, end, signal) => (await ranged(url, start, end, signal)).body,
    probeSize: async (url, signal) => {
      const { body, total } = await ranged(url, 0, 0, signal);
      body.resume();
      return total;
    },
    close: () => agents.forEach((used) => used.destroy()),
  };
}

interface PartState {
  url: string;
  sha256: string | null;
  size: number;
  chunkBytes: number;
  done: number[];
  /** Bytes at the start of unfinished chunks that are in the file, by chunk index. */
  partial?: Record<string, number>;
}

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/** SHA-256 of a file on disk as lowercase hex, read chunk by chunk rather than all at once. */
export async function fileSha256(path: string): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    const digest = createHash('sha256');
    const source = createReadStream(path);
    source.on('data', (chunk) => digest.update(chunk));
    source.once('error', reject);
    source.once('end', () => resolve(digest.digest('hex')));
  });
}

/** One write may store only part of the buffer (a full disk, a size limit). */
async function writeFully(handle: FileHandle, buffer: Buffer, position: number): Promise<void> {
  let written = 0;
  while (written < buffer.length) {
    const { bytesWritten } = await handle.write(
      buffer,
      written,
      buffer.length - written,
      position + written,
    );
    if (bytesWritten <= 0) throw new Error('The disk did not take the downloaded data');
    written += bytesWritten;
  }
}

export interface SegmentedDownloadOptions {
  /** Candidate URLs for the same file, tried in order (a mirror, then the origin). */
  urls: readonly string[];
  /** Null when the caller has no hash and whatever reads the file checks it. */
  sha256: string | null;
  size: number;
  connections: number;
  transport: RangeTransport;
  signal: AbortSignal;
  chunkBytes?: number;
  onProgress?: (received: number, host: string) => void;
  /** Backoff base between chunk retries; tests shorten it. */
  retryDelayMs?: number;
  /** Fail when no byte arrives for this long (default {@link PREFETCH_STALL_MS}). */
  stallMs?: number;
  /** Throughput floor before switching to the next URL (default {@link PREFETCH_MIN_BYTES_PER_SECOND}). */
  minBytesPerSecond?: number;
  /** Floor once every source proved slow (default {@link PREFETCH_SLOWEST_BYTES_PER_SECOND}). */
  slowestBytesPerSecond?: number;
  /** How long throughput must stay below the floor (default {@link PREFETCH_SLOW_WINDOW_MS}). */
  slowWindowMs?: number;
  /** Called when a blocked or too-slow source is abandoned for the next URL. */
  onSourceSwitch?: (from: string, to: string) => void;
  /** Identity of the file for resuming across attempts (default: the last URL). */
  resumeKey?: string;
}

/**
 * Download one file in byte ranges over `connections` connections into
 * `dest`, resuming what previous attempts received, and verify its
 * sha256. Rejects (keeping what arrived) when the file cannot be fetched.
 */
export async function downloadSegmented(
  dest: string,
  options: SegmentedDownloadOptions,
): Promise<void> {
  const { size, sha256, signal } = options;
  const chunkBytes = options.chunkBytes ?? PREFETCH_CHUNK_BYTES;
  const retryDelayMs = options.retryDelayMs ?? 1_000;
  const part = `${dest}.part`;
  const statePath = `${part}.json`;
  const chunkCount = Math.max(1, Math.ceil(size / chunkBytes));
  const key = options.resumeKey ?? options.urls.at(-1) ?? '';
  let state: PartState | null = null;
  try {
    const saved = JSON.parse(await readFile(statePath, 'utf8')) as PartState;
    const partInfo = await stat(part);
    if (
      saved.url === key &&
      saved.sha256 === sha256 &&
      saved.size === size &&
      saved.chunkBytes === chunkBytes &&
      Array.isArray(saved.done) &&
      partInfo.size === size
    )
      state = saved;
  } catch {
    state = null;
  }
  if (!state) {
    await rm(part, { force: true });
    const created = await open(part, 'w');
    try {
      await created.truncate(size);
    } finally {
      await created.close();
    }
    state = { url: key, sha256, size, chunkBytes, done: [] };
    await writeFile(statePath, JSON.stringify(state));
  }
  const done = new Set(state.done.filter((index) => index >= 0 && index < chunkCount));
  const chunkLength = (index: number) => Math.min(chunkBytes, size - index * chunkBytes);
  /** Bytes received of each unfinished chunk, always counted from its start. */
  const partial = new Map<number, number>();
  for (const [name, bytes] of Object.entries(state.partial ?? {})) {
    const index = Number(name);
    if (
      Number.isInteger(index) &&
      index >= 0 &&
      index < chunkCount &&
      !done.has(index) &&
      Number.isInteger(bytes) &&
      bytes > 0 &&
      bytes < chunkLength(index)
    )
      partial.set(index, bytes);
  }
  let reportedAt = 0;
  let urlIndex = 0;
  const report = (force = false) => {
    const now = Date.now();
    if (!force && now - reportedAt < PROGRESS_INTERVAL_MS) return;
    reportedAt = now;
    let received = 0;
    for (const index of done) received += chunkLength(index);
    for (const bytes of partial.values()) received += bytes;
    options.onProgress?.(received, new URL(options.urls[urlIndex]!).host);
  };
  report(true);

  const internal = new AbortController();
  let lastByteAt = Date.now();
  const combined = AbortSignal.any([signal, internal.signal]);
  const queue = Array.from({ length: chunkCount }, (_, index) => index).filter(
    (index) => !done.has(index),
  );
  // Aborted to move every in-flight request to the next URL at once.
  let source = new AbortController();
  let receivedBytes = 0;
  // Throughput window; restarted whenever the source changes.
  let windowStart = Date.now();
  let windowBytes = 0;
  /** Bytes per second measured on sources that were too slow, by URL index. */
  const slowRates = new Map<number, number>();
  /** Every source was tried and is slow: only {@link PREFETCH_SLOWEST_BYTES_PER_SECOND} counts. */
  let slowLine = false;
  /** Move every worker to `options.urls[next]`, aborting requests still on the old source. */
  const switchSource = (next: number, why: string, back = false) => {
    if ((next <= urlIndex && !back) || next === urlIndex || next >= options.urls.length) return;
    const from = new URL(options.urls[urlIndex]!).host;
    urlIndex = next;
    const now = Date.now();
    // The new source gets a full stall and throughput window of its own.
    lastByteAt = now;
    windowStart = now;
    windowBytes = receivedBytes;
    const previous = source;
    source = new AbortController();
    previous.abort(new Error(`${from}: ${why}`));
    options.onSourceSwitch?.(from, new URL(options.urls[urlIndex]!).host);
    // Name the new server now: it may not send a byte for a while.
    report(true);
  };
  let saving = Promise.resolve();
  let savedAt = Date.now();
  const saveState = () => {
    savedAt = Date.now();
    const snapshot = JSON.stringify({
      ...state,
      done: [...done].sort((a, b) => a - b),
      partial: Object.fromEntries(partial),
    });
    // Replaced whole: a record cut off by a crash would discard the download.
    saving = saving
      .then(() => writeFile(`${statePath}.tmp`, snapshot))
      .then(() => renameWithRetry(`${statePath}.tmp`, statePath, FILE_RENAME))
      .catch(() => undefined);
    return saving;
  };

  const handle = await open(part, 'r+');
  try {
    const fetchChunk = async (index: number) => {
      const start = index * chunkBytes;
      const end = start + chunkLength(index) - 1;
      let attemptSource = urlIndex;
      for (let attempt = 1; ; attempt += 1) {
        combined.throwIfAborted();
        // Another worker moved on while this one waited: tries on the old source do not count.
        if (attemptSource !== urlIndex) {
          attemptSource = urlIndex;
          attempt = 1;
        }
        const url = options.urls[urlIndex]!;
        const current = source;
        const resumedAt = start + (partial.get(index) ?? 0);
        let position = resumedAt;
        try {
          const body = await options.transport(
            url,
            resumedAt,
            end,
            AbortSignal.any([combined, current.signal]),
          );
          for await (const piece of body) {
            const buffer = Buffer.isBuffer(piece) ? piece : Buffer.from(piece);
            if (position + buffer.length > end + 1) throw new Error('Server sent too many bytes');
            await writeFully(handle, buffer, position);
            position += buffer.length;
            receivedBytes += buffer.length;
            partial.set(index, position - start);
            lastByteAt = Date.now();
            if (lastByteAt - savedAt >= STATE_INTERVAL_MS) void saveState();
            report();
          }
          if (position !== end + 1) throw new Error('Connection closed early');
          partial.delete(index);
          done.add(index);
          await saveState();
          report();
          return;
        } catch (error) {
          // Every byte arrived before the connection broke; the hash still decides.
          if (position === end + 1) {
            partial.delete(index);
            done.add(index);
            await saveState();
            report();
            return;
          }
          if (signal.aborted || internal.signal.aborted) throw error;
          // A connection that delivered something is a drop, not a refusal: go on
          // from there. The speed limits still end one that only trickles.
          if (position > resumedAt) attempt = 1;
          // Moved to a faster source: the next round uses the new URL and
          // does not count against this chunk's attempts.
          if (current.signal.aborted) {
            attempt -= 1;
            continue;
          }
          if (isCertificateError(error)) throw error;
          // A mirror that cannot serve this file: move every worker to the next URL.
          // Workers that were already on their way to the old URL retry on the new one.
          const status = error instanceof HttpStatusError ? error.status : 0;
          const failedAt = options.urls.indexOf(url);
          if (
            (error instanceof RangeUnsupportedError || (status >= 400 && status < 500)) &&
            failedAt < options.urls.length - 1
          ) {
            // Abort peers still trickling from the failed source, or they keep
            // the idle timer alive on it (#4712).
            switchSource(failedAt + 1, reason(error));
            continue;
          }
          if (error instanceof RangeUnsupportedError) throw error;
          if (status >= 400 && status < 500 && status !== 408 && status !== 429) throw error;
          if (attempt >= CHUNK_ATTEMPTS) {
            // Refused, unresolvable, reset or HTTP 5xx every time: this source
            // is blocked or down here, and the next one may not be.
            if (failedAt >= options.urls.length - 1) throw error;
            switchSource(failedAt + 1, reason(error));
            attempt = 0;
            continue;
          }
          await pause(retryDelayMs * 2 ** (attempt - 1), combined);
        }
      }
    };
    const worker = async () => {
      for (let index = queue.shift(); index !== undefined; index = queue.shift()) {
        await fetchChunk(index);
      }
    };
    const workers = Array.from(
      { length: Math.max(1, Math.min(options.connections, queue.length || 1)) },
      () =>
        worker().catch((error: unknown) => {
          internal.abort(error);
          throw error;
        }),
    );
    // A transport that never answers may ignore the abort signal, so the
    // watchdog also settles the wait itself instead of only aborting.
    const stallMs = options.stallMs ?? PREFETCH_STALL_MS;
    const slowWindowMs = options.slowWindowMs ?? PREFETCH_SLOW_WINDOW_MS;
    const minBytesPerSecond = options.minBytesPerSecond ?? PREFETCH_MIN_BYTES_PER_SECOND;
    windowStart = Date.now();
    windowBytes = receivedBytes;
    /** A too-slow last source, or null; a too-slow earlier source moves to the next. */
    const checkThroughput = (): DownloadTooSlowError | null => {
      const now = Date.now();
      const elapsed = now - windowStart;
      if (elapsed < slowWindowMs) return null;
      const rate = ((receivedBytes - windowBytes) * 1000) / elapsed;
      windowStart = now;
      windowBytes = receivedBytes;
      if (rate >= minBytesPerSecond) return null;
      slowRates.set(urlIndex, rate);
      if (slowLine || urlIndex >= options.urls.length - 1) {
        const slowest = Math.min(
          minBytesPerSecond,
          options.slowestBytesPerSecond ?? PREFETCH_SLOWEST_BYTES_PER_SECOND,
        );
        const [fastest, best] = [...slowRates].reduce((a, b) => (b[1] > a[1] ? b : a));
        if (best < slowest || (slowLine && rate < slowest)) {
          return new DownloadTooSlowError(
            new URL(options.urls[urlIndex]!).host,
            Math.floor(elapsed / 1000),
            slowest,
          );
        }
        if (!slowLine) {
          slowLine = true;
          switchSource(fastest, `slower than another source`, true);
        }
        return null;
      }
      switchSource(urlIndex + 1, `below ${minBytesPerSecond} B/s`);
      return null;
    };
    let watchdog: ReturnType<typeof setInterval> | undefined;
    const stalled = new Promise<never>((_resolve, reject) => {
      watchdog = setInterval(
        () => {
          const tooSlow = checkThroughput();
          if (tooSlow) {
            internal.abort(tooSlow);
            reject(tooSlow);
            return;
          }
          const idle = Date.now() - lastByteAt;
          if (idle < stallMs) return;
          const error = new DownloadStalledError(
            new URL(options.urls[urlIndex]!).host,
            Math.floor(idle / 1000),
          );
          internal.abort(error);
          reject(error);
        },
        Math.min(5_000, Math.max(10, Math.min(stallMs, slowWindowMs) / 4)),
      );
    });
    stalled.catch(() => undefined);
    let results: PromiseSettledResult<void>[];
    try {
      results = await Promise.race([Promise.allSettled(workers), stalled]);
    } finally {
      clearInterval(watchdog);
    }
    const failed = results.find(
      (result): result is PromiseRejectedResult => result.status === 'rejected',
    );
    if (failed) {
      signal.throwIfAborted();
      throw internal.signal.reason ?? failed.reason;
    }
  } finally {
    await saveState();
    await handle.close();
  }
  report(true);
  signal.throwIfAborted();
  if (sha256 !== null && (await fileSha256(part)) !== sha256) {
    await rm(part, { force: true });
    await rm(statePath, { force: true });
    throw new Error('The downloaded file does not match the hash pinned for it');
  }
  // An antivirus scanning the finished file briefly locks it on Windows.
  await renameWithRetry(part, dest, FILE_RENAME);
  await rm(statePath, { force: true });
}

export interface PrefetchOptions {
  /** Where finished and unfinished wheels live between attempts. */
  dir: string;
  connections: number;
  transport: RangeTransport;
  /** Measures wheels the lock lists without a size. */
  probeSize?: SizeProbe;
  signal: AbortSignal;
  /** Regional PyPI file mirror prefix, tried before files.pythonhosted.org. */
  mirror?: string | null;
  /**
   * Mirror prefix tried after files.pythonhosted.org when no `mirror` was
   * chosen (Auto region only, the same fallback the locked sync makes).
   */
  fallbackMirror?: string | null;
  /** The same two choices for PyTorch's own file server. */
  torchMirror?: string | null;
  torchFallbackMirror?: string | null;
  /** Leave wheels below this to uv (default {@link PREFETCH_MIN_BYTES}). */
  minBytes?: number;
  /** The lock these wheels come from: files of its other wheels are kept too. */
  lockText?: string;
  /** Free space the rest of the install still needs after the prefetch. */
  reserveBytes?: number;
  log?: (line: string) => void;
  transfer?: (name: string, received: number, total: number, host?: string) => void;
  chunkBytes?: number;
  retryDelayMs?: number;
  stallMs?: number;
  minBytesPerSecond?: number;
  slowWindowMs?: number;
  freeBytes?: (dir: string) => Promise<number>;
}

function withDeadline<T>(
  work: Promise<T> | undefined,
  ms: number,
  onExpire: () => void = () => {},
): Promise<T | 0> {
  if (!work) return Promise.resolve(0);
  return new Promise<T | 0>((resolve, reject) => {
    const timer = setTimeout(() => (onExpire(), resolve(0)), ms);
    work.then(
      (value) => (clearTimeout(timer), resolve(value)),
      (error: unknown) => (clearTimeout(timer), reject(error)),
    );
  });
}

function sizeText(bytes: number): string {
  // Pick the unit from the rounded value ("1024 MB" -> "1.0 GB").
  const mb = Math.round(bytes / 1024 ** 2);
  return mb >= 1024 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${mb} MB`;
}

function reason(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  return message.split(/\r?\n/)[0]!.slice(0, 200);
}

async function defaultFreeBytes(dir: string): Promise<number> {
  const info = await statfs(dir);
  return info.bavail * info.bsize;
}

/**
 * Where to fetch a locked URL, in order: a chosen mirror then PyPI, or PyPI
 * then the mirror Auto may fall back to; the same for PyTorch wheels. Other
 * hosts are used as written.
 */
export function pypiCandidateUrls(
  url: string,
  mirror?: string | null,
  fallbackMirror?: string | null,
  torchMirror?: string | null,
  torchFallbackMirror?: string | null,
): string[] {
  const torch = pytorchMirrorUrl(url, torchMirror || torchFallbackMirror || '');
  if (torch && torchMirror) return [torch, url];
  if (torch && torchFallbackMirror) return [url, torch];
  if (!url.startsWith(PYPI_FILES_ORIGIN)) return [url];
  const mirrored = (prefix: string) => prefix + url.slice(PYPI_FILES_ORIGIN.length);
  if (mirror) return [mirrored(mirror), url];
  return fallbackMirror ? [url, mirrored(fallbackMirror)] : [url];
}

/**
 * Fetch `wheels` with {@link downloadSegmented} and return the lock URL to
 * `file://` URL map for the ones that arrived intact. Wheels that fail are
 * left out (uv downloads them); a cancellation rethrows.
 */
export async function prefetchWheels(
  planned: readonly LockedWheel[],
  options: PrefetchOptions,
): Promise<Map<string, string>> {
  const local = new Map<string, string>();
  const log = options.log ?? (() => {});
  if (!planned.length || options.connections < 2) return local;
  const candidates = (url: string) =>
    pypiCandidateUrls(
      url,
      options.mirror,
      options.fallbackMirror,
      options.torchMirror,
      options.torchFallbackMirror,
    );
  const wheels: LockedWheel[] = [];
  for (const wheel of planned) {
    if (wheel.size > 0) {
      wheels.push(wheel);
      continue;
    }
    let size: number | undefined = 0;
    for (const url of candidates(wheel.url)) {
      // Its own signal, so a probe stalled before it has a socket is torn down at
      // the deadline instead of lingering until the shared signal ends.
      const probe = new AbortController();
      const stallMs = options.stallMs ?? PREFETCH_STALL_MS;
      size = await withDeadline(
        options.probeSize?.(url, AbortSignal.any([options.signal, probe.signal])),
        stallMs,
        () => probe.abort(new DownloadStalledError(wheel.filename, Math.round(stallMs / 1000))),
      ).catch(() => 0);
      options.signal.throwIfAborted();
      if (size) break; // a blocked server cannot say: ask the next one
    }
    if (size && size >= (options.minBytes ?? PREFETCH_MIN_BYTES)) wheels.push({ ...wheel, size });
  }
  if (!wheels.length) return local;
  await mkdir(options.dir, { recursive: true });
  const folder = (wheel: LockedWheel) => wheel.sha256.slice(0, 16);
  // Leftovers from a lock this install no longer uses only take space.
  const keep = new Set(wheels.map(folder));
  for (const entry of await readdir(options.dir).catch(() => [] as string[])) {
    if (!keep.has(entry) && !options.lockText?.includes(`"sha256:${entry}`))
      await rm(join(options.dir, entry), { recursive: true, force: true });
  }
  // Finished wheels already occupy disk space. Verify and reuse them before
  // budgeting new transfers, or a low-space retry downloads them again via uv.
  const missing: LockedWheel[] = [];
  for (const wheel of wheels) {
    options.signal.throwIfAborted();
    const target = join(options.dir, folder(wheel));
    const dest = join(target, wheel.filename);
    const ready = await stat(dest).then(
      (info) => info.isFile() && info.size === wheel.size,
      () => false,
    );
    if (ready && (await fileSha256(dest)) === wheel.sha256) {
      log(`Reusing the ${wheel.name} wheel downloaded by an earlier attempt.`);
      options.transfer?.(wheel.name, wheel.size, wheel.size);
      local.set(wheel.url, `${pathToFileURL(target).href}/${encodeURIComponent(wheel.filename)}`);
    } else missing.push(wheel);
  }
  const total = missing.reduce((sum, wheel) => sum + wheel.size, 0);
  const free = await (options.freeBytes ?? defaultFreeBytes)(options.dir).catch(() => Infinity);
  if (free < total + (options.reserveBytes ?? 0)) {
    log(
      'Skipping multi-connection downloads: not enough free space to keep the wheels until uv installs them.',
    );
    return local;
  }
  let stalledOut = false;
  for (const wheel of missing) {
    options.signal.throwIfAborted();
    // A stalled link will stall the next wheel too; leave the rest to uv.
    if (stalledOut) {
      options.transfer?.(wheel.name, 0, 0);
      continue;
    }
    const target = join(options.dir, folder(wheel));
    await mkdir(target, { recursive: true });
    const dest = join(target, wheel.filename);
    const urls = candidates(wheel.url);
    const fileUrl = `${pathToFileURL(target).href}/${encodeURIComponent(wheel.filename)}`;
    const host = new URL(urls[0]!).host;
    // Never start a line with uv's `Downloading`/`Downloaded`: the progress tracker parses those.
    log(
      `Fetching ${wheel.name} (${sizeText(wheel.size)}) from ${host} over ${options.connections} connections.`,
    );
    const started = Date.now();
    try {
      await downloadSegmented(dest, {
        urls,
        sha256: wheel.sha256,
        size: wheel.size,
        connections: options.connections,
        transport: options.transport,
        signal: options.signal,
        chunkBytes: options.chunkBytes,
        retryDelayMs: options.retryDelayMs,
        stallMs: options.stallMs,
        minBytesPerSecond: options.minBytesPerSecond,
        slowWindowMs: options.slowWindowMs,
        resumeKey: wheel.url,
        onSourceSwitch: (from, to) =>
          log(`${wheel.name} is blocked or too slow from ${from}; switching to ${to}.`),
        onProgress: (received, from) => options.transfer?.(wheel.name, received, wheel.size, from),
      });
      const seconds = Math.max(1, (Date.now() - started) / 1000);
      log(
        `Fetched ${wheel.name} in ${Math.round(seconds)} s (${sizeText(wheel.size / seconds)}/s).`,
      );
      local.set(wheel.url, fileUrl);
    } catch (error) {
      options.signal.throwIfAborted();
      if (error instanceof DownloadStalledError) {
        stalledOut = true;
        log(
          'Multi-connection downloads stalled; skipping them and letting uv download the remaining wheels.',
        );
      }
      log(
        `Multi-connection download of ${wheel.name} failed (${reason(error)}); uv will download it instead.`,
      );
      // Report the wheel as handled so the progress total does not wait on it;
      // uv announces its own download of it next.
      options.transfer?.(wheel.name, 0, 0);
    }
  }
  return local;
}

/** Remove prefetched wheels once uv has installed them; they are in uv's cache now. */
export async function clearPrefetchedWheels(dir: string): Promise<void> {
  await rm(dir, { recursive: true, force: true }).catch(() => undefined);
}
