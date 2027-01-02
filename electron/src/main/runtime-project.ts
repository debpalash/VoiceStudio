import { PACKAGE_STORE_RE } from './store-folder';
import {
  nvidiaDriverPresent,
  cudaOnlyPackages,
  windowsRocmSyncArgs,
  legacyNvidiaCard,
  primeLegacyNvidiaProbe,
} from '../../scripts/torch-variant.mjs';
import { setTimeout as delay } from 'node:timers/promises';
import { setupOutputIssue, withSystemCertificates } from './setup-output';
export { nvidiaDriverPresent, cudaOnlyPackages } from '../../scripts/torch-variant.mjs';
import { inspectRuntimeInterpreter } from './runtime-interpreter';
import { RuntimeLaunchRefusedError, runtimeLaunchRefusal } from './runtime-launch-refusal';
import { WINDOWS_ROCM_IMPORT_TIMEOUT_MS } from './runtime-probe';
import { RUNTIME_IMPORT_PROBE, lastImportAttempted } from './runtime-import-probe';
export { RUNTIME_IMPORT_PROBE, lastImportAttempted } from './runtime-import-probe';
import {
  windowsRocmSelected,
  windowsRocmStamp,
  windowsRocmReady,
  windowsRocmRecipeMatches,
  WINDOWS_ROCM_IMPORT_PREFIX,
  WINDOWS_ROCM_MODULE,
  RUNTIME_TORCH_MARKER,
  WINDOWS_ROCM_PYTHON_REQUEST,
} from './runtime-windows-rocm';
import { clearCtranslate2ExecutableStack } from '../../scripts/native-compat.mjs';
export { clearCtranslate2ExecutableStack } from '../../scripts/native-compat.mjs';
import { downloadProxyEnv } from './proxy-env';
import {
  DIRECTORY_RENAME,
  isTransientLock,
  renameWithRetry,
  retryTransient,
  type RenameRetryOptions,
} from './rename-retry';
import { downloadRuntimeInstaller } from './runtime-download';
import { asciiSafePthFiles } from './pth-ascii';
import {
  failedDownloadSource,
  pruneInterruptedUvDownloads,
  setupDownloadHosts,
} from './setup-downloads';
import { pinnedBuildToolArgs } from './build-tools';
import {
  AUTO_PYPI_INDEX,
  AUTO_PYPI_MIRROR,
  PYPI_FILES_ORIGIN,
  PYTORCH_FILES_MIRROR,
  PYTORCH_FILES_ORIGIN,
  mirrorLockUrls,
  normalizeLockHosts,
  pypiFilesMirror,
  pytorchFilesMirror,
  pytorchMirrorUrl,
  raceAutoPypiMirror,
  raceAutoPytorchMirror,
} from './pypi-mirror';
import { scrubText } from '../shared/utils/scrub';
import {
  clearPrefetchedWheels,
  httpsRangeTransport,
  localizeLockUrls,
  lockedWheels,
  hostMacVersion,
  planWheelPrefetch,
  prefetchConnections,
  prefetchWheels,
  PREFETCH_MIN_BYTES,
  PREFETCH_RETRY_MIN_BYTES,
  RangeUnsupportedError,
  wheelMatchesHost,
  type LockedWheel,
} from './wheel-prefetch';
import { fetchPythonArchive, pythonArchiveDir } from './python-prefetch';
import { installTorchOverlay, torchOverlayDir } from './torch-overlay-prefetch';
import { CUDNN8_WHEELS, fetchCudnn8Wheel } from './cudnn8-wheel';
import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import {
  chmod,
  cp,
  lstat,
  mkdir,
  readFile,
  readdir,
  readlink,
  realpath,
  rm,
  rmdir,
  stat,
  statfs,
  symlink,
  writeFile,
} from 'node:fs/promises';
import { dirname, isAbsolute, join, win32 } from 'node:path';
import { pipeline } from 'node:stream/promises';

// The web UI is not staged: the backend serves it straight from the app's
// resources via OMNIVOICE_FRONTEND_DIST, so it always matches this version.
const SOURCES = [
  'backend',
  'config',
  'omnivoice',
  'pyproject.toml',
  'uv.lock',
  'vendor/wheels',
  'scripts/windows-rocm-recipe.json',
  'scripts/smoke_windows_rocm.py',
  'README.md',
  'LICENSE',
];
export const UV_VERSION = '0.12.13';
export const CUDNN8_COMPAT_PIN = 'nvidia-cudnn-cu12==8.9.7.29';
export const ROCM_TORCH_INDEX = 'https://download.pytorch.org/whl/rocm7.1';
export const ROCM_TORCH_PINS = [
  'torch==2.10.0',
  'torchaudio==2.10.0',
  'torchvision==0.25.0',
] as const;
/**
 * `uv pip install` arguments that swap the main venv's torch stack for the
 * ROCm wheels.
 *
 * The ROCm index is an EXTRA index and only the torch packages are reinstalled.
 * With `--index-url` plus `--reinstall`, every dependency had to come from
 * PyTorch's index, which carries no Pillow 13, so the project's
 * `pillow>=13.0.0` override made the swap unsatisfiable and a ROCm install
 * never finished (#3158, #3418). The local tag comes from the index name
 * (`…/rocm7.1` → `+rocm7.1`), mirroring `sidecar_install._rocm_pin_args`; a
 * mirror without such a name keeps the bare pins, and the tagged build still
 * wins by PEP 440 ordering. Kept equal to `scripts/setup.py`.
 */
export function rocmTorchInstallArgs(index: string): string[] {
  const tail = index.replace(/\/+$/, '').split('/').pop() ?? '';
  const tag = /^rocm\d[\d.]*$/.test(tail) ? `+${tail}` : '';
  return [
    ...ROCM_TORCH_PINS.flatMap((pin) => ['--reinstall-package', pin.split('==')[0]!]),
    ...ROCM_TORCH_PINS.map((pin) => `${pin}${tag}`),
    '--extra-index-url',
    index,
    '--index-strategy',
    'unsafe-best-match',
  ];
}
/** Exits non-zero unless the installed torch is a ROCm (HIP) build. */
export const ROCM_TORCH_PROBE =
  "import torch, sys; sys.exit(0 if getattr(torch.version, 'hip', None) else 1)";
export const ROCM_TORCH_PROBE_FAILURE =
  'The ROCm setup installed a PyTorch build without ROCm support. Check that ' +
  'OMNIVOICE_TORCH_INDEX points at a ROCm wheel index, then run setup again.';
/**
 * Linux uses PyTorch's ROCm index; Windows x64 uses the shared AMD recipe.
 */
export function rocmTorchApplies(platform: NodeJS.Platform = process.platform): boolean {
  return platform !== 'darwin';
}
/** The user explicitly asked for ROCm torch AND this OS can have it. */
export function rocmTorchOptIn(platform: NodeJS.Platform = process.platform): boolean {
  return (
    process.env.OMNIVOICE_TORCH_VARIANT?.trim().toLowerCase() === 'rocm' &&
    rocmTorchApplies(platform)
  );
}
/**
 * CPU-only PyTorch for hosts without an NVIDIA driver. The lock pins the
 * `+cu128` build on Linux/Windows x64, whose wheels (plus ~15 `nvidia-*`
 * packages on Linux) are several GB a CPU-only machine can never use. These
 * pins mirror `backend/services/sidecar_install.py::_torch_pin_args` and are
 * kept equal to the `torch==` constraints in pyproject.toml by
 * tests/test_rocm_torch_pins_match_pyproject.py.
 */
export const CPU_TORCH_INDEX = 'https://download.pytorch.org/whl/cpu';
export const CPU_TORCH_PINS = [
  'torch==2.10.0+cpu',
  'torchaudio==2.10.0+cpu',
  'torchvision==0.25.0+cpu',
] as const;
export const CPU_TORCH_ARGS = [
  '--extra-index-url',
  CPU_TORCH_INDEX,
  '--index-strategy',
  'unsafe-best-match',
] as const;
/**
 * CUDA 12.6 PyTorch for NVIDIA cards below compute capability 7.0 (#4242). The
 * lock's cu128 build has no sm_50-sm_61 kernels (PyTorch dropped them in 2.8);
 * the cu126 builds keep them through PyTorch 2.14. Installed as an overlay like
 * the CPU build, so the lock and the Docker images stay on cu128. Pins are kept
 * equal to the `torch==` constraints in pyproject.toml by
 * tests/test_rocm_torch_pins_match_pyproject.py.
 */
export const LEGACY_CUDA_INDEX = 'https://download.pytorch.org/whl/cu126';
export const LEGACY_CUDA_PINS = [
  'torch==2.10.0+cu126',
  'torchaudio==2.10.0+cu126',
  'torchvision==0.25.0+cu126',
] as const;
export const LEGACY_CUDA_ARGS = [
  '--extra-index-url',
  LEGACY_CUDA_INDEX,
  '--index-strategy',
  'unsafe-best-match',
] as const;
/**
 * The same builds by hash, from PyTorch's index page. uv.lock has no cu126
 * entries, and where PyTorch's server is blocked that page cannot be read, so
 * a mirrored copy could not be checked without these.
 */
export const LEGACY_CUDA_WHEELS: readonly LockedWheel[] = [
  [
    'torch-2.10.0+cu126-cp311-cp311-manylinux_2_28_x86_64.whl',
    'a9a9ba3b2baf23c044499ffbcbed88e04b6e38b94189c7dc42dd2cfcdd8c55c0',
  ],
  [
    'torch-2.10.0+cu126-cp311-cp311-win_amd64.whl',
    '4749cd32e32ed55179ff2ff0407e0ae5077fe4d332bfa49258f4578d09eccb40',
  ],
  [
    'torchaudio-2.10.0+cu126-cp311-cp311-manylinux_2_28_x86_64.whl',
    '74e7a11f8f4bf2d13c32d99d277f79b68fd0f9ed6add64ed5ba5a19e9d28159a',
  ],
  [
    'torchaudio-2.10.0+cu126-cp311-cp311-win_amd64.whl',
    'd56484cdf67a6edd7b2c9d3411a0239207d467b9ebe1660c43c21597125b3dd1',
  ],
  [
    'torchvision-0.25.0+cu126-cp311-cp311-manylinux_2_28_x86_64.whl',
    '09a1c80106b4cbf750af8af4ef0cde98a03ddd963dcf0f843b89e03a061959ae',
  ],
  [
    'torchvision-0.25.0+cu126-cp311-cp311-win_amd64.whl',
    '3476ee36355960b9559beee84491b8bd3d062e63ef612dd84a54b3c127eaa5d8',
  ],
].map(([file, sha256]) => {
  const [name, version] = file!.split('-');
  return {
    name: name!,
    version: version!,
    filename: file!,
    sha256: sha256!,
    size: 0,
    url: `${LEGACY_CUDA_INDEX}/${encodeURIComponent(file!)}`,
  };
});
/** Why the last legacy-CUDA install fell back to CPU; read by the backend's GPU report. */
export const LEGACY_CUDA_FALLBACK_MARKER = '.runtime-torch-fallback';
export const LEGACY_CUDA_PROBE_PREFIX = 'VOICESTUDIO_LEGACY_CUDA_PROBE=';
/** Probe verdict when the NVIDIA driver library is installed but not on the loader path (#4765). */
const LIBCUDA_NOT_FOUND_LEAD =
  'the NVIDIA driver library libcuda.so.1 is not on the library search path';
export const LIBCUDA_NOT_FOUND = `${LIBCUDA_NOT_FOUND_LEAD} (on NixOS it is in /run/opengl-driver/lib)`;

/**
 * Beside the fallback marker: opaque fingerprints of each libcuda.so.1 on
 * LD_LIBRARY_PATH when it failed to load. Hashes, never paths, so no home
 * folder is written to disk.
 */
export const LIBCUDA_FALLBACK_SEEN = '.runtime-torch-fallback-libcuda';

/**
 * One fingerprint per libcuda.so.1 on LD_LIBRARY_PATH: its resolved file, size
 * and modification time. A driver update or a replaced library changes it (on
 * NixOS /run/opengl-driver points at a new store path), so it reads as new.
 */
async function libcudaFingerprints(env: NodeJS.ProcessEnv): Promise<string[]> {
  const found: string[] = [];
  for (const dir of (env.LD_LIBRARY_PATH ?? '').split(':').filter(Boolean)) {
    const file = join(dir, 'libcuda.so.1');
    const info = await stat(file).catch(() => null);
    if (!info?.isFile()) continue;
    const target = await realpath(file).catch(() => file);
    found.push(
      createHash('sha256')
        .update(`${target}\0${info.size}\0${info.mtimeMs}`)
        .digest('hex')
        .slice(0, 16),
    );
  }
  return found;
}

/**
 * True when the last setup fell back to CPU only because libcuda.so.1 could not
 * be loaded, and LD_LIBRARY_PATH now offers a copy setup did not already try
 * (#4765): a new folder, or a replaced or updated library. The runtime is then not ready, so setup reinstalls the
 * CUDA 12.6 build in the existing environment. A copy that was present and still
 * failed to load is remembered, so the same failure never forces another repair
 * and the CPU runtime stays usable.
 */
export async function libcudaFallbackResolved(
  project: string,
  env: NodeJS.ProcessEnv = process.env,
  platform: NodeJS.Platform = process.platform,
): Promise<boolean> {
  if (platform !== 'linux') return false;
  const reason = await readFile(join(project, LEGACY_CUDA_FALLBACK_MARKER), 'utf8').catch(() => '');
  if (!reason.startsWith(LIBCUDA_NOT_FOUND_LEAD)) return false;
  const seen = await readFile(join(project, LIBCUDA_FALLBACK_SEEN), 'utf8').then(
    (text) => new Set(text.split('\n').filter(Boolean)),
    () => new Set<string>(),
  );
  return (await libcudaFingerprints(env)).some((print) => !seen.has(print));
}
/**
 * Confirms the freshly installed cu126 torch can drive the card. Mirrors
 * backend/core/device_caps.py::cuda_build_covers (tests keep them equal) and never
 * raises: the verdict is printed as JSON.
 */
export const LEGACY_CUDA_PROBE = [
  'import json',
  "r = {'ok': False, 'reason': 'probe did not run'}",
  'def covers(arch, major, minor):',
  '    import re',
  '    dev = major * 10 + minor',
  '    for entry in arch:',
  "        m = re.match(r'^(sm|compute)_(\\d+)([a-z]?)$', str(entry).strip())",
  '        if not m:',
  '            continue',
  '        cc = int(m.group(2))',
  '        if m.group(3):',
  '            if cc == dev:',
  '                return True',
  '            continue',
  "        if m.group(1) == 'sm':",
  '            if cc // 10 == major and cc % 10 <= minor:',
  '                return True',
  '        elif cc <= dev:',
  '            return True',
  '    return False',
  'try:',
  '    import torch',
  "    if not getattr(torch.version, 'cuda', None):",
  "        r = {'ok': False, 'reason': 'the installed PyTorch has no CUDA support'}",
  '    elif not torch.cuda.is_available():',
  "        r = {'ok': False, 'reason': 'torch.cuda.is_available() is False (driver too old or no usable device)'}",
  // A driver the loader cannot find is not an old driver (#4765): NixOS keeps
  // libcuda.so.1 in /run/opengl-driver/lib, off the default search path.
  "        if __import__('sys').platform.startswith('linux'):",
  '            try:',
  "                __import__('ctypes').CDLL('libcuda.so.1')",
  '            except OSError:',
  "                r = {'ok': False, 'reason': " + JSON.stringify(LIBCUDA_NOT_FOUND) + '}',
  '    else:',
  '        arch = list(torch.cuda.get_arch_list())',
  '        bad = []',
  '        for i in range(torch.cuda.device_count()):',
  '            major, minor = torch.cuda.get_device_capability(i)',
  '            if not covers(arch, major, minor):',
  "                bad.append('sm_%d%d' % (major, minor))",
  "        r = {'ok': not bad, 'reason': ('no kernels for ' + ', '.join(bad) + ' in ' + ' '.join(arch)) if bad else ''}",
  'except Exception as exc:',
  "    r = {'ok': False, 'reason': type(exc).__name__ + ' while checking CUDA'}",
  "print('" + LEGACY_CUDA_PROBE_PREFIX + "' + json.dumps(r), flush=True)",
  'import os',
  'os._exit(0)',
].join('\n');
export function parseLegacyCudaProbe(output: string | void): { ok: boolean; reason: string } {
  const line = (output || '')
    .split(/\r?\n/)
    .findLast((candidate) => candidate.startsWith(LEGACY_CUDA_PROBE_PREFIX));
  if (!line) return { ok: false, reason: 'the CUDA check produced no result' };
  try {
    const parsed = JSON.parse(line.slice(LEGACY_CUDA_PROBE_PREFIX.length)) as {
      ok?: unknown;
      reason?: unknown;
    };
    return { ok: parsed.ok === true, reason: String(parsed.reason ?? '').slice(0, 300) };
  } catch {
    return { ok: false, reason: 'the CUDA check result was unreadable' };
  }
}

/**
 * Read the GPU's compute capability once, off the main thread, before any
 * variant resolution (resolveTorchVariant reads the primed cache). Only hosts
 * with an NVIDIA driver on a platform that can select cu126 spawn nvidia-smi.
 */
export async function primeTorchVariantProbe(
  platform: NodeJS.Platform = process.platform,
  arch: string = process.arch,
  hasNvidia: () => boolean = () => nvidiaDriverPresent(platform),
  prime: () => Promise<unknown> = () => primeLegacyNvidiaProbe(),
): Promise<void> {
  if (!cpuTorchApplies(platform, arch) || (platform === 'win32' && arch === 'arm64')) return;
  // `auto` and an empty value still reach the sync reader in resolveTorchVariant.
  const requested = process.env.OMNIVOICE_TORCH_VARIANT?.trim().toLowerCase();
  if (requested && requested !== 'auto') return;
  if (hasNvidia()) await prime();
}

/** Windows on ARM runs the x64 interpreter: PyTorch ships no win_arm64 torchaudio. */
export const WIN_ARM64_PYTHON_REQUEST = 'cpython-3.11-windows-x86_64';
export const RUNTIME_REPAIR_PACKAGES = ['torch', 'torchaudio', 'torchvision'] as const;
export const RUNTIME_NATIVE_IMPORT_PROBE = 'import torch, torchaudio, torchvision';
/**
 * The Visual C++ runtime the locked Windows wheels link against.
 *
 * `torchaudio/lib/libtorchaudio.pyd` imports `VCOMP140.DLL` (the MSVC OpenMP
 * runtime) and nothing else in the torch stack does: `torch_cpu.dll`,
 * `torch_cuda.dll` and `c10_cuda.dll` need only `MSVCP140.dll`,
 * `VCRUNTIME140.dll` and `VCRUNTIME140_1.dll`. A Windows install without the
 * OpenMP part of the "Microsoft Visual C++ 2015-2022 Redistributable (x64)"
 * therefore imports torch fine and then dies on torchaudio with
 * `FileNotFoundError: Could not find module '…libtorchaudio.pyd' (or one of
 * its dependencies)` (#3058).
 *
 * Reinstalling the wheels cannot supply a system library, so this class has
 * to be recognised instead of downloading gigabytes that cannot fix it.
 *
 * `onnxruntime` is the one locked wheel that also imports `MSVCP140_1.dll`. A
 * clean Windows 11 does not have it, and Windows then says only "The specified
 * module could not be found" (#5150).
 */
export const WINDOWS_TORCH_SYSTEM_LIBRARIES = [
  'msvcp140.dll',
  'msvcp140_1.dll',
  'vcruntime140.dll',
  'vcruntime140_1.dll',
  'vcomp140.dll',
] as const;
/** Marker the native diagnostic prints on stdout. */
export const NATIVE_DIAGNOSTIC_PREFIX = 'VOICESTUDIO_NATIVE_DIAGNOSTIC=';
/** Error code for "a system library the native extensions need is missing". */
export const MISSING_SYSTEM_LIBRARY_CODE = 'MISSING_SYSTEM_LIBRARY';
/** Error code for "the Visual C++ runtime this host loads is too old for the wheels". */
export const OUTDATED_SYSTEM_LIBRARY_CODE = 'OUTDATED_SYSTEM_LIBRARY';
/**
 * The oldest `MSVCP140.dll` that wheels built with Visual Studio 2022 17.10 or
 * later can run against. 17.10 made `std::mutex`'s constructor `constexpr`, so
 * a module built with it locks a mutex an older `MSVCP140.dll` never set up and
 * dies with an access violation (0xC0000005) instead of an ImportError.
 * sentencepiece 0.2.2's Windows wheel is built with MSVC 14.51 and imports
 * `_Mtx_lock` from `MSVCP140.dll`, so a Windows install whose system Visual C++
 * runtime predates 14.40 crashes on `import sentencepiece` with no traceback
 * (#3293, #2942). No Python wheel can update a system DLL.
 */
export const MIN_MSVCP140_VERSION = [14, 40] as const;
/** Windows exit status for an access violation, unsigned and signed. */
const ACCESS_VIOLATION_EXIT_CODES = new Set<unknown>([3221225477, -1073741819]);
/**
 * Python's `OSError: [WinError 1114]` from torch's own DLL loader (#4230).
 *
 * `torch/__init__.py` re-raises it as "Error loading ...\\torch\\lib\\c10.dll or one of
 * its dependencies". A DLL initialization routine fails in `c10.dll` when the
 * Visual C++ runtime it initialises against is too old or damaged; reinstalling
 * the wheels cannot change a system library.
 */
/** Error code for a torch DLL that would not initialise when the cause is not established. */
export const TORCH_DLL_INIT_FAILED_CODE = 'TORCH_DLL_INIT_FAILED';
// One line, no distance limit: a long custom runtime path must still match (#4230).
const TORCH_DLL_INIT_FAILED = /WinError 1114[^\r\n]*\btorch[\\/]+lib[\\/]+\w+\.dll/i;
function importFailure(error: unknown): Error {
  const failure = error as { code?: unknown; message?: unknown; stdout?: unknown } | null;
  const module = lastImportAttempted(failure?.stdout);
  if (!module) return error instanceof Error ? error : new Error(String(error));
  return Object.assign(
    new Error(`${String(failure?.message)}; the import check stopped while importing "${module}"`),
    { code: failure?.code, stdout: failure?.stdout },
  );
}
const RUNTIME_SCHEMA = 'electron-runtime-v2-cudnn8';
const CUDNN8_PROBE_PREFIX = 'VOICESTUDIO_CUDNN8_PROBE=';
/** Shared by the install preflight and the first-run status shown before setup. */
export function runtimeRequiredGib(
  platform: NodeJS.Platform = process.platform,
  variant?: TorchVariant,
): number {
  if (variant === undefined) {
    try {
      variant = resolveTorchVariant(process.env, platform).variant;
    } catch {
      // Status estimates must remain readable for unsupported overrides. Installation
      // still validates the actual selection before calling this helper.
      variant = 'default';
    }
  }
  // macOS has no CUDA wheels; CPU installs also keep a smaller uv cache copy.
  return platform === 'darwin' || variant === 'cpu' ? 5 : 9;
}
export type RuntimePhase = 'checking' | 'downloading_uv' | 'installing_deps' | 'verifying';
export type RuntimeRegion = 'auto' | 'global' | 'china' | 'russia' | 'restricted';
const CANARY_TIMEOUT_MS = 60_000;

export type RuntimeRunner = (
  command: string,
  args: string[],
  cwd: string,
  env?: NodeJS.ProcessEnv,
  /** `quiet`: capture stdout and stderr together and keep them out of the setup log. */
  options?: { timeoutMs: number; quiet?: boolean },
) => Promise<string | void>;

const PYTHON_DOWNLOAD_MIRROR =
  'https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download';
/** The same GitHub proxy, as a prefix for any github.com release-asset URL. */
export const GITHUB_RELEASE_PROXY = `${new URL(PYTHON_DOWNLOAD_MIRROR).origin}/`;

/**
 * Route the lock's GitHub release-asset artifacts (packages that exist only as
 * GitHub release wheels, such as kittentts and en-core-web-sm) through
 * `proxy` (#4502). Only the URL prefix changes; every sha256 stays pinned, and
 * other hosts are untouched.
 */
export function mirrorGithubReleaseUrls(lock: string, proxy: string): string {
  return lock.replace(
    /(\burl = ")(https:\/\/github\.com\/[^/"]+\/[^/"]+\/releases\/download\/)/g,
    (_match, prefix: string, url: string) => `${prefix}${proxy}${url}`,
  );
}

/**
 * The GitHub proxy for this setup's locked GitHub wheels: set exactly when the
 * managed Python also downloads through it (a restricted region, or Auto after
 * GitHub failed). A user-set `UV_PYTHON_INSTALL_MIRROR` keeps GitHub direct.
 */
export function githubReleaseProxy(env: NodeJS.ProcessEnv): string | null {
  return env.UV_PYTHON_INSTALL_MIRROR === PYTHON_DOWNLOAD_MIRROR ? GITHUB_RELEASE_PROXY : null;
}

async function probeLatency(url: string, signal: AbortSignal): Promise<number | null> {
  const started = performance.now();
  try {
    const response = await fetch(url, {
      method: 'HEAD',
      redirect: 'follow',
      signal: AbortSignal.any([signal, AbortSignal.timeout(4_000)]),
    });
    return response.ok ? performance.now() - started : null;
  } catch {
    return null;
  }
}

async function effectiveRegion(region: RuntimeRegion, signal: AbortSignal): Promise<RuntimeRegion> {
  if (region !== 'auto') return region;
  const [direct, mirror] = await Promise.all([
    probeLatency('https://github.com', signal),
    probeLatency(`${new URL(PYTHON_DOWNLOAD_MIRROR).origin}/https://github.com`, signal),
  ]);
  if (direct !== null && (mirror === null || mirror * 5 > direct * 4)) return 'global';
  return 'restricted';
}

export function runtimeDownloadEnv(effective: RuntimeRegion): NodeJS.ProcessEnv {
  return {
    // Silence, not total time: a slow download that keeps moving never hits it.
    // Below DOWNLOAD_ABORT_MS, so uv retries the one dead connection before
    // the stall guard stops every download.
    UV_HTTP_TIMEOUT: process.env.UV_HTTP_TIMEOUT || '60',
    UV_HTTP_CONNECT_TIMEOUT: process.env.UV_HTTP_CONNECT_TIMEOUT || '30',
    UV_HTTP_RETRIES: process.env.UV_HTTP_RETRIES || '5',
    ...(effective === 'china' && !process.env.UV_DEFAULT_INDEX
      ? { UV_DEFAULT_INDEX: process.env.UV_INDEX_URL || AUTO_PYPI_INDEX }
      : {}),
    ...(['china', 'russia', 'restricted'].includes(effective) &&
    !process.env.UV_PYTHON_INSTALL_MIRROR
      ? { UV_PYTHON_INSTALL_MIRROR: PYTHON_DOWNLOAD_MIRROR }
      : {}),
  };
}

export function runtimePython(root: string, platform = process.platform): string {
  return platform === 'win32'
    ? join(root, '.venv', 'Scripts', 'python.exe')
    : join(root, '.venv', 'bin', 'python');
}

export type TorchVariant = 'default' | 'cpu' | 'rocm' | 'cu126';
export interface TorchChoice {
  variant: TorchVariant;
  /** True when pinned via OMNIVOICE_TORCH_VARIANT; false when inferred from the host. */
  explicit: boolean;
}

/** Linux/Windows x64 (and Windows on ARM, via emulation) are where the lock selects CUDA wheels. */
export function cpuTorchApplies(platform: NodeJS.Platform, arch: string): boolean {
  return (
    (platform === 'linux' && arch === 'x64') ||
    (platform === 'win32' && (arch === 'x64' || arch === 'arm64'))
  );
}

/**
 * Pick the PyTorch flavour to install. `OMNIVOICE_TORCH_VARIANT` =
 * `cuda` | `cpu` | `rocm` | `auto` (default). Auto installs the CPU build on
 * Linux/Windows x64 hosts with no NVIDIA driver (no multi-GB CUDA download) and
 * always on Windows on ARM; every other host keeps the lock's default wheels
 * (macOS: PyPI MPS/CPU, Linux arm64: PyPI CPU). NVIDIA hosts whose cards are all
 * below compute capability 7.0 get the CUDA 12.6 build (`cu126`) instead.
 */
export function resolveTorchVariant(
  env: NodeJS.ProcessEnv = process.env,
  platform: NodeJS.Platform = process.platform,
  arch: string = process.arch,
  hasNvidia: () => boolean = () => nvidiaDriverPresent(platform),
  legacyNvidia: () => boolean = () => legacyNvidiaCard().legacy,
): TorchChoice {
  const raw = env.OMNIVOICE_TORCH_VARIANT?.trim().toLowerCase() ?? '';
  windowsRocmSelected(raw, platform, arch);
  if (raw === 'rocm' && rocmTorchApplies(platform)) return { variant: 'rocm', explicit: true };
  if (raw === 'cuda' || raw === 'default') return { variant: 'default', explicit: true };
  if (raw === 'cpu') {
    return { variant: cpuTorchApplies(platform, arch) ? 'cpu' : 'default', explicit: true };
  }
  if (!cpuTorchApplies(platform, arch)) return { variant: 'default', explicit: false };
  if (platform === 'win32' && arch === 'arm64') return { variant: 'cpu', explicit: false };
  if (!hasNvidia()) return { variant: 'cpu', explicit: false };
  // Pre-Volta cards (GTX 900/1000) need the cu126 wheels (#4242). An explicit
  // `cuda` request above keeps the lock's cu128 build as the opt-out.
  return { variant: legacyNvidia() ? 'cu126' : 'default', explicit: false };
}

/** uv's download cache: beside the replaceable project, so retries reuse finished wheels. */
export function runtimeUvCache(project: string): string {
  return join(project, '..', '.uv-cache');
}

/** Package to the host its wheel downloads from in this install, for the setup screen (#3411). */
export async function runtimeDownloadHosts(
  bundle: string,
  platform: NodeJS.Platform = process.platform,
  arch: string = process.arch,
  /** Host serving the PyPI-hosted wheels: a regional mirror (#3444) or the origin. */
  pypiHost: string = new URL(PYPI_FILES_ORIGIN).host,
  /** Host serving the PyTorch wheels when it is not PyTorch's own server. */
  torchHost?: string,
): Promise<Map<string, string>> {
  const lock = await readFile(join(bundle, 'uv.lock'), 'utf8');
  const rocm = resolveTorchVariant(process.env, platform, arch).variant === 'rocm';
  // Windows selects one of two AMD sources after inspecting the GPU; both
  // are possible here because the setup progress map is built before that probe.
  const rocmHost =
    platform === 'win32'
      ? 'repo.radeon.com / stable.repo.amd.com'
      : new URL(process.env.OMNIVOICE_TORCH_INDEX || ROCM_TORCH_INDEX).host;
  const hosts = setupDownloadHosts(lock, {
    pytorchIndex: cpuTorchApplies(platform, arch),
    overrides: rocm
      ? Object.fromEntries(ROCM_TORCH_PINS.map((pin) => [pin.split(/[=<>!~]/)[0]!, rocmHost]))
      : undefined,
  });
  // A regional mirror serves the PyPI-hosted wheels (#3444); other hosts stay.
  const origin = new URL(PYPI_FILES_ORIGIN).host;
  if (pypiHost !== origin) {
    for (const [name, host] of hosts) if (host === origin) hosts.set(name, pypiHost);
  }
  if (torchHost) {
    const own = new URL(PYTORCH_FILES_ORIGIN).host;
    for (const [name, host] of hosts) if (host === own) hosts.set(name, torchHost);
  }
  return hosts;
}

/** Python request for a fresh venv; Windows on ARM needs the emulated x64 build. */
export function managedPythonRequest(
  platform: NodeJS.Platform = process.platform,
  arch: string = process.arch,
): string {
  if (windowsRocmSelected(undefined, platform, arch)) return WINDOWS_ROCM_PYTHON_REQUEST;
  return platform === 'win32' && arch === 'arm64' ? WIN_ARM64_PYTHON_REQUEST : '3.11';
}

async function dependencyStamp(
  bundle: string,
  variant: TorchVariant = resolveTorchVariant().variant,
): Promise<string> {
  const hash = createHash('sha256');
  hash.update(RUNTIME_SCHEMA);
  if (variant === 'rocm') hash.update(':torch=rocm');
  if (variant === 'cpu') hash.update(':torch=cpu');
  if (variant === 'cu126') hash.update(':torch=cu126');
  if (windowsRocmSelected(variant)) hash.update(await windowsRocmStamp(bundle));
  for (const file of ['pyproject.toml', 'uv.lock']) hash.update(await readFile(join(bundle, file)));
  return hash.digest('hex');
}

/**
 * Whether the ready marker names a build this bundle accepts; null when that
 * cannot be established (no marker, unreadable marker or bundle).
 */
export async function runtimeStampAccepted(
  bundle: string,
  project: string,
): Promise<boolean | null> {
  try {
    const marker = await readFile(join(project, RUNTIME_READY_MARKER), 'utf8');
    return (await acceptedStamps(bundle)).includes(marker);
  } catch {
    return null;
  }
}

/**
 * Markers proving the installed environment fits this host's torch flavour.
 * An inferred CPU choice also accepts a pre-existing default (CUDA) environment:
 * it runs fine on CPU and must not be discarded just because this version learned
 * to pick a smaller download. The reverse is not true: a CPU environment on a
 * host that has since gained an NVIDIA driver is stale and needs reinstalling.
 */
async function acceptedStamps(bundle: string): Promise<string[]> {
  const choice = resolveTorchVariant();
  const stamps = [await dependencyStamp(bundle, choice.variant)];
  if (choice.variant === 'cpu' && !choice.explicit) {
    stamps.push(await dependencyStamp(bundle, 'default'));
  }
  return stamps;
}

/** How the cuDNN 8 wheel is fetched and reported (#4901). */
type Cudnn8Downloads = Pick<MirrorReporter, 'log' | 'transfer'> & {
  mirror?: string | null;
  fallbackMirror?: string | null;
};

interface Cudnn8Probe {
  device: 'cuda' | 'hip' | 'none' | 'unknown';
  sitePackages: string;
}

function parseCudnn8Probe(output: string | void): Cudnn8Probe | null {
  if (!output) return null;
  const line = output
    .split(/\r?\n/)
    .findLast((candidate) => candidate.startsWith(CUDNN8_PROBE_PREFIX));
  if (!line) return null;
  try {
    const parsed = JSON.parse(line.slice(CUDNN8_PROBE_PREFIX.length)) as Partial<Cudnn8Probe>;
    return ['cuda', 'hip', 'none', 'unknown'].includes(parsed.device ?? '') &&
      typeof parsed.sitePackages === 'string' &&
      parsed.sitePackages.length > 0
      ? (parsed as Cudnn8Probe)
      : null;
  } catch {
    return null;
  }
}

async function hasCudnn8Libraries(compatDir: string): Promise<boolean> {
  const libDir = join(compatDir, 'nvidia', 'cudnn', process.platform === 'win32' ? 'bin' : 'lib');
  const names = await readdir(libDir).catch(() => [] as string[]);
  return (
    names.filter((name) =>
      process.platform === 'win32'
        ? name.startsWith('cudnn') && name.endsWith('64_8.dll')
        : name.startsWith('libcudnn') && name.endsWith('.so.8'),
    ).length >= 5
  );
}

async function ensureCudnn8Compat(
  uv: string,
  project: string,
  run: RuntimeRunner,
  env: NodeJS.ProcessEnv,
  signal: AbortSignal,
  variant: TorchVariant,
  downloads: Cudnn8Downloads,
): Promise<void> {
  if (process.platform === 'darwin') return;
  const python = runtimePython(project);
  const script = [
    'import json, sysconfig',
    // CPU and ROCm installs cannot need CUDA compatibility libraries. Avoid
    // importing native Torch just to rediscover that fact (#2942), while still
    // finding site-packages for the Linux executable-stack repair below.
    ...(variant === 'default' || variant === 'cu126'
      ? [
          "device = 'unknown'",
          'try:',
          '    import torch',
          "    device = 'hip' if getattr(torch.version, 'hip', None) else ('cuda' if torch.cuda.is_available() else 'none')",
          'except Exception:',
          '    pass',
        ]
      : [`device = '${variant === 'rocm' ? 'hip' : 'none'}'`]),
    `print('${CUDNN8_PROBE_PREFIX}' + json.dumps({'device': device, 'sitePackages': sysconfig.get_paths()['purelib']}), flush=True)`,
    // Skip interpreter teardown: unloading native Torch/CUDA DLLs at exit is
    // where Windows access violations (0xC0000005) surface after the result
    // has already been printed (#2942).
    'import os',
    'os._exit(0)',
  ].join('\n');
  // The probe is advisory. A native crash inside it must never abort runtime
  // setup: fall back to "no CUDA compat libraries needed" and let the real
  // import verification below decide whether the runtime works.
  let probeOutput: string | void;
  try {
    probeOutput = await run(python, ['-c', script], project, env);
  } catch (error) {
    signal.throwIfAborted();
    probeOutput = (error as { stdout?: string }).stdout;
    if (!parseCudnn8Probe(probeOutput)) return;
  }
  const probe = parseCudnn8Probe(probeOutput);
  signal.throwIfAborted();
  if (!probe) return;
  await clearCtranslate2ExecutableStack(probe.sitePackages);
  signal.throwIfAborted();
  // A partial download is only worth keeping while this host still needs it.
  const discardDownload = () =>
    rm(cudnn8DownloadDir(project), { recursive: true, force: true }).catch(() => undefined);
  if (probe.device !== 'cuda') {
    if (probe.device !== 'unknown') await discardDownload();
    return;
  }
  const compatDir = join(probe.sitePackages, 'cudnn8_compat');
  if (await hasCudnn8Libraries(compatDir)) {
    await discardDownload();
    return;
  }
  try {
    await installCudnn8Compat(uv, project, compatDir, run, env, signal, downloads);
    signal.throwIfAborted();
    if (!(await hasCudnn8Libraries(compatDir))) {
      throw new Error('CUDA transcription compatibility libraries did not install completely.');
    }
    await discardDownload();
  } catch (error) {
    signal.throwIfAborted();
    // Only CTranslate2 (WhisperX, faster-whisper) on CUDA needs these, and the
    // backend probes for them before using the GPU (backend/core/cudnn8.py), so
    // their absence must not cost the user the whole runtime (#4901).
    const why = scrubText(errorSummary(error));
    downloads.log?.(
      `Could not add the cuDNN 8 libraries (${why}). Setup continues: transcription does not use ` +
        'the NVIDIA GPU until they are added. They are fetched the next time setup or repair ' +
        'runs; docs/install/troubleshooting.md (cuDNN) shows how to add them by hand.',
    );
  }
}

/** Fetch the pinned wheel with the stall guards, then let uv unpack the local file. */
async function installCudnn8Compat(
  uv: string,
  project: string,
  compatDir: string,
  run: RuntimeRunner,
  env: NodeJS.ProcessEnv,
  signal: AbortSignal,
  { log, transfer, mirror, fallbackMirror }: Cudnn8Downloads,
): Promise<void> {
  const install = (source: string, installEnv: NodeJS.ProcessEnv = env) =>
    run(
      uv,
      // prettier-ignore
      ['pip', 'install', '--no-deps', '--target', compatDir, '--python', runtimePython(project), source],
      project,
      installEnv,
    );
  const artifact = CUDNN8_WHEELS[`${process.platform}-${process.arch}`];
  if (!artifact) throw new Error(`No cuDNN 8 build for ${process.platform}-${process.arch}`);
  let wheelPath: string;
  try {
    wheelPath = await fetchCudnn8Wheel(artifact, cudnn8DownloadDir(project), {
      env,
      signal,
      mirror,
      fallbackMirror,
      log,
      transfer,
    });
  } catch (error) {
    signal.throwIfAborted();
    // A proxy that strips byte ranges, or a user's own index, can still deliver
    // it through uv. A long read timeout is what hid the stall.
    if (
      !(error instanceof RangeUnsupportedError) &&
      !process.env.UV_INDEX_URL &&
      !process.env.UV_DEFAULT_INDEX
    )
      throw error;
    await install(CUDNN8_COMPAT_PIN, { ...env, UV_HTTP_TIMEOUT: '60' });
    return;
  }
  await install(wheelPath);
}

function buildToolDir(project: string): string {
  return join(project, '..', '.tmp', 'build-tools');
}

/** Beside the runtime so a later attempt resumes it; `.tmp` is already a runtime entry. */
function cudnn8DownloadDir(project: string): string {
  return join(project, '..', '.tmp', 'cudnn8-wheel');
}

/** The CPU or Linux ROCm PyTorch now installed, verified or not. */
const TORCH_OVERLAY_MARKER = '.runtime-torch-overlay';
export const RUNTIME_INSTALLING_MARKER = '.runtime-installing';
export const RUNTIME_READY_MARKER = '.runtime-ready';

/**
 * What the install marker says about the project.
 *
 * `installRuntime` writes `.runtime-installing` first and `.runtime-ready` only
 * after the final import verification, so a ready marker written AFTER the
 * install marker proves that install finished. A marker that survived anyway
 * (a removal Windows refused while a scanner held the file, a quit between the
 * last two writes) is stale: trusting it sent a finished 16 GB runtime back to
 * "Resume interrupted download" (#3475). A stale marker is removed best-effort.
 */
async function installMarkerState(project: string): Promise<'none' | 'active' | 'unknown'> {
  const markerPath = join(project, RUNTIME_INSTALLING_MARKER);
  let marker;
  try {
    marker = await stat(markerPath);
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'ENOENT' ? 'none' : 'unknown';
  }
  const ready = await stat(join(project, RUNTIME_READY_MARKER)).catch(() => null);
  if (ready?.isFile() && ready.mtimeMs >= marker.mtimeMs) {
    await rm(markerPath, { force: true }).catch(() => undefined);
    return 'none';
  }
  return marker.isFile() ? 'active' : 'unknown';
}

async function runtimeIncomplete(project: string): Promise<boolean> {
  return (await installMarkerState(project)) !== 'none';
}

/** True only when a prior explicit runtime install stopped before it finished. */
export async function runtimeInstallInterrupted(project: string): Promise<boolean> {
  return (await installMarkerState(project)) === 'active';
}

/**
 * How long the import probe may run before it is declared inconclusive. A cold
 * `import torch, torchaudio, torchvision` is dominated by disk and antivirus
 * scanning of hundreds of MB of native libraries, not by the CPU: a first
 * launch after install on a spinning disk or a scanner-contended Windows host
 * routinely needs 40-90 s, so the old 30 s ceiling declared healthy runtimes
 * broken (#2445, #2465).
 */
export const RUNTIME_PROBE_TIMEOUT_MS = 180_000;

/** Node marks an `execFile` that exceeded `timeout` as killed by its signal. */
function probeTimedOut(error: unknown): boolean {
  const failure = error as { killed?: boolean; signal?: string | null } | null;
  return Boolean(failure?.killed && failure.signal);
}

/**
 * Check the selected interpreter locally before trusting runtime metadata.
 *
 * Only a probe that actually FAILED (a missing module, a bad DLL, an
 * interpreter that will not start) proves the runtime broken. A probe that was
 * still importing when the generous ceiling expired proves only that this host
 * is slow, so it is inconclusive and the runtime is trusted: treating "slow" as
 * "broken" is what sent working installs back to the multi-GB setup screen, or
 * reported "environment missing or incomplete" for an intact one. If the
 * interpreter really is wedged the backend launch that follows fails with the
 * process's own output and the startup budget, which is a far better diagnostic
 * than a silent false negative here.
 */
/**
 * The line that says WHY the import probe failed: Python's final exception
 * line (`ModuleNotFoundError: No module named 'sentencepiece'`, `ImportError:
 * DLL load failed ...`), or the launch error when the interpreter never ran.
 * Without it a source checkout only learned "missing or incomplete" and could
 * not tell an unfinished setup from one import that keeps failing (#2555).
 */
export function probeFailureDetail(error: unknown, stderr: unknown): string {
  const lines = String(stderr ?? '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const failure = error as { code?: unknown; message?: unknown } | null;
  const detail =
    lines.at(-1) ??
    (typeof failure?.code === 'string'
      ? `the interpreter could not be started (${failure.code})`
      : String(failure?.message ?? 'unknown error').split('\n')[0]);
  return scrubText(detail).slice(0, 300);
}

export async function runtimeDependenciesReady(
  project: string,
  onFailure?: (detail: string) => void,
): Promise<boolean> {
  let windowsRocm: boolean;
  try {
    windowsRocm = windowsRocmSelected();
  } catch (error) {
    // ROCm requested on a host that cannot run it (Windows ARM64): not ready,
    // with the reason, instead of a rejected readiness check.
    onFailure?.(error instanceof Error ? error.message : String(error));
    return false;
  }
  if (windowsRocm && !(await windowsRocmReady(project, onFailure))) return false;
  const env: NodeJS.ProcessEnv = { ...process.env };
  delete env.PYTHONHOME;
  delete env.PYTHONPATH;
  env.HF_HUB_OFFLINE = '1';
  env.TRANSFORMERS_OFFLINE = '1';
  env.PYTHONNOUSERSITE = '1';
  return new Promise((resolve, reject) => {
    const python = runtimePython(project);
    const complete = (error: unknown, stdout = '', stderr = '') => {
      const refusal = runtimeLaunchRefusal(python, error);
      if (refusal) {
        reject(refusal);
        return;
      }
      const ready = !error || (!windowsRocm && probeTimedOut(error));
      if (!ready) {
        const module = lastImportAttempted(stdout);
        const detail = probeFailureDetail(error, stderr);
        onFailure?.(module && !stderr.trim() ? `${detail} (importing ${module})` : detail);
      }
      resolve(ready);
    };
    try {
      execFile(
        python,
        ['-c', (windowsRocm ? WINDOWS_ROCM_IMPORT_PREFIX : '') + RUNTIME_IMPORT_PROBE],
        {
          cwd: project,
          windowsHide: true,
          timeout: RUNTIME_PROBE_TIMEOUT_MS,
          maxBuffer: 256 * 1024,
          env,
        },
        complete,
      );
    } catch (error) {
      const refusal = runtimeLaunchRefusal(python, error);
      if (refusal) reject(refusal);
      else if ((error as NodeJS.ErrnoException)?.code === 'ENOENT') complete(error);
      else reject(error);
    }
  });
}

/**
 * What the failed native import was actually caused by.
 *
 * `extensionPresent` tells a missing wheel apart from a wheel that is there
 * but cannot be loaded; `missingSystemLibraries` names the system libraries
 * the extension links against that this host does not have.
 */
export interface NativeRuntimeDiagnosis {
  /** System libraries the torch extensions need that this host cannot load. */
  missingSystemLibraries: string[];
  /** The torchaudio native extension exists in the environment. */
  extensionPresent: boolean;
  /** The `MSVCP140.dll` the interpreter loads, when Windows could report it. */
  msvcp140?: { path: string; version: string } | null;
  /** The interpreter the environment is based on. Windows looks for its libraries beside it. */
  baseExecutable?: string | null;
}

const EMPTY_DIAGNOSIS: NativeRuntimeDiagnosis = {
  missingSystemLibraries: [],
  extensionPresent: true,
  msvcp140: null,
};

/**
 * Report what a failed `import torchaudio` was caused by.
 *
 * The check runs in the environment's own interpreter, so it sees the same
 * DLL search path the backend will use. Windows-only questions (the Visual
 * C++ runtime) are answered there; every other platform reports nothing
 * missing and keeps the reinstall path.
 */
export const RUNTIME_NATIVE_DIAGNOSTIC_PROBE = [
  'import ctypes, json, os, sys, sysconfig',
  `libraries = ${JSON.stringify([...WINDOWS_TORCH_SYSTEM_LIBRARIES])}`,
  'missing = []',
  'msvcp = None',
  "if sys.platform == 'win32':",
  '    for name in libraries:',
  '        try:',
  '            ctypes.CDLL(name)',
  '        except OSError:',
  '            missing.append(name)',
  '    purelib = sysconfig.get_paths()["purelib"]',
  '    extension = os.path.join(purelib, "torchaudio", "lib", "libtorchaudio.pyd")',
  '    present = os.path.isfile(extension)',
  // Which MSVCP140.dll this interpreter actually loads, and its file version:
  // an outdated system copy crashes newer C++ wheels without a traceback (#3293).
  '    try:',
  '        from ctypes import wintypes',
  '        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)',
  '        kernel32.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, wintypes.DWORD]',
  '        path_buffer = ctypes.create_unicode_buffer(32768)',
  '        if kernel32.GetModuleFileNameW(ctypes.WinDLL("msvcp140.dll")._handle, path_buffer, 32768):',
  '            path = path_buffer.value',
  '            version_dll = ctypes.WinDLL("version")',
  '            size = version_dll.GetFileVersionInfoSizeW(path, None)',
  '            data = ctypes.create_string_buffer(size)',
  '            block = ctypes.c_void_p()',
  '            length = wintypes.UINT()',
  '            if size and version_dll.GetFileVersionInfoW(path, 0, size, data) and version_dll.VerQueryValueW(data, "\\\\", ctypes.byref(block), ctypes.byref(length)):',
  '                fixed = ctypes.cast(block, ctypes.POINTER(wintypes.DWORD * 4)).contents',
  '                msvcp = {"path": path, "version": "%d.%d.%d.%d" % (fixed[2] >> 16, fixed[2] & 0xFFFF, fixed[3] >> 16, fixed[3] & 0xFFFF)}',
  '    except Exception:',
  '        msvcp = None',
  'else:',
  '    present = True',
  `print(${JSON.stringify(NATIVE_DIAGNOSTIC_PREFIX)} + json.dumps({"missing_system_libraries": missing, "extension_present": present, "msvcp140": msvcp, "base_executable": sys._base_executable}))`,
].join('\n');

/** Read the diagnostic marker out of the probe's output. */
export function parseNativeDiagnosis(output: string | void): NativeRuntimeDiagnosis | null {
  if (!output) return null;
  const line = output
    .split(/\r?\n/)
    .findLast((candidate) => candidate.startsWith(NATIVE_DIAGNOSTIC_PREFIX));
  if (!line) return null;
  try {
    const parsed = JSON.parse(line.slice(NATIVE_DIAGNOSTIC_PREFIX.length)) as {
      missing_system_libraries?: unknown;
      extension_present?: unknown;
      msvcp140?: { path?: unknown; version?: unknown } | null;
      base_executable?: unknown;
    };
    const msvcp = parsed.msvcp140;
    return {
      missingSystemLibraries: Array.isArray(parsed.missing_system_libraries)
        ? parsed.missing_system_libraries.filter(
            (name): name is string => typeof name === 'string' && name.length > 0,
          )
        : [],
      extensionPresent: parsed.extension_present !== false,
      msvcp140:
        msvcp && typeof msvcp.path === 'string' && typeof msvcp.version === 'string'
          ? { path: msvcp.path, version: msvcp.version }
          : null,
      baseExecutable: typeof parsed.base_executable === 'string' ? parsed.base_executable : null,
    };
  } catch {
    return null;
  }
}

/**
 * Ask the environment why its native extensions would not load.
 *
 * A diagnostic that cannot run is not evidence of anything: the caller then
 * keeps the reinstall path, which is the safe default.
 */
export async function diagnoseNativeRuntime(
  project: string,
  run: RuntimeRunner,
): Promise<NativeRuntimeDiagnosis> {
  let output: string | void;
  try {
    output = await run(runtimePython(project), ['-c', RUNTIME_NATIVE_DIAGNOSTIC_PROBE], project);
  } catch {
    return EMPTY_DIAGNOSIS;
  }
  return parseNativeDiagnosis(output) ?? EMPTY_DIAGNOSIS;
}

/**
 * Copy the Visual C++ libraries this host lacks beside setup's private Python.
 *
 * The Windows installer already ships the x64 redistributable next to the GGUF
 * worker (#2780). Python loads libraries from the folder of its base
 * executable, not from PATH. Only a file that matches the shipped checksums is
 * copied, and never into a Python that setup did not install.
 */
export async function supplyBundledLibraries(
  bundle: string,
  managedRoot: string,
  diagnosis: NativeRuntimeDiagnosis,
): Promise<boolean> {
  if (!diagnosis.baseExecutable) return false;
  const home = dirname(await realpath(diagnosis.baseExecutable));
  if (dirname(home) !== (await realpath(managedRoot))) return false;
  const bin = join(bundle, 'bin');
  const manifest = (await readFile(join(bin, 'checksums.sha256'), 'utf8')).split(/\r?\n/);
  let supplied = false;
  for (const name of WINDOWS_TORCH_SYSTEM_LIBRARIES) {
    const outdated = name === 'msvcp140.dll' && msvcp140Outdated(diagnosis.msvcp140?.version);
    if (!outdated && !diagnosis.missingSystemLibraries.includes(name)) continue;
    const bytes = await readFile(join(bin, name)).catch(() => null);
    if (!bytes) continue;
    const hash = createHash('sha256').update(bytes).digest('hex');
    if (!manifest.includes(`${hash}  ${name}`)) continue;
    // Never replace the interpreter's own files. One that exists must not stop the
    // others. An interrupted copy must not look finished, or Retry would keep it.
    const target = join(home, name);
    if (await lstat(target).catch(() => null)) continue;
    const partial = `${target}.${randomUUID()}.tmp`;
    const written = await writeFile(partial, bytes)
      .then(() => renameWithRetry(partial, target))
      .then(
        () => true,
        () => false,
      );
    if (!written) await rm(partial, { force: true }).catch(() => undefined);
    supplied ||= written;
  }
  return supplied;
}

/** Supply missing Windows libraries before gigabytes are downloaded, or say which ones to install. */
async function checkWindowsLibraries(
  bundle: string,
  python: string,
  project: string,
  env: NodeJS.ProcessEnv,
  run: RuntimeRunner,
  signal: AbortSignal,
  log?: (line: string) => void,
): Promise<void> {
  if (process.platform !== 'win32') return;
  const probe = async () => {
    const output = await run(python, ['-c', RUNTIME_NATIVE_DIAGNOSTIC_PROBE], project, env, {
      quiet: true,
      timeoutMs: CANARY_TIMEOUT_MS,
    }).catch(() => undefined);
    signal.throwIfAborted();
    return parseNativeDiagnosis(output);
  };
  const diagnosis = await probe();
  if (
    !diagnosis ||
    (!diagnosis.missingSystemLibraries.length && !msvcp140Outdated(diagnosis.msvcp140?.version))
  )
    return;
  // Source checkouts have no bundled libraries. Check again after even a partial
  // copy, so the message names only what is still missing.
  const supplied = await supplyBundledLibraries(
    bundle,
    env.UV_PYTHON_INSTALL_DIR!,
    diagnosis,
  ).catch(() => false);
  if (supplied) log?.('Supplied the Windows libraries that come with VoiceStudio.');
  const { missingSystemLibraries } = (supplied && (await probe())) || diagnosis;
  if (missingSystemLibraries.length) throw missingSystemLibraryError(missingSystemLibraries);
}

/** The error a missing system library produces: nothing to reinstall, a fix to apply. */
export function missingSystemLibraryError(libraries: readonly string[]): Error {
  return Object.assign(
    new Error(
      `This Windows system is missing ${libraries.join(', ')}, which the voice engine needs. ` +
        'Install the Microsoft Visual C++ 2015-2022 Redistributable (x64) and restart ' +
        'VoiceStudio; reinstalling the Python packages cannot supply a system library.',
    ),
    { code: MISSING_SYSTEM_LIBRARY_CODE, missingSystemLibraries: [...libraries] },
  );
}

/** True when a reported `MSVCP140.dll` version predates {@link MIN_MSVCP140_VERSION}. */
export function msvcp140Outdated(version: string | undefined | null): boolean {
  const [major, minor] = String(version ?? '')
    .split('.')
    .map((part) => Number.parseInt(part, 10));
  if (!Number.isFinite(major) || !Number.isFinite(minor)) return false;
  const [minMajor, minMinor] = MIN_MSVCP140_VERSION;
  return major < minMajor || (major === minMajor && minor < minMinor);
}

/**
 * The outdated Visual C++ runtime behind a native crash, if that is what it was.
 *
 * Only an access violation is attributed to it: an ordinary ImportError on a
 * host with an old runtime has some other cause, and blaming the runtime would
 * send the user to the wrong fix.
 */
export function outdatedSystemLibraryError(
  failure: unknown,
  diagnosis: NativeRuntimeDiagnosis,
): Error | null {
  const code = (failure as { code?: unknown } | null)?.code;
  const msvcp = diagnosis.msvcp140;
  const output = failure as { stdout?: unknown; stderr?: unknown; message?: unknown } | null;
  const text = `${output?.stderr ?? ''}\n${output?.stdout ?? ''}\n${output?.message ?? ''}`;
  const module = lastImportAttempted(output?.stdout);
  // torch's DLL loader names the failure itself, so it needs no crash status. The
  // system runtime is the cause whether or not the probe could read its version.
  if (TORCH_DLL_INIT_FAILED.test(text)) {
    const subject = module ? `Importing "${module}" failed` : 'Loading PyTorch failed';
    if (msvcp && msvcp140Outdated(msvcp.version)) {
      return Object.assign(
        new Error(
          `${subject} because Windows could not initialise PyTorch's c10.dll (WinError 1114) and this ` +
            `system's Visual C++ runtime is outdated (${scrubText(msvcp.path)} is version ${msvcp.version}; ` +
            `${MIN_MSVCP140_VERSION.join('.')} or newer is needed). Install the latest Microsoft Visual C++ ` +
            'Redistributable (x64) from Microsoft, restart Windows and press Retry; reinstalling the ' +
            'Python packages cannot update a system library.',
        ),
        { code: OUTDATED_SYSTEM_LIBRARY_CODE, stdout: output?.stdout },
      );
    }
    // The runtime is current or could not be read: the cause is not established.
    return Object.assign(
      new Error(
        `${subject} because Windows could not initialise PyTorch's c10.dll (WinError 1114). The cause ` +
          "is not established: this Windows system's Visual C++ runtime " +
          `${msvcp?.version ? `(${msvcp.version}) looks current` : 'version could not be read'}. Installing the latest ` +
          'Microsoft Visual C++ Redistributable (x64) and restarting Windows may help; so may updating the ' +
          'graphics driver or pressing Clean & Retry under More fixes. Send the in-app report if it persists.',
      ),
      { code: TORCH_DLL_INIT_FAILED_CODE, stdout: output?.stdout },
    );
  }
  if (!ACCESS_VIOLATION_EXIT_CODES.has(code)) return null;
  if (!msvcp || !msvcp140Outdated(msvcp.version)) return null;
  return Object.assign(
    new Error(
      `${module ? `Importing "${module}" crashed` : 'A native import crashed'} because this Windows ` +
        `system's Visual C++ runtime is outdated (${scrubText(msvcp.path)} is version ${msvcp.version}; ` +
        `${MIN_MSVCP140_VERSION.join('.')} or newer is needed). Install the latest Microsoft Visual C++ ` +
        'Redistributable (x64) and press Retry; reinstalling the Python packages cannot update a system library.',
    ),
    { code: OUTDATED_SYSTEM_LIBRARY_CODE, stdout: (failure as { stdout?: unknown }).stdout },
  );
}

/**
 * Remove a `.venv` whose Python starts but that is no environment of its own.
 *
 * An interrupted setup or a cleanup tool can leave it without a usable
 * `pyvenv.cfg`. Its Python then acts as the shared one it was made from: uv
 * refuses to change that ("externally managed", exit code 2) on every retry
 * (#5022). Resolves true when it cleared one away. `keep` renames the folder
 * instead, for a project folder the user already had.
 */
export async function discardHalfMadeVenv(project: string, keep = false): Promise<boolean> {
  const venv = join(project, '.venv');
  const exists = await lstat(venv).then(
    () => true,
    () => false,
  );
  if (!exists) return false;
  try {
    if (/^[ \t]*home[ \t]*=[ \t]*\S/im.test(await readFile(join(venv, 'pyvenv.cfg'), 'utf8')))
      return false;
  } catch (error) {
    // Only a file that is not there says so; a locked one may be fine.
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') return false;
  }
  if (keep) await renameWithRetry(venv, `${venv}-unfinished-${Date.now()}`);
  else await rm(venv, { recursive: true, force: true, maxRetries: 3 });
  return true;
}

export async function runtimeReady(bundle: string, project: string): Promise<boolean> {
  await primeTorchVariantProbe();
  if (await runtimeIncomplete(project)) return false;
  if (await libcudaFallbackResolved(project)) return false;
  try {
    return (
      (await stat(runtimePython(project))).isFile() &&
      (await stat(join(project, '.venv', 'pyvenv.cfg'))).isFile() &&
      (await acceptedStamps(bundle)).includes(
        await readFile(join(project, RUNTIME_READY_MARKER), 'utf8'),
      ) &&
      (!windowsRocmSelected() ||
        ((await windowsRocmRecipeMatches(bundle, project)) && (await windowsRocmReady(project))))
    );
  } catch (error) {
    if (error instanceof RuntimeLaunchRefusedError) throw error;
    return false;
  }
}

/**
 * A Tauri-managed environment can be reused without downloading anything when
 * its interpreter is structurally intact and its dependency manifests exactly
 * match this Electron bundle. The Electron marker is intentionally optional:
 * Tauri predates it and owns the same frozen Python graph.
 */
export async function runtimeCompatible(bundle: string, project: string): Promise<boolean> {
  await primeTorchVariantProbe();
  if (await runtimeIncomplete(project)) return false;
  // Both readiness paths must drop a CPU fallback that can now reach CUDA (#4765).
  if (await libcudaFallbackResolved(project)) return false;
  try {
    const [python, config, bundledProject, installedProject, bundledLock, installedLock, marker] =
      await Promise.all([
        stat(runtimePython(project)),
        stat(join(project, '.venv', 'pyvenv.cfg')),
        readFile(join(bundle, 'pyproject.toml')),
        readFile(join(project, 'pyproject.toml')),
        readFile(join(bundle, 'uv.lock')),
        readFile(join(project, 'uv.lock')),
        readFile(join(project, RUNTIME_READY_MARKER), 'utf8').catch(
          (error: NodeJS.ErrnoException) => {
            if (error.code === 'ENOENT') return null;
            throw error;
          },
        ),
      ]);
    return (
      python.isFile() &&
      config.isFile() &&
      bundledProject.equals(installedProject) &&
      // The install may have staged the lock with a regional PyPI mirror (#3444):
      // the same pinned files, so compare with hosts normalized.
      (bundledLock.equals(installedLock) ||
        normalizeLockHosts(bundledLock.toString('utf8')) ===
          normalizeLockHosts(installedLock.toString('utf8'))) &&
      (marker === null
        ? // A Tauri environment carries the lock's default (CUDA) torch: fine for
          // inferred CPU hosts, wrong for an explicit ROCm or CPU request, and
          // wrong for a pre-Volta card that needs the cu126 build (#4242).
          ((choice) =>
            choice.variant !== 'cu126' && (!choice.explicit || choice.variant === 'default'))(
            resolveTorchVariant(),
          )
        : (await acceptedStamps(bundle)).includes(marker)) &&
      (!windowsRocmSelected() ||
        ((await windowsRocmRecipeMatches(bundle, project)) && (await windowsRocmReady(project))))
    );
  } catch (error) {
    if (error instanceof RuntimeLaunchRefusedError) throw error;
    return false;
  }
}

/** Error code for "a runtime folder stayed locked by another program through every retry". */
export const RUNTIME_FILES_LOCKED_CODE = 'RUNTIME_FILES_LOCKED';

/** The filesystem calls staging needs; injectable so lock handling is testable. */
export interface StageFileSystem {
  cp: typeof cp;
  rm: typeof rm;
}
export interface StageOptions {
  fs?: StageFileSystem;
  /** Retry schedule for locked copy/remove steps (renames use `renameDirectory`'s own). */
  retry?: RenameRetryOptions;
}

/**
 * Give the owner write access to everything under `path` (#4764). A read-only
 * bundle (the Nix store is 0444/0555) copies across with its modes, leaving a
 * staged project nothing can rewrite (the mirror's uv.lock) or delete (later
 * swaps). Symlinks are left alone; a missing path is a no-op.
 */
export async function makeOwnerWritable(path: string): Promise<void> {
  const info = await lstat(path).catch(() => null);
  if (!info || info.isSymbolicLink()) return;
  const wanted = info.mode | (info.isDirectory() ? 0o700 : 0o200);
  if (wanted !== info.mode) await chmod(path, wanted & 0o7777);
  if (!info.isDirectory()) return;
  for (const entry of await readdir(path)) await makeOwnerWritable(join(path, entry));
}

/**
 * Detect Windows Store / MSIX `copyfile` failures such as HRESULT 0x80071770
 * (`ERROR_ENCRYPTION_FAILED`), which libuv reports as `UNKNOWN: unknown error,
 * copyfile` when `CopyFileExW` attempts to preserve `FILE_ATTRIBUTE_ENCRYPTED`
 * from `WindowsApps` into an unencrypted runtime folder (#4879). Reading the
 * bundled file bytes still succeeds; only attribute-preserving `copyfile` fails.
 */
function isCopyFileAttributeFailure(error: unknown, platform: NodeJS.Platform): boolean {
  if (platform !== 'win32') return false;
  const err = error as NodeJS.ErrnoException | null;
  if (!err || typeof err !== 'object') return false;
  if (err.code !== 'UNKNOWN' && err.code !== 'ENOTSUP') return false;
  return err.syscall === 'copyfile' || /\bcopyfile\b/i.test(err.message ?? '');
}

/**
 * Copy a file or directory tree by reading bytes and writing plain destination
 * files, bypassing Win32 `CopyFileExW` so Store-encrypted attributes are never
 * propagated to the staged runtime (#4879).
 */
async function copyTreeByStream(
  source: string,
  destination: string,
  filter?: (path: string) => boolean,
): Promise<void> {
  if (filter && !filter(source)) return;
  const info = await lstat(source);
  if (info.isDirectory()) {
    const existing = await lstat(destination).catch(() => null);
    if (existing && !existing.isDirectory()) {
      await rm(destination, { recursive: true, force: true });
    }
    await mkdir(destination, { recursive: true });
    for (const entry of await readdir(source)) {
      await copyTreeByStream(join(source, entry), join(destination, entry), filter);
    }
    return;
  }
  if (info.isSymbolicLink()) {
    await rm(destination, { recursive: true, force: true }).catch(() => {});
    await symlink(await readlink(source), destination);
    return;
  }
  if (info.isFile()) {
    const existing = await lstat(destination).catch(() => null);
    if (existing && (existing.isDirectory() || existing.isSymbolicLink())) {
      await rm(destination, { recursive: true, force: true });
    }
    await mkdir(dirname(destination), { recursive: true });
    await pipeline(
      createReadStream(source),
      createWriteStream(destination, { mode: (info.mode & 0o777) | 0o200 }),
    );
    return;
  }
  throw new Error(`Unsupported filesystem entry while staging runtime: ${source}`);
}

/** Mirror `source` onto `target` file by file, for a folder Windows will not rename
 *  (a scanner, OneDrive or a lingering backend holds a handle inside it, #3010, #2669).
 *  Files can be overwritten where a folder rename cannot; files the new bundle no
 *  longer ships are pruned best-effort. */
async function mirrorInPlace(
  source: string,
  target: string,
  fs: StageFileSystem,
  platform: NodeJS.Platform = process.platform,
): Promise<void> {
  try {
    await fs.cp(source, target, { recursive: true, force: true });
  } catch (error) {
    if (!isCopyFileAttributeFailure(error, platform)) throw error;
    await copyTreeByStream(source, target);
  }
  const walk = async (rel: string): Promise<void> => {
    for (const entry of await readdir(join(target, rel), { withFileTypes: true })) {
      const next = join(rel, entry.name);
      const kept = await stat(join(source, next)).then(
        () => true,
        () => false,
      );
      if (!kept) await fs.rm(join(target, next), { recursive: true, force: true }).catch(() => {});
      else if (entry.isDirectory()) await walk(next);
    }
  };
  await walk('').catch(() => {});
}

/** A lock that outlasted every retry and the in-place fallback: say what holds it and what to do. */
function runtimeFilesLockedError(target: string, cause: unknown): Error {
  return Object.assign(
    new Error(
      `Windows would not let VoiceStudio update ${target} because another program has a file in it ` +
        'open (OneDrive or another sync app, antivirus, or a VoiceStudio backend that is still ' +
        'running). Close that program or pause syncing, then press Retry. ' +
        `(${String((cause as Error | null)?.message ?? cause)})`,
    ),
    { code: RUNTIME_FILES_LOCKED_CODE, cause },
  );
}

/**
 * Replace only bundled code. The interpreter, models and user data are never removed.
 *
 * Every step a Windows file lock can block is retried with backoff, and a folder
 * that still cannot be swapped is updated in place file by file (#3409, #3010).
 */
export async function stageRuntimeSources(
  bundle: string,
  project: string,
  renameDirectory: typeof renameWithRetry = renameWithRetry,
  { fs = { cp, rm }, retry = DIRECTORY_RENAME }: StageOptions = {},
): Promise<void> {
  const platform = retry.platform ?? process.platform;
  const filter = (source: string) => !source.split(/[\\/]/).includes('__pycache__');
  // Once Windows Store EFS/copyfile fails for one bundled item, stream the rest
  // directly rather than failing and cleaning up partial copies for every item (#4879).
  let useStreamCopy = false;
  const persist = <T>(action: () => Promise<T>) => retryTransient(action, retry);
  // Leftovers staged from a read-only bundle by an older version cannot be
  // unlinked until their folders are writable again (#4764).
  const remove = async (path: string) => {
    await makeOwnerWritable(path).catch(() => {});
    await fs.rm(path, { recursive: true, force: true });
  };
  const discard = (path: string) =>
    persist(() => remove(path)).then(
      () => true,
      (error: unknown) => {
        if (!isTransientLock(error)) throw error;
        return false;
      },
    );
  await mkdir(project, { recursive: true });
  for (const name of SOURCES) {
    const source = join(bundle, name);
    const target = join(project, name);
    await mkdir(dirname(target), { recursive: true });
    const token = name.replaceAll('/', '-');
    // A locked leftover from an earlier attempt is skipped, never merged into.
    let pending = join(project, `.incoming-${token}`);
    if (!(await discard(pending))) pending = `${pending}-${randomUUID().slice(0, 8)}`;
    const previous = join(project, `.previous-${token}`);
    try {
      await persist(async () => {
        if (useStreamCopy) {
          await copyTreeByStream(source, pending, filter);
          return;
        }
        try {
          await fs.cp(source, pending, { recursive: true, force: true, filter });
        } catch (error) {
          if (!isCopyFileAttributeFailure(error, platform)) throw error;
          useStreamCopy = true;
          await remove(pending).catch(() => {});
          await copyTreeByStream(source, pending, filter);
        }
      });
      await makeOwnerWritable(pending);
      // An older stage may have left the live copy read-only; the in-place
      // fallback has to overwrite it, and the next swap has to remove it.
      await makeOwnerWritable(target).catch(() => {});
      let swapped = false;
      // A locked `.previous-*` cannot receive the old folder: update in place instead.
      if (await discard(previous)) {
        try {
          let moved = false;
          try {
            await renameDirectory(target, previous, DIRECTORY_RENAME);
            moved = true;
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
          }
          try {
            await renameDirectory(pending, target, DIRECTORY_RENAME);
          } catch (error) {
            if (moved) await renameDirectory(previous, target, DIRECTORY_RENAME);
            throw error;
          }
          swapped = true;
        } catch (error) {
          if (!isTransientLock(error)) throw error;
        }
      }
      if (!swapped) await persist(() => mirrorInPlace(pending, target, fs, platform));
    } catch (error) {
      // Only Windows file locks get the OneDrive/antivirus guidance; elsewhere
      // EPERM/EACCES is a real permission problem with its own guidance.
      if (isTransientLock(error) && platform === 'win32') {
        throw runtimeFilesLockedError(target, error);
      }
      throw error;
    } finally {
      await remove(pending).catch(() => {});
      await remove(previous).catch(() => {});
    }
  }
}

/**
 * Run the frozen sync with the staged lock's PyPI artifact URLs pointed at a
 * regional mirror (#3444). The mirror serves the same files, and uv checks each
 * one against the pinned hash. Every outcome restores the bundled lock, and a
 * failed mirrored sync is retried once from the original URLs: finished wheels
 * stay in uv's cache, so the retry only fetches what the mirror could not.
 * Auto may also try the sanctioned mirror after an actual PyPI-origin network
 * failure. Explicit regions, non-PyPI hosts and integrity/authentication failures
 * do not enter that path; every outcome restores the bundled lock.
 */
export interface MirrorReporter {
  /** A setup log line. */
  log?: (line: string) => void;
  /** The hosts PyPI's and PyTorch's wheels download from changed (a mirror or a fallback). */
  pypiHost?: (host: string, torchHost?: string) => void;
  /** Byte progress of a wheel the shell downloads itself (#3411). */
  transfer?: (name: string, received: number, total: number, host?: string) => void;
  /** Auto may try the sanctioned mirror after a proven transient PyPI-origin failure. */
  allowOriginMirrorFallback?: boolean;
  /** Mirror of PyTorch's file server to try first, chosen apart from PyPI's. */
  torchMirror?: string | null;
  /** uv arguments that build packages with pinned tools instead of an index's (see build-tools.ts). */
  buildTools?: (mirror: string | null) => Promise<readonly string[]>;
  /**
   * Fetches what uv still misses in resumable parts after a transfer was cut;
   * returns the locked URL to local copy map. Runs with the bundled lock in place.
   */
  resumeDownloads?: () => Promise<ReadonlyMap<string, string>>;
  /** The project folder was there before setup: move a broken environment aside, never delete it. */
  keepExistingFiles?: boolean;
}

export async function syncLockedWithMirror(
  project: string,
  mirror: string | null,
  /** Runs uv with the given extra environment and arguments. */
  sync: (index: NodeJS.ProcessEnv, args: readonly string[]) => Promise<unknown>,
  signal: AbortSignal,
  {
    log = () => {},
    pypiHost = () => {},
    allowOriginMirrorFallback = false,
    torchMirror = null,
    buildTools,
    resumeDownloads,
  }: MirrorReporter = {},
  /** Locked artifact URL to the `file://` copy already downloaded and verified (#3411). */
  localUrls: ReadonlyMap<string, string> = new Map(),
  /** Proxy prefix for GitHub release-asset wheels where github.com is blocked (#4502). */
  githubProxy: string | null = null,
): Promise<void> {
  const lockPath = join(project, 'uv.lock');
  if (!mirror && !torchMirror && !localUrls.size && !allowOriginMirrorFallback && !githubProxy) {
    await sync({}, []);
    return;
  }
  const original = await readFile(lockPath, 'utf8');
  // Every attempt below keeps the GitHub proxy: retrying PyPI's origin does
  // not make github.com reachable.
  const base = githubProxy ? mirrorGithubReleaseUrls(original, githubProxy) : original;
  if (base !== original) {
    log(
      `GitHub-hosted wheels: ${new URL(githubProxy!).host} (proxy of github.com); hashes stay pinned.`,
    );
  }
  const origins = {
    pypi: new URL(PYPI_FILES_ORIGIN).host,
    pytorch: new URL(PYTORCH_FILES_ORIGIN).host,
  };
  const mirrors = { pypi: AUTO_PYPI_MIRROR, pytorch: PYTORCH_FILES_MIRROR };
  type Family = keyof typeof origins;
  const families = ['pypi', 'pytorch'] as const;
  /** Where each family downloads from now: a mirror prefix, or null for its own server. */
  const use: Record<Family, string | null> = { pypi: mirror, pytorch: torchMirror };
  const tried: Record<Family, Set<string | null>> = {
    pypi: new Set([mirror]),
    pytorch: new Set([torchMirror]),
  };
  const hostOf = (family: Family) => (use[family] ? new URL(use[family]).host : origins[family]);
  let wheels = localUrls;
  let resumed = false;
  const lockNow = () => mirrorLockUrls(localizeLockUrls(base, wheels), use.pypi, use.pytorch);
  if (lockNow() === original && !allowOriginMirrorFallback) {
    await sync({}, []);
    return;
  }
  // Build tools come from an index, outside the lock: a mirror's index would
  // decide what runs here, so where PyPI's own is not used they are pinned.
  const ownIndex = Boolean(process.env.UV_DEFAULT_INDEX || process.env.UV_INDEX_URL);
  let pinTools = false;
  const toolArgs = async (): Promise<readonly string[]> => {
    if (!buildTools || ownIndex || !(use.pypi || pinTools)) return [];
    try {
      return await buildTools(use.pypi);
    } catch (error) {
      signal.throwIfAborted();
      log(`Pinned build tools unavailable (${errorSummary(error)}); uv will fetch them from PyPI.`);
      return [];
    }
  };
  try {
    const uses = [
      ...(mirror
        ? [`PyPI downloads: ${hostOf('pypi')} (regional mirror of ${origins.pypi}).`]
        : []),
      ...(torchMirror
        ? [`PyTorch downloads: ${hostOf('pytorch')} (regional mirror of ${origins.pytorch}).`]
        : []),
    ];
    if (uses.length) log(uses.join(' '));
    for (;;) {
      if (use.pypi || use.pytorch || tried.pypi.size + tried.pytorch.size > 2)
        pypiHost(hostOf('pypi'), use.pytorch ? hostOf('pytorch') : undefined);
      await writeFile(lockPath, lockNow());
      signal.throwIfAborted();
      try {
        const tools = await toolArgs();
        // Without the pinned tools uv picks its own: from PyPI, never from the mirror.
        await sync(indexEnv(Boolean(use.pypi) && (ownIndex || tools.length > 0)), tools);
        return;
      } catch (error) {
        if (signal.aborted) throw error;
        const detail = `${(error as { stderr?: unknown } | null)?.stderr ?? ''}\n${error instanceof Error ? error.message : String(error)}`;
        const failed = failedDownloadSource(detail);
        const family: Family | null =
          failed?.mirrorOf ??
          (failed?.pypiArchive ? 'pypi' : failed?.host === origins.pytorch ? 'pytorch' : null);
        // PyPI's file server may work where its index does not.
        if (failed?.host === 'pypi.org' && buildTools && !ownIndex && !pinTools && !use.pypi) {
          pinTools = true;
          log('The package index at pypi.org cannot be reached; continuing without it.');
          continue;
        }
        // A transfer was cut: uv would start that file over, from here or from
        // another server, so first fetch what is missing in resumable parts.
        if (resumeDownloads && !resumed && isCutTransfer(error)) {
          resumed = true;
          log('The connection dropped during a download; fetching the missing packages in parts.');
          // The plan reads the lock: it must name the real addresses again.
          await writeFile(lockPath, original);
          const fetched = await resumeDownloads();
          signal.throwIfAborted();
          if ([...fetched.keys()].some((url) => !wheels.has(url))) {
            wheels = new Map([...wheels, ...fetched]);
            continue;
          }
        }
        // Back to a family's own server: only that family, or, when uv does not
        // say what failed, every family on a mirror.
        const back = families.filter(
          (name) => use[name] && !tried[name].has(null) && (!family || family === name),
        );
        if (back.length) {
          for (const name of back) tried[name].add((use[name] = null));
          log(
            `Mirror download failed (${errorSummary(error)}); retrying from ` +
              `${back.map((name) => origins[name]).join(' and ')}.`,
          );
          continue;
        }
        if (
          family &&
          allowOriginMirrorFallback &&
          !tried[family].has(mirrors[family]) &&
          isTransientDownloadFailure(error) &&
          !UNMIRRORABLE_RE.test(detail)
        ) {
          tried[family].add((use[family] = mirrors[family]));
          log(
            `Download failed at ${failed!.host}; retrying the same hash-pinned files from ${hostOf(family)}. Finished downloads are kept.`,
          );
          continue;
        }
        // uv could not use a prefetched copy (removed or locked by an antivirus
        // after it was verified): let uv download everything itself (#3411).
        if (!wheels.size) throw error;
        log(
          `Install from the pre-downloaded wheels failed (${errorSummary(error)}); letting uv download them.`,
        );
        wheels = new Map();
      }
    }
  } finally {
    await writeFile(lockPath, original);
  }
}

/** A refusal, a wrong file or an untrusted certificate: another server is no answer to those. */
const UNMIRRORABLE_RE =
  /\b(?:HTTP|status(?: code)?)\b[^\n]{0,40}\b(?:401|403)\b|hash mismatch|hashes (?:do|did) not match|invalid peer certificate|certificate[_ ]verify[_ ]failed|unknown ?issuer|unable to get local issuer|certificate (?:has expired|is not yet valid)|hostname mismatch/i;

/**
 * While PyPI's files come from the mirror, also use the index the user chose.
 * Only `UV_DEFAULT_INDEX` replaces the default index named in pyproject.toml;
 * uv ignores `UV_INDEX_URL` for a project that names one. Off the mirror,
 * `undefined` takes the China region's index back out of the environment.
 */
function indexEnv(mirrored: boolean): NodeJS.ProcessEnv {
  if (process.env.UV_DEFAULT_INDEX) return {};
  if (!mirrored) return { UV_DEFAULT_INDEX: undefined };
  return process.env.UV_INDEX_URL ? { UV_DEFAULT_INDEX: process.env.UV_INDEX_URL } : {};
}

/** Where verified wheels wait for uv between attempts; outside the replaceable project. */
export function runtimeWheelPrefetchDir(project: string): string {
  return join(project, '..', '.wheel-prefetch');
}

/**
 * Download the large wheels this sync needs over several connections first
 * (#3411). uv's own dry run names the wheels it would download (cache hits
 * and installed packages excluded); anything unexpected returns an empty map
 * and leaves every download to uv.
 */
async function prefetchLockedWheels(
  uv: string,
  project: string,
  syncArgs: readonly string[],
  env: NodeJS.ProcessEnv,
  run: RuntimeRunner,
  signal: AbortSignal,
  mirror: string | null,
  reserveBytes: number,
  { log = () => {}, transfer, torchMirror = null }: MirrorReporter,
  fallbackMirror: string | null = null,
  torchFallbackMirror: string | null = null,
  minBytes = PREFETCH_MIN_BYTES,
): Promise<Map<string, string>> {
  const connections = prefetchConnections();
  if (connections < 2) return new Map();
  let output: string | void;
  try {
    output = await run(uv, ['-v', ...syncArgs, '--dry-run'], project, env, {
      timeoutMs: 300_000,
      quiet: true,
    });
  } catch {
    signal.throwIfAborted();
    return new Map();
  }
  signal.throwIfAborted();
  const managedMinor = /3\.(\d+)/.exec(managedPythonRequest())?.[1];
  const lockText = await readFile(join(project, 'uv.lock'), 'utf8');
  const plan = planWheelPrefetch(
    lockText,
    String(output ?? ''),
    {
      platform: process.platform,
      arch: process.arch,
      pythonMinor: managedMinor ? Number(managedMinor) : undefined,
      macVersion: hostMacVersion(),
    },
    minBytes,
  );
  if (!plan.length) return new Map();
  const { transport, probeSize, close } = httpsRangeTransport(env);
  try {
    return await prefetchWheels(plan, {
      dir: runtimeWheelPrefetchDir(project),
      connections,
      transport,
      probeSize,
      signal,
      mirror,
      fallbackMirror,
      torchMirror,
      torchFallbackMirror,
      minBytes,
      lockText,
      reserveBytes,
      log,
      transfer,
    });
  } finally {
    close();
  }
}

/**
 * "Auto" picks a regional PyPI mirror only when a one-wheel speed check finds
 * it clearly faster than files.pythonhosted.org (#3444); otherwise PyPI.
 */
async function autoPypiMirror(
  project: string,
  signal: AbortSignal,
  { log = () => {} }: MirrorReporter,
): Promise<string | null> {
  const lock = await readFile(join(project, 'uv.lock'), 'utf8').catch(() => '');
  const race = await raceAutoPypiMirror(lock, signal);
  signal.throwIfAborted();
  const ms = (value: number | null) => (value === null ? 'no answer' : `${Math.round(value)} ms`);
  if (race.originMs !== null || race.mirrorMs !== null) {
    log(
      `PyPI speed check: ${new URL(PYPI_FILES_ORIGIN).host} ${ms(race.originMs)}, ` +
        `${new URL(AUTO_PYPI_MIRROR).host} ${ms(race.mirrorMs)}; ` +
        `using ${new URL(race.mirror ?? PYPI_FILES_ORIGIN).host}.`,
    );
  }
  return race.mirror;
}

/** The same for PyTorch's file server, asked only when this install uses it. */
async function autoPytorchMirror(
  project: string,
  signal: AbortSignal,
  { log = () => {} }: MirrorReporter,
): Promise<string | null> {
  const lock = await readFile(join(project, 'uv.lock'), 'utf8').catch(() => '');
  const race = await raceAutoPytorchMirror(lock, signal);
  signal.throwIfAborted();
  if (race.mirror) {
    const ms = race.originMs === null ? 'no answer' : `${Math.round(race.originMs)} ms`;
    log(
      `PyTorch speed check: ${new URL(PYTORCH_FILES_ORIGIN).host} ${ms}, ` +
        `${new URL(race.mirror).host} ${Math.round(race.mirrorMs!)} ms; using the mirror.`,
    );
  }
  return race.mirror;
}

/** The wheels of `pins` this app's lock already names, by package, with their hashes. */
function lockedOverlayWheels(lock: string, pins: readonly string[]): Map<string, LockedWheel> {
  const found = new Map<string, LockedWheel>();
  const host = { platform: process.platform, arch: process.arch, pythonMinor: 11 };
  for (const wheel of [...lockedWheels(lock), ...LEGACY_CUDA_WHEELS]) {
    const pin = `${wheel.name}==${wheel.version}`;
    if (pins.includes(pin) && pytorchMirrorUrl(wheel.url) && wheelMatchesHost(wheel.filename, host))
      found.set(pin, wheel);
  }
  return found;
}

function errorSummary(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  return message.split(/\r?\n/)[0]!.slice(0, 200);
}

const TRANSIENT_DOWNLOAD_RE =
  /HTTP status server error|(?:status|HTTP)[^\n]{0,40}\b50[0234]\b|\b50[0234] (?:Gateway|Service|Bad)|Gateway Time-?out|Service Unavailable|Bad Gateway|Request failed after \d+ retries|(?:download|request|connect\w*|operation|read) timed out|failed to download distribution due to network timeout|ETIMEDOUT|ECONNRESET|connection (?:reset|closed)|error decoding response body|error reading a body from connection|end of file before message length|error sending request|dns error|Temporary failure/i;

/** uv's words for a response body that ended early: the server answered, the line dropped. */
const CUT_TRANSFER_RE =
  /error decoding response body|error reading a body from connection|end of file before message length|request or response body error/i;

/** True when a transfer that had started was cut, not refused or unreachable. */
export function isCutTransfer(error: unknown): boolean {
  return CUT_TRANSFER_RE.test(errorText(error));
}

/** Delays before the extra whole-sync attempts when a download hit a temporary server/network fault. */
export const TRANSIENT_SYNC_DELAYS_MS: readonly number[] = [5_000, 20_000];

/** True when uv's output shows a temporary server or network fault rather than a bad lock or disk. */
export function isTransientDownloadFailure(error: unknown): boolean {
  const text = `${(error as { stderr?: unknown } | null)?.stderr ?? ''}\n${
    error instanceof Error ? error.message : String(error)
  }`;
  // A refused certificate also reads "error sending request"; asking again changes nothing.
  return TRANSIENT_DOWNLOAD_RE.test(text) && setupOutputIssue(text) !== 'certificate';
}

/**
 * Run a sync, repeating it when a download failed on a temporary server or
 * network fault (5xx, timeout, reset). uv keeps finished wheels in its cache, so
 * each repeat only fetches what is missing: one 504 must not end a multi-GB install.
 */
export async function retryTransientDownload(
  sync: () => Promise<unknown>,
  signal: AbortSignal,
  log: (line: string) => void = () => {},
  delays: readonly number[] = TRANSIENT_SYNC_DELAYS_MS,
  sleep: (ms: number) => Promise<void> = (ms) => delay(ms, undefined, { signal }),
): Promise<void> {
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted();
    try {
      await sync();
      return;
    } catch (error) {
      if (signal.aborted || !isTransientDownloadFailure(error)) throw error;
      if (attempt >= delays.length) {
        throw Object.assign(
          new Error(
            (isCutTransfer(error)
              ? `The connection dropped during a download (${errorSummary(error)}). ` +
                'This is a network problem, not your computer: '
              : `A download server returned a temporary error (${errorSummary(error)}). ` +
                'This is a server or network problem, not your computer: ') +
              'press Retry, finished downloads are kept.',
          ),
          {
            cause: error,
            ...((error as { code?: unknown } | null)?.code !== undefined
              ? { code: (error as { code?: unknown }).code }
              : {}),
          },
        );
      }
      log(
        `${isCutTransfer(error) ? 'The connection dropped during a download' : 'Download failed on a temporary server error'}; ` +
          `retrying in ${Math.round(delays[attempt]! / 1000)}s ` +
          `(attempt ${attempt + 2} of ${delays.length + 1}). Finished downloads are kept.`,
      );
      try {
        await sleep(delays[attempt]!);
      } finally {
        // timers/promises rejects with its own AbortError; preserve the
        // caller's reason and never advance to another download after Cancel.
        signal.throwIfAborted();
      }
    }
  }
}

/**
 * `uv python install`, switching once between GitHub and its mirror when the
 * first source fails. A Python download that stalls on GitHub (release
 * assets throttled while github.com itself answers the region probe) would
 * otherwise stall again in the sync. Only for the Auto region with no
 * user-set `UV_PYTHON_INSTALL_MIRROR`; a chosen region or mirror is kept. The
 * source that worked stays in `env` for the rest of setup.
 */
export async function installManagedPython(
  uv: string,
  args: string[],
  project: string,
  env: NodeJS.ProcessEnv,
  run: RuntimeRunner,
  signal: AbortSignal,
  allowFallback: boolean,
  log: (line: string) => void = () => {},
  /** Tried before the other source when the first transfer was cut; true when it installed. */
  resume?: () => Promise<boolean>,
): Promise<void> {
  try {
    await run(uv, args, project, env);
    return;
  } catch (error) {
    signal.throwIfAborted();
    if (!allowFallback || runtimeLaunchRefusal(uv, error)) throw error;
    if (resume && isCutTransfer(error)) {
      log('The connection dropped during the Python download; fetching it in parts.');
      if (await resume()) return;
      signal.throwIfAborted();
    }
    const original = env.UV_PYTHON_INSTALL_MIRROR;
    const mirrorHost = new URL(PYTHON_DOWNLOAD_MIRROR).host;
    const viaMirror = original === PYTHON_DOWNLOAD_MIRROR;
    log(
      `Python download from ${viaMirror ? mirrorHost : 'GitHub'} failed (${errorSummary(error)}); ` +
        `retrying from ${viaMirror ? 'GitHub' : mirrorHost}.`,
    );
    if (viaMirror) delete env.UV_PYTHON_INSTALL_MIRROR;
    else env.UV_PYTHON_INSTALL_MIRROR = PYTHON_DOWNLOAD_MIRROR;
    try {
      await run(uv, args, project, env);
    } catch (second) {
      if (original === undefined) delete env.UV_PYTHON_INSTALL_MIRROR;
      else env.UV_PYTHON_INSTALL_MIRROR = original;
      throw second;
    }
  }
}

function errorText(error: unknown): string {
  return [
    error instanceof Error ? error.message : String(error),
    (error as { stderr?: unknown })?.stderr,
  ]
    .filter((part) => typeof part === 'string')
    .join('\n');
}

/**
 * Where a file the app just wrote really is. Windows redirects a Microsoft Store
 * (MSIX) app's new AppData files into its package folder, but a junction stores
 * the unredirected path, so uv's version links dangle and a Python started there
 * can fail to load its DLLs (#4835, astral-sh/uv#19622). Returns the file's real
 * folder only for that redirection; every other folder comes back unchanged.
 */
export async function packageStoreFolder(
  file: string,
  platform: NodeJS.Platform = process.platform,
): Promise<string> {
  const folder = dirname(file);
  if (platform !== 'win32') return folder;
  const real = dirname(await realpath(file).catch(() => file));
  return PACKAGE_STORE_RE.test(`${real}\\`) && !PACKAGE_STORE_RE.test(`${folder}\\`)
    ? real
    : folder;
}

const MINOR_LINK_ERROR_RE =
  /Missing expected target directory for Python minor version link at ([^\r\n]+)/;

/**
 * uv (up to at least 0.12) fails `python install` with "Missing expected target
 * directory for Python minor version link" when its `cpython-3.11-<platform>`
 * junction cannot be validated, even though the patch interpreter is intact
 * (astral-sh/uv#19622; #4487). Setup only needs the interpreter, so on this
 * error drop the stale minor-version links (links only, never an interpreter
 * directory) and, if uv still refuses, hand back the patch interpreter's own
 * path, which needs no link. Returns null when the error is something else.
 */
export async function recoverMinorVersionLink(
  error: unknown,
  installDir: string,
  log: (line: string) => void = () => {},
): Promise<{ python: string | null } | null> {
  const patchDir = MINOR_LINK_ERROR_RE.exec(errorText(error))?.[1]?.trim();
  if (!patchDir) return null;
  let removed = 0;
  for (const name of await readdir(installDir).catch(() => [] as string[])) {
    if (!/^cpython-\d+\.\d+-/.test(name)) continue;
    const link = join(installDir, name);
    try {
      if (!(await lstat(link)).isSymbolicLink()) continue;
      await rmdir(link).catch(() => rm(link, { force: true }));
      removed++;
    } catch {
      /* leave anything we cannot inspect alone */
    }
  }
  // Windows interpreters sit at the patch root, POSIX ones under bin/.
  let python: string | null = null;
  for (const candidate of [join(patchDir, 'python.exe'), join(patchDir, 'bin', 'python3')]) {
    if (
      await stat(candidate).then(
        () => true,
        () => false,
      )
    ) {
      python = candidate;
      break;
    }
  }
  log(
    `uv could not validate its Python minor-version link (uv#19622); removed ${removed} stale link(s)` +
      (python ? ', using the interpreter path directly if uv still refuses.' : '.'),
  );
  return { python };
}

/**
 * Runs the pinned interpreter once before gigabytes of wheels arrive, so a machine
 * that refuses it finds out now. Only a refusal, or a Windows library that is missing
 * and not shipped with the app, stops setup, and it removes nothing; any other problem
 * here is left for the sync to report. It cannot prove wheel
 * binaries will load: the verifying phase still covers those.
 */
async function interpreterCanary(
  bundle: string,
  uv: string,
  project: string,
  env: NodeJS.ProcessEnv,
  run: RuntimeRunner,
  signal: AbortSignal,
  downloads: MirrorReporter,
  allowMirrorFallback = false,
): Promise<string | undefined> {
  const refused = (program: string, error: unknown) => {
    const refusal = runtimeLaunchRefusal(program, error);
    if (!refusal) return null;
    // The runner's wrapped message already names the program; keep it from repeating.
    const code = String((error as { code?: unknown }).code);
    return new RuntimeLaunchRefusedError(
      program,
      Object.assign(new Error(`spawn ${code}`), { code, syscall: 'spawn' }),
    );
  };
  const request = managedPythonRequest();
  const installArgs = ['python', 'install', '--no-bin', '--no-registry', request];
  /** The archive fetched in resumable parts and installed from disk; false when it cannot be. */
  const installInParts = async (source: string | undefined): Promise<boolean> => {
    const other = source === PYTHON_DOWNLOAD_MIRROR ? null : PYTHON_DOWNLOAD_MIRROR;
    let used: string | null = source || null;
    try {
      const local = await fetchPythonArchive({
        uv,
        request,
        project,
        sources: [source || null, ...(allowMirrorFallback ? [other] : [])],
        env,
        run,
        signal,
        log: downloads.log,
        onFetched: (from) => (used = from),
      });
      if (!local) return false;
      try {
        await run(uv, installArgs, project, { ...env, UV_PYTHON_INSTALL_MIRROR: local });
      } finally {
        // Installed, or refused by uv's own hash check: no use for it either way.
        await rm(pythonArchiveDir(project), { recursive: true, force: true });
      }
      // Later GitHub downloads start where this one worked (see githubReleaseProxy).
      if (used !== (source || null)) {
        if (used) env.UV_PYTHON_INSTALL_MIRROR = used;
        else delete env.UV_PYTHON_INSTALL_MIRROR;
      }
      return true;
    } catch (error) {
      signal.throwIfAborted();
      // Python did arrive: the caller repairs the link, or names what refused to start.
      if (MINOR_LINK_ERROR_RE.test(errorText(error)) || refused(uv, error)) throw error;
      downloads.log?.(`Python could not be fetched in parts either (${errorSummary(error)}).`);
      return false;
    }
  };
  /** uv's own download, with the parts above once it keeps losing the file. */
  const install = async () => {
    // The subprocess also inherits the user's own setting.
    const source = env.UV_PYTHON_INSTALL_MIRROR ?? process.env.UV_PYTHON_INSTALL_MIRROR;
    try {
      // Stays inside the runtime: no user-wide python on PATH, no Windows registry entry.
      await installManagedPython(
        uv,
        installArgs,
        project,
        env,
        run,
        signal,
        allowMirrorFallback,
        downloads.log,
        () => installInParts(source),
      );
    } catch (error) {
      signal.throwIfAborted();
      if (!isTransientDownloadFailure(error) || refused(uv, error)) throw error;
      if (!(await installInParts(source))) throw error;
    }
  };
  let python = '';
  let direct: string | undefined;
  try {
    try {
      await install();
    } catch (error) {
      signal.throwIfAborted();
      const recovery = await recoverMinorVersionLink(
        error,
        env.UV_PYTHON_INSTALL_DIR ?? join(project, '..', '.python'),
        downloads.log,
      );
      if (!recovery) throw error;
      try {
        await install();
      } catch (second) {
        signal.throwIfAborted();
        if (!MINOR_LINK_ERROR_RE.test(errorText(second)) || !recovery.python) throw second;
        downloads.log?.(
          "Using the installed interpreter by path, without uv's minor-version link.",
        );
        direct = recovery.python;
        python = direct;
      }
    }
    signal.throwIfAborted();
    if (!direct) {
      const found = await run(uv, ['python', 'find', '--managed-python', request], project, env, {
        timeoutMs: CANARY_TIMEOUT_MS,
        quiet: true,
      });
      // The quiet runner mixes stderr in, so a warning may sit beside the path.
      python =
        typeof found === 'string'
          ? (found
              .split(/\r?\n/)
              .map((line) => line.trim())
              .find((line) => isAbsolute(line) || win32.isAbsolute(line)) ?? '')
          : '';
    }
  } catch (error) {
    signal.throwIfAborted();
    const refusal = refused(uv, error);
    if (refusal) throw refusal;
    downloads.log?.('Skipping the interpreter check: uv could not prepare Python here.');
    return undefined;
  }
  if (!python) return direct;
  try {
    await run(python, ['-c', 'import _ctypes'], project, env, {
      timeoutMs: CANARY_TIMEOUT_MS,
      quiet: true,
    });
  } catch (error) {
    signal.throwIfAborted();
    const refusal = refused(python, error);
    if (refusal) throw refusal;
    downloads.log?.('The interpreter check did not pass; continuing with setup.');
  }
  await checkWindowsLibraries(bundle, python, project, env, run, signal, downloads.log);
  return direct;
}

export async function installRuntime(
  bundle: string,
  project: string,
  uv: string | null,
  run: RuntimeRunner,
  signal: AbortSignal,
  phase: (value: RuntimePhase) => void = () => {},
  region: RuntimeRegion = 'auto',
  downloads: MirrorReporter = {},
): Promise<void> {
  signal.throwIfAborted();
  run = withSystemCertificates(run, signal, downloads.log);
  await primeTorchVariantProbe();
  phase('checking');
  if (process.platform === 'darwin' && process.arch === 'x64') {
    throw Object.assign(new Error('INTEL_MAC_UNSUPPORTED'), { code: 'INTEL_MAC_UNSUPPORTED' });
  }
  await mkdir(project, { recursive: true });
  // A cancelled attempt leaves its unfinished wheels behind; uv cannot resume them.
  // Drop them before measuring free space, or they can block the retry that would free it.
  await pruneInterruptedUvDownloads(runtimeUvCache(project));
  const torch = resolveTorchVariant();
  const windowsRocm = windowsRocmSelected(torch.variant);
  const requiredBytes = runtimeRequiredGib(process.platform, torch.variant) * 1024 ** 3;
  const lacksSpace = async () => {
    const disk = await statfs(project);
    return disk.bavail * disk.bsize < requiredBytes;
  };
  let tooSmall = await lacksSpace();
  // Wheels saved for a resume are worth less than a Retry that can run at all.
  for (const saved of [runtimeWheelPrefetchDir(project), torchOverlayDir(project)]) {
    if (!tooSmall || !(await stat(saved).catch(() => null))) continue;
    await clearPrefetchedWheels(saved);
    tooSmall = await lacksSpace();
  }
  if (tooSmall) {
    throw Object.assign(
      new Error(`Runtime setup needs at least ${requiredBytes / 1024 ** 3} GB of free disk space.`),
      { code: 'ENOSPC', requiredGib: requiredBytes / 1024 ** 3 },
    );
  }
  const probe = join(project, `.write-probe-${randomUUID()}`);
  // The runtime folder as uv has to see it; the same folder except in a Store app.
  let physicalProject = project;
  try {
    await writeFile(probe, '', { flag: 'wx' });
    physicalProject = await packageStoreFolder(probe);
  } finally {
    await rm(probe, { force: true });
  }
  signal.throwIfAborted();
  // Read before this attempt rewrites the marker: a resume must reuse what the
  // interrupted attempt already downloaded (#3475).
  const resuming = await runtimeInstallInterrupted(project);
  // Non-empty content so every attempt moves the marker's mtime, which is what
  // tells a finished install (ready marker newer) from an interrupted one.
  await writeFile(join(project, RUNTIME_INSTALLING_MARKER), new Date().toISOString());
  await rm(join(project, RUNTIME_READY_MARKER), { force: true });
  await stageRuntimeSources(bundle, project);
  await promoteLegacyRuntimeCaches(project);
  // A promoted legacy cache can carry interrupted downloads of its own.
  await pruneInterruptedUvDownloads(runtimeUvCache(project));
  const tools = join(project, '.tools');
  const privateUv = join(tools, process.platform === 'win32' ? 'uv.exe' : 'uv');
  if (
    !uv &&
    (await stat(privateUv).then(
      (info) => info.isFile(),
      () => false,
    ))
  )
    uv = privateUv;
  // #2971: uv and pip unpack wheels into the temp dir. Left at the system default
  // it fills the system drive even when the runtime was placed on another one.
  const downloadRegion = await effectiveRegion(region, signal);
  const scratch = join(project, '..', '.tmp');
  await mkdir(scratch, { recursive: true });
  const env: NodeJS.ProcessEnv = {
    ...downloadProxyEnv(),
    ...runtimeDownloadEnv(downloadRegion),
    UV_PROJECT_ENVIRONMENT: join(project, '.venv'),
    // Keep immutable downloads beside the replaceable project. Clean & Retry can
    // rebuild a broken venv without paying the multi-gigabyte transfer twice.
    UV_CACHE_DIR: runtimeUvCache(physicalProject),
    // The venv keeps the shorter AppData path: moving it would lengthen every
    // package path towards the Windows limit.
    UV_PYTHON_INSTALL_DIR: join(physicalProject, '..', '.python'),
    TEMP: scratch,
    TMP: scratch,
    TMPDIR: scratch,
  };
  if (physicalProject !== project) {
    downloads.log?.(
      'Windows redirects AppData for this Store app; giving uv the real folder for Python and its cache.',
    );
  }
  downloads.log?.(
    `Download settings: UV_HTTP_TIMEOUT=${env.UV_HTTP_TIMEOUT}, UV_HTTP_CONNECT_TIMEOUT=${env.UV_HTTP_CONNECT_TIMEOUT}, UV_HTTP_RETRIES=${env.UV_HTTP_RETRIES}; proxy configured: ${Object.keys(env).some((key) => /^(https?|all)_proxy$/i.test(key))}`,
  );
  if (!uv) {
    phase('downloading_uv');
    await mkdir(tools, { recursive: true });
    const windows = process.platform === 'win32';
    const script = join(tools, windows ? 'install.ps1' : 'install.sh');
    const installer = await downloadRuntimeInstaller(
      `https://astral.sh/uv/${UV_VERSION}/install.${windows ? 'ps1' : 'sh'}`,
      env,
      signal,
    );
    await writeFile(script, installer);
    signal.throwIfAborted();
    await run(
      windows ? 'powershell.exe' : 'sh',
      windows
        ? ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script]
        : [script],
      project,
      { ...env, UV_UNMANAGED_INSTALL: tools, UV_NO_MODIFY_PATH: '1' },
    );
    uv = join(tools, windows ? 'uv.exe' : 'uv');
  }
  signal.throwIfAborted();
  // New environments must not borrow another application's Python from PATH.
  // Existing compatible environments are kept; Clean & Retry rebuilds explicitly.
  phase('installing_deps');
  // Heal an existing environment first so its interpreter can run the probes
  // below (and uv's own interpreter query) instead of dying in `site` (#1783).
  // Repair is best-effort; the interpreter/import probes remain authoritative.
  await asciiSafePthFiles(join(project, '.venv')).catch(() => []);
  if (await discardHalfMadeVenv(project, downloads.keepExistingFiles)) {
    downloads.log?.(
      'The Python environment was left unfinished; making it again. Downloaded packages are reused.',
    );
  }
  const interpreterExists = await stat(runtimePython(project)).then(
    (info) => info.isFile(),
    () => false,
  );
  const inspect = () =>
    inspectRuntimeInterpreter(
      runtimePython(project),
      project,
      run,
      signal,
      windowsRocm,
      managedPythonRequest() === WIN_ARM64_PYTHON_REQUEST,
      RUNTIME_IMPORT_PROBE,
      RUNTIME_NATIVE_IMPORT_PROBE,
      RUNTIME_REPAIR_PACKAGES,
      () => diagnoseNativeRuntime(project, run),
    );
  let inspected = interpreterExists
    ? await inspect()
    : {
        existingPython: false,
        repairPackages: [] as string[],
        missingSystemLibraries: [] as string[],
      };
  // Only for an interpreter that stays: one of the wrong architecture is replaced instead.
  // A package that does not load may lack a library too: Windows ROCm is not diagnosed
  // by the inspection, and an outdated library is not a missing one.
  const { length: unhealthy } = [...inspected.missingSystemLibraries, ...inspected.repairPackages];
  if (inspected.existingPython && unhealthy && process.platform === 'win32') {
    const python = runtimePython(project);
    await checkWindowsLibraries(bundle, python, project, env, run, signal, downloads.log);
    inspected = await inspect();
  }
  const { existingPython, repairPackages, missingSystemLibraries } = inspected;
  if (missingSystemLibraries.length) {
    // The wheels are fine; this Windows system is missing a library they
    // link against. Say so instead of downloading gigabytes that cannot
    // supply a system file (#3058).
    throw missingSystemLibraryError(missingSystemLibraries);
  }
  let pythonArgs = existingPython
    ? ['--python', runtimePython(project)]
    : ['--managed-python', '--python', managedPythonRequest()];
  if (!existingPython) {
    const direct = await interpreterCanary(
      bundle,
      uv,
      project,
      env,
      run,
      signal,
      downloads,
      region === 'auto' && !process.env.UV_PYTHON_INSTALL_MIRROR,
    );
    // uv's own minor-version link is broken here (#4487): name the interpreter
    // itself so the sync never has to validate that link.
    if (direct) pythonArgs = ['--python', direct];
  }
  const cpuTorch = torch.variant === 'cpu';
  const linuxRocm = process.platform === 'linux' && torch.variant === 'rocm';
  const legacyCuda = torch.variant === 'cu126';
  const overlayTorch = cpuTorch || linuxRocm || legacyCuda;
  // A failed native import may leave distribution metadata intact, so uv's
  // ordinary sync would otherwise consider the broken wheel already satisfied.
  const torchPackages: readonly string[] = RUNTIME_REPAIR_PACKAGES;
  // CPU and Linux ROCm never sync the lock's CUDA torch. Repair their native
  // wheels through the matching pip overlay below, not the frozen CUDA sync.
  const repairArgs = repairPackages
    .filter((name) => !overlayTorch || !torchPackages.includes(name))
    .flatMap((name) => ['--reinstall-package', name]);
  signal.throwIfAborted();
  if (repairPackages.length && !resuming) {
    // uv may hardlink installed files to its unpacked wheel cache. A corrupted
    // native file can therefore poison the cached copy too; evict only this
    // package from the app-private cache before reinstalling its locked wheel.
    // Not on a resume: there the import fails because the interrupted attempt
    // never finished installing, and uv only adds finished wheels to its cache,
    // so evicting would throw away gigabytes already downloaded (#3475).
    await run(uv, ['cache', 'clean', ...repairPackages], project, env);
    signal.throwIfAborted();
  }
  const cudaPackages = overlayTorch
    ? cudaOnlyPackages(await readFile(join(project, 'uv.lock'), 'utf8'))
    : [];
  // cu126 needs the nvidia-* runtime wheels it pins; the overlay install below
  // replaces whichever versions are present, so they are skipped, not removed.
  if (overlayTorch && !legacyCuda && existingPython && cudaPackages.length) {
    // A CUDA sync may finish before verification updates .runtime-torch.
    // Remove its runtime payloads independently of that historical marker,
    // keeping matching CPU/ROCm torch and shared locked dependencies intact.
    signal.throwIfAborted();
    await run(
      uv,
      ['pip', 'uninstall', '--python', runtimePython(project), ...cudaPackages],
      project,
      env,
    );
    signal.throwIfAborted();
  }
  // A newly installed overlay supersedes the last verified variant even if
  // verification was interrupted. Older installs have only .runtime-torch.
  const keepTorchOverlay =
    overlayTorch &&
    existingPython &&
    (await readFile(join(project, TORCH_OVERLAY_MARKER), 'utf8').catch(() =>
      readFile(join(project, RUNTIME_TORCH_MARKER), 'utf8').catch(() => ''),
    )) === torch.variant;
  if (!keepTorchOverlay) await rm(join(project, TORCH_OVERLAY_MARKER), { force: true });
  // The lock resolves torch to the CUDA build (and, on Linux, ~3 GB of nvidia-*
  // runtime wheels) for every Linux/Windows x64 host. CPU and Linux ROCm lay
  // down their own torch wheels after syncing the remaining locked dependencies.
  const skipArgs = windowsRocm
    ? windowsRocmSyncArgs(await readFile(join(project, 'uv.lock'), 'utf8'))
    : overlayTorch
      ? [
          // Exact sync uninstalls every skipped package, so each Resume or
          // Repair would remove the matching CPU/ROCm overlay (#3475). A
          // switch from CUDA must still remove its multi-GB runtime wheels.
          ...(keepTorchOverlay || legacyCuda ? ['--inexact'] : []),
          ...[...torchPackages, ...cudaPackages].flatMap((name) => ['--no-install-package', name]),
        ]
      : [];
  const syncArgs = ['sync', '--frozen', '--no-dev', ...pythonArgs, ...repairArgs, ...skipArgs];
  const mirror =
    region === 'auto'
      ? await autoPypiMirror(project, signal, downloads)
      : pypiFilesMirror(downloadRegion);
  const usesPytorchServer =
    cpuTorchApplies(process.platform, process.arch) && !windowsRocm && !linuxRocm;
  const torchMirror =
    region !== 'auto'
      ? pytorchFilesMirror(downloadRegion)
      : usesPytorchServer
        ? await autoPytorchMirror(project, signal, downloads)
        : null;
  // Auto may still move to it when PyTorch's server turns out blocked or crawling.
  const torchFallbackMirror =
    usesPytorchServer && region === 'auto' && !torchMirror ? PYTORCH_FILES_MIRROR : null;
  const prefetch = (minBytes?: number) =>
    prefetchLockedWheels(
      uv!,
      project,
      syncArgs,
      env,
      run,
      signal,
      mirror,
      requiredBytes,
      { ...downloads, torchMirror },
      // Auto may leave a crawling PyPI link for the mirror, as the sync does.
      region === 'auto' && !mirror ? AUTO_PYPI_MIRROR : null,
      torchFallbackMirror,
      minBytes,
    ).catch((error: unknown) => {
      signal.throwIfAborted();
      downloads.log?.(
        `Fetching packages ahead of uv failed (${errorSummary(error)}); uv will download them.`,
      );
      return new Map<string, string>();
    });
  let localUrls = await prefetch();
  let lostDownload = false;
  let pypiIndex: NodeJS.ProcessEnv = {};
  // A mirror failure falls back to the origin first; only when that also hits a
  // temporary server or network fault does the whole sync repeat.
  await retryTransientDownload(
    async () => {
      // A stalled uv leaves unfinished wheels it cannot resume; drop them before each attempt.
      await pruneInterruptedUvDownloads(runtimeUvCache(project));
      if (lostDownload) {
        // uv would start the file over and lose it at the same place again.
        localUrls = new Map([...localUrls, ...(await prefetch(PREFETCH_RETRY_MIN_BYTES))]);
      }
      lostDownload = true;
      await syncLockedWithMirror(
        project,
        mirror,
        async (index, args) => {
          await run(uv!, [...syncArgs, ...args], project, { ...env, ...index });
          // The steps after this one need the same index.
          pypiIndex = index;
        },
        signal,
        {
          ...downloads,
          torchMirror,
          resumeDownloads: async () => {
            await pruneInterruptedUvDownloads(runtimeUvCache(project));
            const fetched = await prefetch(PREFETCH_RETRY_MIN_BYTES);
            localUrls = new Map([...localUrls, ...fetched]);
            return fetched;
          },
          allowOriginMirrorFallback: region === 'auto',
          buildTools: (from) =>
            pinnedBuildToolArgs({
              dir: buildToolDir(project),
              mirror: from,
              fallbackMirror: region === 'auto' ? AUTO_PYPI_MIRROR : null,
              env,
              signal,
            }),
        },
        localUrls,
        // The subprocess also inherits the user's own UV_PYTHON_INSTALL_MIRROR.
        githubReleaseProxy({ ...process.env, ...env }),
      );
    },
    signal,
    downloads.log,
  );
  signal.throwIfAborted();
  Object.assign(env, pypiIndex);
  // The sync succeeded, so uv has every wheel now: prefetched copies and any
  // resume parts left by a failed segmented fetch only take space.
  await clearPrefetchedWheels(runtimeWheelPrefetchDir(project));
  await clearPrefetchedWheels(buildToolDir(project));
  const retryDownload = (step: () => Promise<unknown>) =>
    retryTransientDownload(
      async () => {
        await pruneInterruptedUvDownloads(runtimeUvCache(project));
        await step();
      },
      signal,
      downloads.log,
    );
  const lockText = await readFile(join(project, 'uv.lock'), 'utf8').catch(() => '');
  // The PyTorch overlays, fetched resumably where possible before `uv pip install`.
  let legacyFallback = '';
  const torchOverlay = (args: readonly string[]) =>
    installTorchOverlay({
      uv: uv!,
      project,
      wheelRoot: physicalProject,
      python: runtimePython(project),
      args,
      repair: repairPackages,
      env,
      run,
      signal,
      log: downloads.log,
      transfer: downloads.transfer,
      torchMirror,
      torchFallbackMirror,
      known: lockedOverlayWheels(lockText, args),
      // Only the Linux CUDA 12.6 build needs packages the lock does not hold.
      depsLocked: cpuTorch || process.platform === 'win32' || Boolean(legacyFallback),
    });
  if (cpuTorch) {
    await retryDownload(() =>
      torchOverlay([
        ...repairPackages
          .filter((name) => torchPackages.includes(name))
          .flatMap((name) => ['--reinstall-package', name]),
        ...CPU_TORCH_PINS,
        ...CPU_TORCH_ARGS,
      ]),
    );
    signal.throwIfAborted();
  }
  // A stale reason from an earlier cu126 attempt must not outlive a switch to any other variant.
  await rm(join(project, LEGACY_CUDA_FALLBACK_MARKER), { force: true });
  await rm(join(project, LIBCUDA_FALLBACK_SEEN), { force: true });
  if (legacyCuda) {
    try {
      await retryDownload(() =>
        torchOverlay([
          ...repairPackages
            .filter((name) => torchPackages.includes(name))
            .flatMap((name) => ['--reinstall-package', name]),
          ...LEGACY_CUDA_PINS,
          ...LEGACY_CUDA_ARGS,
        ]),
      );
      signal.throwIfAborted();
      const verdict = parseLegacyCudaProbe(
        await run(runtimePython(project), ['-c', LEGACY_CUDA_PROBE], project, env, {
          timeoutMs: CANARY_TIMEOUT_MS,
          quiet: true,
        }).catch((error: { stdout?: string }) => error?.stdout),
      );
      if (!verdict.ok) legacyFallback = verdict.reason;
    } catch (error) {
      signal.throwIfAborted();
      legacyFallback = `the CUDA 12.6 PyTorch install failed: ${String((error as Error)?.message ?? error).slice(0, 200)}`;
    }
    if (legacyFallback) {
      legacyFallback = scrubText(legacyFallback).slice(0, 300);
      // Same outcome as before this build existed: PyTorch engines on the CPU.
      // The cu128 build has no kernels for these cards, so it is no fallback.
      downloads.log?.(
        `Legacy NVIDIA CUDA 12.6 build rejected (${legacyFallback}); using the CPU build.`,
      );
      await retryDownload(() =>
        torchOverlay([
          '--reinstall-package',
          'torch',
          '--reinstall-package',
          'torchaudio',
          '--reinstall-package',
          'torchvision',
          ...CPU_TORCH_PINS,
          ...CPU_TORCH_ARGS,
        ]),
      );
      signal.throwIfAborted();
      await writeFile(join(project, LEGACY_CUDA_FALLBACK_MARKER), legacyFallback);
      await writeFile(
        join(project, LIBCUDA_FALLBACK_SEEN),
        (await libcudaFingerprints({ ...process.env, ...env })).join('\n'),
      );
    }
  }
  if (windowsRocm) {
    await retryDownload(() =>
      run(runtimePython(project), ['-m', WINDOWS_ROCM_MODULE, '--uv', uv], project, env),
    );
    signal.throwIfAborted();
  } else if (torch.variant === 'rocm') {
    await retryDownload(() =>
      torchOverlay(rocmTorchInstallArgs(process.env.OMNIVOICE_TORCH_INDEX || ROCM_TORCH_INDEX)),
    );
    signal.throwIfAborted();
  }
  // From here a failed check must not cost the PyTorch download again: without
  // this, the next attempt's exact sync would uninstall the finished overlay.
  if (cpuTorch || linuxRocm) await writeFile(join(project, TORCH_OVERLAY_MARKER), torch.variant);
  // Every overlay is installed: any partial left by an earlier attempt is junk.
  await clearPrefetchedWheels(torchOverlayDir(physicalProject));
  await ensureCudnn8Compat(uv, project, run, env, signal, legacyFallback ? 'cpu' : torch.variant, {
    log: downloads.log,
    transfer: downloads.transfer,
    mirror,
    fallbackMirror: region === 'auto' && !mirror ? AUTO_PYPI_MIRROR : null,
  });
  signal.throwIfAborted();
  // A non-English profile path in uv's editable .pth crashes Python 3.11 at
  // startup on a non-UTF-8 Windows code page (#1783).
  await asciiSafePthFiles(join(project, '.venv')).catch(() => []);
  phase('verifying');
  if (windowsRocm) {
    await run(
      runtimePython(project),
      ['-c', WINDOWS_ROCM_IMPORT_PREFIX + RUNTIME_IMPORT_PROBE],
      project,
      env,
      { timeoutMs: WINDOWS_ROCM_IMPORT_TIMEOUT_MS },
    );
    await run(runtimePython(project), ['-m', WINDOWS_ROCM_MODULE, '--verify-only'], project, env);
  } else {
    for (let attempt = 0; ; attempt++) {
      try {
        await run(runtimePython(project), ['-c', RUNTIME_IMPORT_PROBE], project);
        break;
      } catch (error) {
        signal.throwIfAborted();
        // A fresh install on a Windows system without the Visual C++ runtime
        // cannot verify either, and no wheel can supply the missing file (#3058).
        const diagnosis = await diagnoseNativeRuntime(project, run);
        signal.throwIfAborted();
        // uv may have picked another private Python than the one checked before
        // the downloads. Supply its libraries too, and check once more (#5150).
        if (
          attempt === 0 &&
          process.platform === 'win32' &&
          (await supplyBundledLibraries(bundle, env.UV_PYTHON_INSTALL_DIR!, diagnosis).catch(
            () => false,
          ))
        ) {
          downloads.log?.('Supplied the Windows libraries that come with VoiceStudio.');
          continue;
        }
        if (diagnosis.missingSystemLibraries.length) {
          throw missingSystemLibraryError(diagnosis.missingSystemLibraries);
        }
        // An outdated system Visual C++ runtime crashes newer C++ wheels such as
        // sentencepiece 0.2.2 with an access violation; say so and how to fix it (#3293).
        throw outdatedSystemLibraryError(error, diagnosis) ?? importFailure(error);
      }
    }
    if (torch.variant === 'rocm') {
      // With an untagged OMNIVOICE_TORCH_INDEX mirror the bare pins can resolve
      // to ordinary wheels; never mark such a runtime ROCm-ready.
      try {
        await run(runtimePython(project), ['-c', ROCM_TORCH_PROBE], project);
      } catch {
        // A failed HIP probe invalidates both the new overlay and any
        // earlier successful ROCm check for this same environment.
        await rm(join(project, RUNTIME_TORCH_MARKER), { force: true });
        await rm(join(project, TORCH_OVERLAY_MARKER), { force: true });
        throw new Error(ROCM_TORCH_PROBE_FAILURE);
      }
    }
  }
  signal.throwIfAborted();
  await writeFile(
    join(project, RUNTIME_TORCH_MARKER),
    windowsRocm ? 'windows-rocm' : legacyFallback ? 'cpu' : torch.variant,
  );
  // The ready marker is written last and is authoritative: it supersedes the
  // install marker even if removing that marker below fails (#3475).
  await writeFile(
    join(project, RUNTIME_READY_MARKER),
    await dependencyStamp(bundle, torch.variant),
  );
  // Windows briefly locks a freshly written file while antivirus or the indexer
  // scans it; retry instead of failing a finished install on that lock.
  await rm(join(project, RUNTIME_INSTALLING_MARKER), {
    force: true,
    maxRetries: 5,
    retryDelay: 200,
  }).catch(() => undefined);
}

/** Move caches created by Electron runtime v1 outside the replaceable project. */
export async function promoteLegacyRuntimeCaches(project: string): Promise<void> {
  for (const name of ['.uv-cache', '.python']) {
    const legacy = join(project, name);
    const shared = join(project, '..', name);
    const [legacyInfo, sharedInfo] = await Promise.all([
      stat(legacy).catch(() => null),
      stat(shared).catch(() => null),
    ]);
    if (!legacyInfo?.isDirectory() || sharedInfo) continue;
    await renameWithRetry(legacy, shared, DIRECTORY_RENAME);
  }
}
