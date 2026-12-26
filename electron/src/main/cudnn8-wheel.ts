/**
 * The pinned cuDNN 8 wheel, fetched with the same guards as the large locked
 * wheels (#4901). It is installed outside `uv sync`, so it is not in uv.lock:
 * the URL, size and sha256 below are PyPI's own published metadata for
 * nvidia-cudnn-cu12 8.9.7.29, and the download is rejected unless it matches.
 */

import { mkdir, readdir, rm, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { PYPI_FILES_ORIGIN } from './pypi-mirror';
import {
  downloadSegmented,
  fileSha256,
  httpsRangeTransport,
  prefetchConnections,
  pypiCandidateUrls,
} from './wheel-prefetch';

export interface Cudnn8Wheel {
  filename: string;
  url: string;
  sha256: string;
  size: number;
}

const wheel = (path: string, filename: string, sha256: string, size: number): Cudnn8Wheel => ({
  filename,
  url: `${PYPI_FILES_ORIGIN}${path}/${filename}`,
  sha256,
  size,
});

/** Keyed by `${process.platform}-${process.arch}`; NVIDIA publishes no other build. */
export const CUDNN8_WHEELS: Record<string, Cudnn8Wheel | undefined> = {
  'linux-x64': wheel(
    '79/fb/8071b1c82db9b38dccbd11dfaa16aaa4b239d2deff5af711d8b01467554f',
    'nvidia_cudnn_cu12-8.9.7.29-py3-none-manylinux1_x86_64.whl',
    'adf4f59ed7a1341103822ed8df6e144f4d47ea8b10d9bf0ea0047ba738fd7b02',
    704_741_186,
  ),
  'win32-x64': wheel(
    '25/87/b378ca9ac1f91ff68dadf517f9f804a5992315dfa5001efc46fc5966fa4d',
    'nvidia_cudnn_cu12-8.9.7.29-py3-none-win_amd64.whl',
    '4447321a2bdc8bd965084c1824575eb04f47a03ab62bbeb6cce7e9f74c3657f3',
    719_350_766,
  ),
};

export interface Cudnn8FetchOptions {
  env: NodeJS.ProcessEnv;
  signal: AbortSignal;
  mirror?: string | null;
  fallbackMirror?: string | null;
  log?: (line: string) => void;
  transfer?: (name: string, received: number, total: number, host?: string) => void;
}

/**
 * Download `artifact` into `dir` and return its path. Finished chunks and a
 * verified file are reused by the next attempt. Rejects on a stall, a source
 * slower than the floor on every host, a hash mismatch or a cancel.
 */
export async function fetchCudnn8Wheel(
  artifact: Cudnn8Wheel,
  dir: string,
  options: Cudnn8FetchOptions,
): Promise<string> {
  const { signal, log = () => {}, transfer } = options;
  const name = 'nvidia-cudnn-cu12';
  await mkdir(dir, { recursive: true });
  // Only the pinned wheel's own files (whole or partial) are kept: an earlier
  // pin's download would otherwise stay on disk for good.
  for (const entry of await readdir(dir)) {
    if (!entry.startsWith(artifact.filename))
      await rm(join(dir, entry), { recursive: true, force: true });
  }
  const dest = join(dir, artifact.filename);
  const ready = await stat(dest).then(
    (info) => info.isFile() && info.size === artifact.size,
    () => false,
  );
  if (ready && (await fileSha256(dest)) === artifact.sha256) return dest;
  const urls = pypiCandidateUrls(artifact.url, options.mirror, options.fallbackMirror);
  const { transport, close } = httpsRangeTransport(options.env);
  log(`Fetching ${name} from ${new URL(urls[0]!).host}.`);
  try {
    await downloadSegmented(dest, {
      urls,
      sha256: artifact.sha256,
      size: artifact.size,
      // OMNIVOICE_SETUP_CONNECTIONS=0 means one connection here, not uv: the
      // stall guard is the point of this path.
      connections: Math.max(1, prefetchConnections()),
      transport,
      signal,
      resumeKey: artifact.url,
      onSourceSwitch: (from, to) =>
        log(`${name} is blocked or too slow from ${from}; switching to ${to}.`),
      onProgress: (received, host) => transfer?.(name, received, artifact.size, host),
    });
  } catch (error) {
    // The progress total must not keep waiting on a wheel that will not come.
    transfer?.(name, 0, 0);
    throw error;
  } finally {
    close();
  }
  return dest;
}
