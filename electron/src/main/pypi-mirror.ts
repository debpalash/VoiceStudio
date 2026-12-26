/**
 * Regional PyPI file mirrors for the locked dependency install (#3444, #3411).
 *
 * `uv sync --frozen` downloads the exact artifact URLs pinned in uv.lock, so an
 * index setting (`UV_INDEX_URL`, `UV_DEFAULT_INDEX`) never redirects them. The
 * mirrors below serve PyPI's file store byte for byte under the same
 * `/packages/<hash path>/<file>` layout, so swapping only the host keeps every
 * pinned sha256 valid: uv still verifies each file against the lock.
 *
 * The same host also carries PyTorch's CPU and CUDA wheels, the largest files
 * of a setup, under PyTorch's own file names. Its ROCm folder has no 2.10
 * builds, so those keep PyTorch's index.
 */

export const PYPI_FILES_ORIGIN = 'https://files.pythonhosted.org/packages/';

/** Where uv.lock and PyTorch's index pages point for PyTorch wheels. */
export const PYTORCH_FILES_ORIGIN = 'https://download-r2.pytorch.org/whl/';
const PYTORCH_FILES_ORIGINS = [PYTORCH_FILES_ORIGIN, 'https://download.pytorch.org/whl/'];
export const PYTORCH_FILES_MIRROR = 'https://mirrors.aliyun.com/pytorch-wheels/';

/** Region to the mirror prefix that replaces {@link PYPI_FILES_ORIGIN}. */
const PYPI_FILES_MIRRORS: Readonly<Record<string, string>> = {
  china: 'https://mirrors.aliyun.com/pypi/packages/',
};

/** Every prefix a staged lock may carry instead of the origin. */
const KNOWN_MIRRORS = [...new Set(Object.values(PYPI_FILES_MIRRORS))];

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');

/** The PyPI file mirror prefix for a resolved download region, or null. */
export function pypiFilesMirror(region: string): string | null {
  return PYPI_FILES_MIRRORS[region] ?? null;
}

/** The PyTorch wheel mirror prefix for a resolved download region, or null. */
export function pytorchFilesMirror(region: string): string | null {
  return region === 'china' ? PYTORCH_FILES_MIRROR : null;
}

/** `url` on the PyTorch mirror, or null when it is not a wheel the mirror carries. */
export function pytorchMirrorUrl(
  url: string,
  mirror: string = PYTORCH_FILES_MIRROR,
): string | null {
  const origin = PYTORCH_FILES_ORIGINS.find((prefix) => url.startsWith(prefix));
  const path = origin ? url.slice(origin.length) : '';
  return /^(?:cpu|cu\d+)\/[^/]+\.whl$/.test(path) ? mirror + path : null;
}

/** Host that serves the PyPI-hosted wheels for a resolved download region. */
export function pypiFilesHost(region: string): string {
  return new URL(pypiFilesMirror(region) ?? PYPI_FILES_ORIGIN).host;
}

/** Bytes each side of the auto speed check downloads (one ranged GET per host). */
export const PYPI_SPEED_SAMPLE_BYTES = 256 * 1024;
const PYPI_SPEED_TIMEOUT_MS = 6_000;
/** The mirror that "Auto" may pick when it is clearly faster than PyPI. */
export const AUTO_PYPI_MIRROR = PYPI_FILES_MIRRORS.china!;

/**
 * The same mirror's package index. A few locked packages (and the app itself)
 * are built during setup, and uv fetches their build tools through the index,
 * not the lock, so mirroring the lock alone still needs files.pythonhosted.org.
 */
export const AUTO_PYPI_INDEX = 'https://mirrors.aliyun.com/pypi/simple/';

/**
 * A locked wheel on files.pythonhosted.org big enough to time a
 * {@link PYPI_SPEED_SAMPLE_BYTES} read, or null. The same lock always gives
 * the same wheel, so both hosts serve the same file.
 */
export function speedSampleUrl(lock: string): string | null {
  for (const match of lock.matchAll(/\burl = "([^"]+\.whl)"[^}\n]*?\bsize = (\d+)/g)) {
    if (match[1]!.startsWith(PYPI_FILES_ORIGIN) && Number(match[2]) >= PYPI_SPEED_SAMPLE_BYTES)
      return match[1]!;
  }
  return null;
}

/** Milliseconds to read the first sample bytes of `url`, or null on any failure. */
export type SampleTimer = (url: string, signal: AbortSignal) => Promise<number | null>;

/** One ranged GET, no retries; a timeout, error or short body is a failure. */
export const timeSample: SampleTimer = async (url, signal) => {
  const started = performance.now();
  const timeout = AbortSignal.any([signal, AbortSignal.timeout(PYPI_SPEED_TIMEOUT_MS)]);
  try {
    const response = await fetch(url, {
      redirect: 'follow',
      signal: timeout,
      // mirrors.aliyun.com refuses requests without a User-Agent.
      headers: {
        Range: `bytes=0-${PYPI_SPEED_SAMPLE_BYTES - 1}`,
        'User-Agent': 'VoiceStudio-setup',
      },
    });
    if ((response.status !== 206 && response.status !== 200) || !response.body) return null;
    const reader = response.body.getReader();
    let received = 0;
    try {
      while (received < PYPI_SPEED_SAMPLE_BYTES) {
        const { done, value } = await reader.read();
        if (done) break;
        received += value.byteLength;
      }
    } finally {
      await reader.cancel().catch(() => undefined);
    }
    return received >= PYPI_SPEED_SAMPLE_BYTES ? performance.now() - started : null;
  } catch {
    return null;
  }
};

export interface MirrorRace {
  /** The mirror prefix to use, or null for files.pythonhosted.org. */
  mirror: string | null;
  originMs: number | null;
  mirrorMs: number | null;
}

/**
 * The "Auto" download region's PyPI choice (#3444): time the same small read
 * of one locked wheel from files.pythonhosted.org and the Aliyun mirror at
 * once and use the mirror only when it answers and is clearly faster (the
 * same 20 % margin the GitHub proxy check uses). Anything uncertain (no
 * sample wheel, both hosts failing, a close result) keeps PyPI.
 */
export async function raceAutoPypiMirror(
  lock: string,
  signal: AbortSignal,
  time: SampleTimer = timeSample,
): Promise<MirrorRace> {
  const sample = speedSampleUrl(lock);
  if (!sample) return NO_RACE;
  return raceMirror(
    sample,
    AUTO_PYPI_MIRROR + sample.slice(PYPI_FILES_ORIGIN.length),
    AUTO_PYPI_MIRROR,
    signal,
    time,
  );
}

const NO_RACE: MirrorRace = { mirror: null, originMs: null, mirrorMs: null };

async function raceMirror(
  origin: string,
  mirrored: string,
  mirror: string,
  signal: AbortSignal,
  time: SampleTimer,
): Promise<MirrorRace> {
  const [originMs, mirrorMs] = await Promise.all([time(origin, signal), time(mirrored, signal)]);
  const faster = mirrorMs !== null && (originMs === null || mirrorMs * 5 < originMs * 4);
  return { mirror: faster ? mirror : null, originMs, mirrorMs };
}

/**
 * The same check for PyTorch's own file server, which is a different network
 * from PyPI's: one can be blocked or slow while the other is fine.
 */
export async function raceAutoPytorchMirror(
  lock: string,
  signal: AbortSignal,
  time: SampleTimer = timeSample,
): Promise<MirrorRace> {
  for (const match of lock.matchAll(/\burl = "([^"]+\/torch-[^"/]+\.whl)"/g)) {
    const mirrored = pytorchMirrorUrl(match[1]!);
    if (mirrored) return raceMirror(match[1]!, mirrored, PYTORCH_FILES_MIRROR, signal, time);
  }
  return NO_RACE;
}

/**
 * Point every `url = "https://files.pythonhosted.org/packages/..."` artifact in
 * a lock at `mirror`. Only the host prefix of artifact URLs changes; hashes,
 * sizes, `source` registries and every other host stay byte-identical. A null
 * mirror returns the lock unchanged. `torchMirror` does the same for PyTorch's
 * wheels.
 */
export function mirrorLockUrls(
  lock: string,
  mirror: string | null,
  torchMirror: string | null = null,
): string {
  let result = lock;
  if (mirror)
    result = result.replace(
      new RegExp(`(\\burl = ")${escape(PYPI_FILES_ORIGIN)}`, 'g'),
      `$1${mirror}`,
    );
  if (torchMirror)
    result = result.replace(/(\burl = ")(https:\/\/[^"]+)/g, (all, prefix: string, url: string) => {
      const mirrored = pytorchMirrorUrl(url, torchMirror);
      return mirrored ? prefix + mirrored : all;
    });
  return result;
}

/** Inverse of {@link mirrorLockUrls} for any known mirror: compare locks by content, not host. */
export function normalizeLockHosts(lock: string): string {
  let result = lock.replace(
    new RegExp(`(\\burl = ")${escape(PYTORCH_FILES_MIRROR)}`, 'g'),
    `$1${PYTORCH_FILES_ORIGIN}`,
  );
  for (const mirror of KNOWN_MIRRORS) {
    result = result.replace(
      new RegExp(`(\\burl = ")${escape(mirror)}`, 'g'),
      `$1${PYPI_FILES_ORIGIN}`,
    );
  }
  return result;
}
