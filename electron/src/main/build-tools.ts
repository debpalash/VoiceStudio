import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import pins from '../../scripts/build-tools.json';
import { PYPI_FILES_ORIGIN } from './pypi-mirror';
import { httpsRangeTransport, prefetchWheels, type LockedWheel } from './wheel-prefetch';

/**
 * What builds the app itself (hatchling) and the few locked packages published
 * only as source (setuptools). uv takes build tools from the package index,
 * outside uv.lock and without a hash. They run code during setup, so a mirror
 * may only deliver these exact files. Source setup (scripts/setup-api.mjs) uses
 * the same list. `build-tools.test.ts` fails when
 * pyproject.toml asks for a build tool that is not listed.
 */
export const BUILD_TOOL_WHEELS: readonly LockedWheel[] = pins.map(({ path, sha256, size }) => {
  const filename = `${path.split('/').pop()}-py3-none-any.whl`;
  const [name, version] = filename.split('-');
  return {
    name: name!,
    version: version!,
    filename,
    sha256,
    size,
    url: `${PYPI_FILES_ORIGIN}${path}-py3-none-any.whl`,
  };
});

/**
 * Download the build tools and return the uv arguments that use only them.
 * With a frozen lock nothing else needs an index, so uv asks none.
 */
export async function pinnedBuildToolArgs(options: {
  dir: string;
  /** PyPI file mirror in use, or null for PyPI's own file server. */
  mirror: string | null;
  fallbackMirror?: string | null;
  env: NodeJS.ProcessEnv;
  signal: AbortSignal;
}): Promise<string[]> {
  const { transport, probeSize, close } = httpsRangeTransport(options.env);
  try {
    const files = await prefetchWheels(BUILD_TOOL_WHEELS, {
      dir: options.dir,
      connections: 2,
      transport,
      probeSize,
      signal: options.signal,
      mirror: options.mirror,
      fallbackMirror: options.fallbackMirror,
      minBytes: 1,
    });
    const missing = BUILD_TOOL_WHEELS.filter(({ url }) => !files.has(url));
    if (missing.length)
      throw new Error(`could not download ${missing.map(({ name }) => name).join(', ')}`);
    return [
      '--no-index',
      ...[...files.values()].flatMap((file) => ['--find-links', dirname(fileURLToPath(file))]),
    ];
  } finally {
    close();
  }
}
