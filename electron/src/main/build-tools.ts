import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { PYPI_FILES_ORIGIN } from './pypi-mirror';
import { httpsRangeTransport, prefetchWheels, type LockedWheel } from './wheel-prefetch';

/**
 * What builds the app itself (hatchling) and the few locked packages published
 * only as source (setuptools). uv takes build tools from the package index,
 * outside uv.lock and without a hash. They run code during setup, so a mirror
 * may only deliver these exact files. `build-tools.test.ts` fails when
 * pyproject.toml asks for a build tool that is not listed.
 */
export const BUILD_TOOL_WHEELS: readonly LockedWheel[] = (
  [
    [
      '32/64/4afe5dd77b2939a93e8c9513f8082dbd049ecba9c1484a379a0f6ae29d6b/hatchling-1.33.0',
      '415290b84f464d2884303fca8974d38e7b85579069fab02a15db0828fbb1446d',
      78750,
    ],
    [
      'cc/0e/d095533037fc9468f947b19f2da53f869804632b508808de41e86e801797/editables-0.6',
      'd70e4698078a1d033e7786d9c64e5be070d058a67c21417024d38a58ac20aa43',
      5438,
    ],
    [
      '63/34/ba1c580383c9eada3711951fef0795c80b829a078d72188184bcab9dd527/packaging-26.3',
      'd7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c',
      129956,
    ],
    [
      'f1/d9/7fb5aa316bc299258e68c73ba3bddbc499654a07f151cba08f6153988714/pathspec-1.1.1',
      'a00ce642f577bf7f473932318056212bc4f8bfdf53128c78bbd5af0b9b20b189',
      57328,
    ],
    [
      '54/20/4d324d65cc6d9205fabedc306948156824eb9f0ee1633355a8f7ec5c66bf/pluggy-1.6.0',
      'e920276dd6813095e9377c0bc5566d94c932c33b27a3e3945d8389c374dd4746',
      20538,
    ],
    [
      'c3/49/6b0a22e69c844c0b18cb66c206bdd791693d0cf845badc5f84e6448f2192/tomlkit-0.15.3',
      'a83ce6de3b648e68dd9b50aabadad749ba823eb58b1d026f3c0a283c4767a9c1',
      55467,
    ],
    [
      '30/81/0da8afb52a71d0a4f2bd3152357b1a441e393b286374802b9d3addab4ab5/trove_classifiers-2026.9.21.13',
      '8b1ff4f9c191b1040b71c37f1e445ab99732911e3cd91de52838453a854d7a17',
      14232,
    ],
    [
      '0d/6d/b4752b044bf94cb802d88a888dc7d288baaf77d7910b7dedda74b5ceea0c/setuptools-79.0.1',
      'e147c0549f27767ba362f9da434eab9c5dc0045d5304feb602a0af001089fc51',
      1256281,
    ],
    [
      '2e/29/69cfbb602cd91690c55d38ba9fe53e6a7e76a6fa647bf38f19c138d25449/wheel-0.48.0',
      '3217dcc807155e45db462d7ef2431f5ddda0d7273b700d05a67b271ceb1287ab',
      33320,
    ],
  ] as const
).map(([path, sha256, size]) => {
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
