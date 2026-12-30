import { assertOutsideAppFolder, isInAppFolder } from './app-folder';
import { realFolderOf, storeRuntimeRoot } from './store-folder';
import { readableProbeLine } from './runtime-import-probe';
import { renameSyncWithRetry } from './rename-retry';
import { replaceFileSync } from './replace-file-sync';
import { localDataIdentity } from './local-data-identity';
import { decideMissingRuntime, runtimeWasInstalled } from './runtime-repair';
import { windowsRocmInstalled, windowsRocmRequested } from './runtime-windows-rocm';
import { runtimeProjectReady } from './runtime-readiness';
import {
  cpuSetupOffered,
  forgetSavedCpuChoice,
  rememberTorchVariant,
  saveTorchVariant,
  savedCpuChoiceActive,
} from './torch-choice';
import { runRuntimeProbe } from './runtime-probe';
import {
  needsManagedRuntime,
  selectedPythonPath,
  validatePythonRuntime,
} from './runtime-python-selection';
import { RuntimeLaunchRefusedError } from './runtime-launch-refusal';
import { pypiFilesHost } from './pypi-mirror';
import { SetupLog, scrubSetupText } from './setup-log';
import { checkSetupConnection, setupProbeUrl } from './setup-connection-check';
import { downloadProxyEnv } from './proxy-env';
import { modelDownloadProxy, refreshSystemProxy } from './system-proxy';
import {
  installRuntime,
  MISSING_SYSTEM_LIBRARY_CODE,
  OUTDATED_SYSTEM_LIBRARY_CODE,
  TORCH_DLL_INIT_FAILED_CODE,
  RUNTIME_FILES_LOCKED_CODE,
  RUNTIME_READY_MARKER,
  promoteLegacyRuntimeCaches,
  runtimeDependenciesReady,
  runtimeDownloadHosts,
  cpuTorchApplies,
  resolveTorchVariant,
  primeTorchVariantProbe,
  managedPythonRequest,
  runtimeInstallInterrupted,
  runtimePython,
  runtimeUvCache,
  stageRuntimeSources,
  type RuntimeRegion,
  runtimeRequiredGib,
} from './runtime-project';
import { setupErrorOutput, setupOutputIssue, shortSetupError } from './setup-output';
import { detectSetupHardware, type SetupHardware } from './setup-hardware';
import { collectHostSnapshot, freeGb, type HostSnapshot } from './host-snapshot';
import {
  collectFaultFacts,
  collectTrustFacts,
  programBasename,
  runProbe,
  type FaultFacts,
  type TrustFacts,
} from './install-doctor';
import { isNativeFaultExit } from '../shared/utils/nativeExit';
import {
  busyDataFolder,
  busyDataFolderMessage,
  dataStorageMessage,
  classifyInstallFailure,
  launchRefused,
  refusedProgram,
  type InstallFailure,
} from '../shared/utils/installFailure';
import { runtimeSetupSupported } from './distribution';
import { bundledPython, bundledRuntimeEnv } from './bundled-runtime';
import { asciiSafePthFiles } from './pth-ascii';
import { devProbeStamped, writeDevProbeStamp } from './dev-probe-stamp';
import { applyWeightLoadFallback, CrashJournal } from './crash-journal';
import { AutoRestartBudget } from './backend-auto-restart';
import { pinComputeDeviceToCpu } from './compute-device-pref';
import { nativeFaultSummary } from '../shared/utils/crashReport';
import {
  backendLogEvidence,
  backendStartupFailure,
  isBrokenEnvironmentOutput,
  STARTUP_TIMEOUT_ADVICE,
  windowsLoadBlock,
  withoutBackendLogEvidence,
  type WindowsLoadBlock,
} from '../shared/utils/backendOutput';
import { MAX_MSG_CHARS } from '../shared/utils/bugReportDocument';
import { availableBackendPort } from './backend-port';
import { scopedStorage, scopedStorageEnv } from './storage-scope';
import { legacyStorageEnv } from './legacy-storage';
import { ENDED_RUNS_ENV, RUN_ID_ENV, recordEndedRun, type BackendRun } from './backend-run-end';
import { randomUUID } from 'node:crypto';
import { spawn, spawnSync, type ChildProcess, type StdioOptions } from 'node:child_process';
import { EventEmitter } from 'node:events';
import {
  accessSync,
  constants,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { access, lstat, open, rm, stat } from 'node:fs/promises';
import { cpus, homedir, release, totalmem } from 'node:os';
import { basename, dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { app } from 'electron';
import { APP_ORIGIN } from './protocol';
import type {
  BackendConnection,
  BackendStage,
  BackendStatus,
  NativeCrashRecord,
  RemoteBackendProbe,
  SetupConnectionCheck,
} from '../preload/index.d';
import {
  loadRemoteBackend,
  probeRemoteBackend,
  remoteWebSocketUrl,
  saveRemoteBackend,
  type RemoteSession,
} from './remote-backend';
import { toolSearchDirs, toolSearchDirsAsync } from './tool-path';
import { SetupProgressTracker, cleanProcessLine, downloadStallExceeded } from './setup-progress';
import {
  SetupDownloadReporter,
  runtimeFailureDownloadSource,
  inFlightDownloadBytes,
} from './setup-downloads';
import { scrubText } from '../shared/utils/scrub';
import { SUPERVISE_ACTIVE_MS as SUPERVISE_POLL_MS, superviseDelayMs } from './supervise-cadence';
import { DEFAULT_BACKEND_PORT } from '../../../config/app-config.mjs';

const DEFAULT_BUDGET_S = 300;
const READY_POLL_SCHEDULE_MS = [40, 80, 120, 200, 300, 500] as const;

/** Fast stepped backoff for startup/attach readiness probes so ready backends are detected within ~40-80ms. */
export function readyPollDelayMs(attempt: number): number {
  const index = Math.min(Math.max(0, attempt), READY_POLL_SCHEDULE_MS.length - 1);
  return READY_POLL_SCHEDULE_MS[index];
}
/** Allow another VoiceStudio shell to take ownership without showing a false crash. */
const REPLACEMENT_ATTACH_GRACE_MS = 10_000;
const PROBE_TIMEOUT_MS = 1500;
const SHUTDOWN_INTENT_TIMEOUT_MS = 1000;
/** Consecutive supervisor probe misses (2 s apart) before a ready backend is declared gone. */
const SUPERVISE_MISSES = 3;
/**
 * Consecutive probes that got an HTTP answer which was not a healthy /health
 * (about a minute at the supervisor's cadence) before the backend is reported
 * as unhealthy. A listener that answers is alive, so this is never `crashed`
 * and never "busy" — it is a different, accurate state, and it still clears
 * itself as soon as a probe comes back healthy.
 */
const SUPERVISE_REJECTIONS = 15;
const REMOTE_AUTH_CHECK_TIMEOUT_MS = 5000;
/** Healthy supervise ticks (2 s apart) between credential re-checks of an auth_required remote. */
const AUTH_RECHECK_TICKS = 15;
/**
 * Stages a later successful /health probe must retire back to `ready` (#2430).
 * `unresponsive` is a live-but-busy backend, not a failure: the supervisor
 * already proved the process is alive, so the health loop owns clearing it.
 */
const RECOVERABLE_STAGES: ReadonlySet<BackendStage> = new Set<BackendStage>([
  'failed',
  'unresponsive',
]);
const LOG_RING_LINES = 200;
const LOG_TAIL_LINES = 40;
/** EX_CONFIG (sysexits.h): backend/main.py exits with it when the port is taken (#1223). */
const EXIT_PORT_IN_USE = 78;

/**
 * The desktop shell starts `python -m uvicorn`, not backend/main.py's
 * `__main__`, so main.py's own bind diagnostics (exit 78 / permission-denied
 * text) never run. uvicorn instead exits 3 after logging asyncio's
 * "[Errno N] error while attempting to bind on address ..." line. The errno
 * is locale-independent, so classify on it (#3020).
 */
export function bindFailureFromLog(text: string): 'in_use' | 'denied' | null {
  const match = /\[Errno (-?\d+)\] error while attempting to bind on address/.exec(text);
  if (!match) return null;
  const errno = Number(match[1]);
  if ([48, 98, 10048].includes(errno)) return 'in_use';
  if ([13, 10013].includes(errno)) return 'denied';
  return null;
}
const POSIX_SIGKILL_AFTER_MS = 2000;
const TAURI_APP_ID = 'com.debpalash.omnivoice-studio';
const RUNTIME_LOCATION_FILE = 'runtime-location.json';
const RUNTIME_PREFERENCES_FILE = 'runtime-preferences.json';
const RUNTIME_REGIONS = new Set<RuntimeRegion>(['auto', 'global', 'china', 'russia', 'restricted']);

/** Pipe closures emitted while a child is exiting are lifecycle signals, not failures. */
export function isExpectedPipeClose(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false;
  const code = (error as NodeJS.ErrnoException).code;
  return code === 'EPIPE' || code === 'ECONNRESET' || code === 'ERR_STREAM_PREMATURE_CLOSE';
}

interface RuntimeLocationConfig {
  root: string;
  owned: boolean;
  /** Chosen during first-run setup: data, models and temp live beside the runtime. */
  scoped: boolean;
  /** Runtime folders the location already held when picked; cleanup never removes them. */
  existing?: string[];
  /** The data folder that already held voices and projects when the location changed. */
  library?: string;
}

function runtimePreferencesPath(): string {
  return join(app.getPath('userData'), RUNTIME_PREFERENCES_FILE);
}

function loadRuntimeRegion(): RuntimeRegion {
  try {
    const value = JSON.parse(readFileSync(runtimePreferencesPath(), 'utf8')) as {
      region?: unknown;
    };
    return typeof value.region === 'string' && RUNTIME_REGIONS.has(value.region as RuntimeRegion)
      ? (value.region as RuntimeRegion)
      : 'auto';
  } catch {
    return 'auto';
  }
}

const UVICORN_ARGS = ['uvicorn', 'main:app', '--app-dir', 'backend', '--host', '127.0.0.1'];

export type StatusListener = (status: BackendStatus) => void;

export function resolvePort(): number {
  const raw = Number(process.env.OMNIVOICE_PORT);
  return Number.isInteger(raw) && raw > 0 && raw < 65536 ? raw : DEFAULT_BACKEND_PORT;
}

/** Hosts at or below this are "low-spec": a cold backend import is disk/CPU-bound. */
const LOW_SPEC_CORES = 4;
const LOW_SPEC_MEMORY_BYTES = 8 * 1024 ** 3;
const LOW_SPEC_BUDGET_FACTOR = 2;
/** A backend that keeps talking may be given at most this many budgets in total. */
const MAX_BUDGET_EXTENSIONS = 3;

/**
 * The default readiness budget, doubled on a small host (#2445). A machine with
 * no dedicated GPU is usually also short on cores and RAM, and its first start
 * after an install is the slowest: antivirus scans the freshly written native
 * libraries while a handful of cores import torch and the whole backend. That
 * is slow, not broken, so it must not be failed at the budget sized for a
 * workstation. An explicit `OMNIVOICE_STARTUP_BUDGET_S` always wins. This only
 * stretches a timeout - it never changes what a feature does - so it is not a
 * cross-platform behavior difference.
 */
export function defaultStartupBudgetS(cores = cpus().length, memoryBytes = totalmem()): number {
  const small = cores <= LOW_SPEC_CORES || memoryBytes <= LOW_SPEC_MEMORY_BYTES;
  return small ? DEFAULT_BUDGET_S * LOW_SPEC_BUDGET_FACTOR : DEFAULT_BUDGET_S;
}

function startupBudgetMs(): number {
  const raw = Number(process.env.OMNIVOICE_STARTUP_BUDGET_S);
  return (Number.isFinite(raw) && raw >= 0 ? raw : defaultStartupBudgetS()) * 1000;
}

/**
 * When the readiness wait should give up. `base` is the plain budget; a backend
 * that has printed something within the last half-budget is alive and
 * progressing (migrations, model-directory scans), so the deadline slides to
 * stay half a budget past its last output, never beyond `MAX_BUDGET_EXTENSIONS`
 * budgets in total. A silent or wedged backend still fails at `base`.
 */
export function readinessDeadline(
  startedAt: number,
  budgetMs: number,
  lastOutputAt: number,
): number {
  const base = startedAt + budgetMs;
  if (lastOutputAt <= 0) return base;
  const ceiling = startedAt + budgetMs * MAX_BUDGET_EXTENSIONS;
  return Math.max(base, Math.min(ceiling, lastOutputAt + budgetMs / 2));
}

/**
 * `OMNIVOICE_BACKEND_CMD` override, mirroring the Tauri shell: a JSON array when
 * it starts with `[` (paths with spaces survive), else whitespace-split.
 */
export function parseBackendCmdOverride(raw: string | undefined): string[] | null {
  const text = raw?.trim() ?? '';
  if (!text) return null;
  let argv: unknown;
  if (text.startsWith('[')) {
    try {
      argv = JSON.parse(text);
    } catch {
      return null;
    }
  } else {
    argv = text.split(/\s+/);
  }
  if (!Array.isArray(argv) || !argv.every((a): a is string => typeof a === 'string')) return null;
  if (argv.length === 0 || argv[0].trim() === '') return null;
  return argv;
}

/** Repo checkout in dev (`electron/..`), the bundled resources dir when packaged. */
export function backendRoot(): string {
  if (app.isPackaged) return process.resourcesPath;
  // app.getAppPath() is electron/ under `electron-vite dev|preview` but
  // electron/out when the built entry is launched directly (`electron
  // out/main/index.js`), so walk up until the repo checkout is found.
  let dir = app.getAppPath();
  for (let i = 0; i < 6; i++) {
    if (existsSync(join(dir, 'backend', 'main.py')) && existsSync(join(dir, 'pyproject.toml'))) {
      return dir;
    }
    const parent = resolve(dir, '..');
    if (parent === dir) break;
    dir = parent;
  }
  return resolve(app.getAppPath(), '..');
}

export function bundledUvPath(resourcesPath: string, platform = process.platform): string {
  return join(resourcesPath, 'tools', platform === 'win32' ? 'uv.exe' : 'uv');
}

/** Whether this host has no installable managed AI runtime. */
export function isUnsupportedPlatform(platform = process.platform, arch = process.arch): boolean {
  return platform === 'darwin' && arch === 'x64';
}

/**
 * Why this host cannot install the local runtime, if it cannot (#2598).
 *
 * An x64 process on macOS is either a real Intel Mac or the Intel build
 * running through Rosetta on Apple Silicon. Both resolve x86_64 wheels and
 * fail, but only the second has a fix on the same machine: install the
 * Apple Silicon build. Telling that user "this Intel Mac is unsupported"
 * sends them to a remote backend they do not need.
 */
export function platformSetupIssue(
  platform = process.platform,
  arch = process.arch,
  translated = app.runningUnderARM64Translation === true,
): 'unsupported_platform' | 'wrong_architecture' | undefined {
  if (!isUnsupportedPlatform(platform, arch)) return undefined;
  return translated ? 'wrong_architecture' : 'unsupported_platform';
}

function usableFile(path: string): boolean {
  try {
    if (!existsSync(path)) return false;
    const stat = statSync(path);
    if (!stat.isFile() || stat.size <= 0) return false;
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * The uv to hand the backend: the user's own non-blank pin, else the one this shell
 * located. A blank value is dropped rather than passed on, because the backend reads
 * any set value as "the shell tried and failed" instead of falling back to PATH.
 */
export function bundledUvEnv(
  pinned: string | undefined,
  locate: () => string | null,
): string | undefined {
  if (pinned?.trim()) return pinned;
  return locate() ?? undefined;
}

function findUv(): string | null {
  if (app.isPackaged && process.resourcesPath) {
    const bundled = bundledUvPath(process.resourcesPath);
    if (usableFile(bundled)) return bundled;
  }
  const names = process.platform === 'win32' ? ['uv.exe', 'uv'] : ['uv'];
  const dirs = toolSearchDirs();
  for (const dir of dirs) {
    for (const name of names) {
      const candidate = join(dir, name);
      if (usableFile(candidate)) return candidate;
    }
  }
  return null;
}

/** Off-main-thread twin of findUv() for diagnostics: a stalled PATH drive must not block the event loop. */
async function findUvAsync(): Promise<string | null> {
  const usable = async (path: string) => {
    try {
      const info = await stat(path);
      if (!info.isFile() || info.size <= 0) return false;
      await access(path, constants.X_OK);
      return true;
    } catch {
      return false;
    }
  };
  if (app.isPackaged && process.resourcesPath) {
    const bundled = bundledUvPath(process.resourcesPath);
    if (await usable(bundled)) return bundled;
  }
  const names = process.platform === 'win32' ? ['uv.exe', 'uv'] : ['uv'];
  for (const dir of await toolSearchDirsAsync()) {
    for (const name of names) {
      const candidate = join(dir, name);
      if (await usable(candidate)) return candidate;
    }
  }
  return null;
}

function venvPython(root: string): string {
  return process.platform === 'win32'
    ? join(root, '.venv', 'Scripts', 'python.exe')
    : join(root, '.venv', 'bin', 'python');
}

interface SpawnPlan {
  argv: string[];
  cwd: string;
}

interface LegacyInstallConfig {
  install_mode?: string;
  installMode?: string;
  env_dir?: string | null;
  envDir?: string | null;
  portable_dir?: string | null;
  portableDir?: string | null;
}

function legacyTauriRoots(): string[] {
  if (process.platform === 'win32') {
    return [process.env.LOCALAPPDATA, process.env.APPDATA]
      .filter((value): value is string => Boolean(value))
      .map((root) => join(root, TAURI_APP_ID));
  }
  if (process.platform === 'darwin')
    return [join(homedir(), 'Library', 'Application Support', TAURI_APP_ID)];
  return [
    join(process.env.XDG_DATA_HOME || join(homedir(), '.local', 'share'), TAURI_APP_ID),
    join(process.env.XDG_CONFIG_HOME || join(homedir(), '.config'), TAURI_APP_ID),
  ];
}

/** Candidate Tauri project roots, including its configured custom/portable location. */
export function legacyTauriRuntimeProjects(): string[] {
  const projects: string[] = [];
  for (const root of legacyTauriRoots()) {
    let config: LegacyInstallConfig = {};
    try {
      config = JSON.parse(readFileSync(join(root, 'config.json'), 'utf8')) as LegacyInstallConfig;
    } catch {
      /* A default install may not have written configuration yet. */
    }
    const mode = config.install_mode ?? config.installMode;
    const portable = config.portable_dir ?? config.portableDir;
    const custom = config.env_dir ?? config.envDir;
    if (mode === 'portable' && portable?.trim())
      projects.push(join(portable.trim(), 'env', 'project'));
    else if (custom?.trim()) projects.push(join(custom.trim(), 'project'));
    projects.push(join(root, 'project'));
  }
  return [...new Set(projects.map((project) => resolve(project)))];
}

let storeRoot: { appData: string; real: string } | null = null;

function defaultRuntimeRoot(): string {
  const appData = join(app.getPath('userData'), 'runtime');
  // Looked up once: setup, launch and cleanup must agree for the whole session.
  if (storeRoot?.appData !== appData)
    storeRoot = { appData, real: storeRuntimeRoot(appData, RUNTIME_READY_MARKER) };
  return storeRoot.real;
}

function storedRuntimeLocation(): RuntimeLocationConfig | null {
  try {
    const parsed = JSON.parse(
      readFileSync(join(app.getPath('userData'), RUNTIME_LOCATION_FILE), 'utf8'),
    ) as Partial<Record<keyof RuntimeLocationConfig, unknown>>;
    return typeof parsed.root === 'string' && isAbsolute(parsed.root)
      ? {
          // An older build recorded a Store app's default folder by its AppData path.
          root: samePath(parsed.root, join(app.getPath('userData'), 'runtime'))
            ? defaultRuntimeRoot()
            : resolve(parsed.root),
          owned: parsed.owned === true,
          scoped: parsed.scoped === true,
          ...(Array.isArray(parsed.existing)
            ? { existing: parsed.existing.filter((name) => typeof name === 'string') }
            : {}),
          ...(typeof parsed.library === 'string' && isAbsolute(parsed.library)
            ? { library: resolve(parsed.library) }
            : {}),
        }
      : null;
  } catch {
    return null;
  }
}

function storedRuntimeRoot(): string | null {
  return storedRuntimeLocation()?.root ?? null;
}

/** Voices, projects and history; the engine creates it at its first start. */
const LIBRARY_FILE = 'omnivoice.db';

/** The data folder the app hands the engine for a location; a folder set in Settings still wins. */
function launcherDataDir(location: RuntimeLocationConfig | null): string {
  const env = { ...legacyStorageEnv(legacyTauriRoots()), ...process.env };
  if (!env.OMNIVOICE_DATA_DIR?.trim()) {
    if (location?.library) return location.library;
    if (location?.scoped && !samePath(location.root, defaultRuntimeRoot()))
      return scopedStorage(location.root).data;
  }
  return backendDataDir({ env, cwd: app.getPath('userData') });
}

/**
 * The library that must stay in use when the runtime moves: voices and projects do not move
 * with it, so an empty data folder in the new place would look like they were deleted.
 */
function libraryToKeep(next: RuntimeLocationConfig): string | undefined {
  const holdsLibrary = (folder: string) => existsSync(join(folder, LIBRARY_FILE));
  const current = launcherDataDir(storedRuntimeLocation());
  const target = launcherDataDir(next);
  if (samePath(current, target) || !holdsLibrary(current) || holdsLibrary(target)) return undefined;
  return realFolderOf(join(current, LIBRARY_FILE));
}

function writeRuntimeLocation(
  root: string,
  owned: boolean,
  scoped: boolean = storedRuntimeLocation()?.scoped === true,
  existing: string[] | undefined = sameStoredRoot(root)?.existing,
): void {
  const locationFile = join(app.getPath('userData'), RUNTIME_LOCATION_FILE);
  const library =
    sameStoredRoot(root)?.library ?? libraryToKeep({ root: resolve(root), owned, scoped });
  mkdirSync(dirname(locationFile), { recursive: true });
  // An unreadable record means "default folder", so a cut-off save would forget the
  // chosen drive and set up again from scratch.
  replaceFileSync(
    locationFile,
    JSON.stringify({ root: resolve(root), owned, scoped, existing, library }),
    { mode: 0o644 },
  );
}

function sameStoredRoot(root: string): RuntimeLocationConfig | null {
  const stored = storedRuntimeLocation();
  return stored && samePath(stored.root, root) ? stored : null;
}

/** What setup and uninstall treat as the runtime's own folders inside a chosen location. */
const RUNTIME_ENTRIES = ['project', '.uv-cache', '.python', '.tmp', 'tmp', '.wheel-prefetch'];

/**
 * Runtime folder names already present in a location when the user picks it.
 * Their contents are not ours, so cleanup never removes them. An unreadable
 * folder counts as holding all of them, because that errs towards keeping files.
 */
function existingRuntimeEntries(root: string): string[] {
  try {
    const present = new Set(readdirSync(root).map((name) => name.toLowerCase()));
    return RUNTIME_ENTRIES.filter((name) => present.has(name));
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'ENOENT' ? [] : [...RUNTIME_ENTRIES];
  }
}

/** The recorded first-run location whose data/models/temp follow the runtime, if any. */
function scopedRuntimeRoot(): string | null {
  const stored = storedRuntimeLocation();
  return stored?.scoped && !samePath(stored.root, defaultRuntimeRoot()) ? stored.root : null;
}

function selectedRuntimeRoot(parent: string): string {
  const selected = resolve(parent);
  if (basename(selected).toLocaleLowerCase('en-US') === 'voicestudio') return selected;
  const root = join(selected, 'VoiceStudio');
  // The app is often installed there: D: was chosen in the installer and again here.
  // The last part stays VoiceStudio, the name every cleanup path recognises as ours.
  return isInAppFolder(root) && !isInAppFolder(selected)
    ? join(selected, 'VoiceStudio Data', 'VoiceStudio')
    : root;
}

/** File-manager metadata a new folder can hold; it is not another installation's data. */
const FOLDER_METADATA = new Set(['.ds_store', '.localized', 'desktop.ini', 'thumbs.db']);

/**
 * Whether a selected runtime root holds files Electron must not take over. The
 * folder picker can create the destination, so an existing empty folder is a
 * new destination rather than another installation.
 */
function holdsUnownedFiles(root: string): boolean {
  try {
    return readdirSync(root, { withFileTypes: true }).some(
      (entry) => !entry.isFile() || !FOLDER_METADATA.has(entry.name.toLowerCase()),
    );
  } catch (error) {
    return (error as NodeJS.ErrnoException).code !== 'ENOENT';
  }
}

/** The web UI build packaged with this app version (served to LAN devices). */
export function bundledWebUiPath(): string {
  return join(backendRoot(), 'frontend', 'dist');
}

/** The OmniVoice GGUF runtime packaged with this app version (omnivoice-tts-bundle.mjs). */
export function bundledGgufBinPath(): string {
  return join(backendRoot(), 'bin');
}

function samePath(left: string, right: string): boolean {
  const normalizedLeft = resolve(left);
  const normalizedRight = resolve(right);
  return process.platform === 'win32'
    ? normalizedLeft.toLocaleLowerCase('en-US') === normalizedRight.toLocaleLowerCase('en-US')
    : normalizedLeft === normalizedRight;
}

/** A source checkout that cannot launch, and the setup screen that explains why. */
export interface SpawnPlanError {
  error: string;
  /** Set when no local setup can succeed on this host (Intel Mac, #3584). */
  setupIssue?: 'unsupported_platform';
}

export async function resolveSpawnPlan(
  port: number,
  packagedProject?: string,
  hostIssue: ReturnType<typeof platformSetupIssue> = platformSetupIssue(),
): Promise<SpawnPlan | SpawnPlanError> {
  const root = backendRoot();
  if (app.isPackaged && !runtimeSetupSupported()) {
    if (hostIssue === 'unsupported_platform' || hostIssue === 'wrong_architecture') {
      return {
        error:
          'This Intel Mac cannot run the local VoiceStudio backend: PyTorch no longer publishes ' +
          'Intel-Mac wheels. Connect the app to a VoiceStudio backend on another computer, or ' +
          'use the Apple Silicon build on an Apple Silicon Mac.',
        setupIssue: 'unsupported_platform',
      };
    }
    return {
      argv: [bundledPython(root), '-s', '-B', '-m', ...UVICORN_ARGS, '--port', String(port)],
      cwd: root,
    };
  }
  const override = parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD);
  if (override) return { argv: override, cwd: root };
  const selectedPython = selectedPythonPath();
  if (selectedPython) {
    // The external interpreter uses bundled sources; no managed project exists yet.
    const project = root;
    const validation = await validatePythonRuntime(selectedPython, project);
    if (!validation.ok) {
      const missing = validation.missingModules?.length
        ? ` Missing modules: ${validation.missingModules.join(', ')}.`
        : '';
      return {
        error: `The selected Python runtime is not compatible${validation.version ? ` (Python ${validation.version})` : ''}.${missing} ${validation.detail ?? 'Validation failed.'} Select another interpreter or return to the managed runtime.`,
      };
    }
    // -B: never write bytecode into the app's bundled sources.
    return {
      argv: [selectedPython, '-B', '-m', ...UVICORN_ARGS, '--port', String(port)],
      cwd: project,
    };
  }
  if (app.isPackaged) {
    const project = packagedProject ?? join(defaultRuntimeRoot(), 'project');
    // Heals runtimes installed before #1783 was fixed without a repair run.
    await asciiSafePthFiles(join(project, '.venv')).catch(() => []);
    return {
      argv: [runtimePython(project), '-m', ...UVICORN_ARGS, '--port', String(port)],
      cwd: project,
    };
  }
  // Setup is explicit: `uv run` can sync gigabytes inside the health-check
  // deadline and repeat that download after every restart (#2184).
  const portArg = ['--port', String(port)];
  // PyTorch publishes no Intel-Mac wheels, so `uv sync` cannot resolve the lock
  // there and every module stays missing (#3584). Advising `setup:api` would
  // only repeat that failure; say what does work instead.
  if (hostIssue === 'unsupported_platform') {
    return {
      error:
        'This Intel Mac cannot run the local VoiceStudio backend: PyTorch no longer publishes ' +
        'Intel-Mac wheels, so `bun run setup:api` cannot install it. Connect the app to a ' +
        'VoiceStudio backend on another computer, or run the backend on an Apple Silicon Mac, ' +
        'Windows or Linux.',
      setupIssue: 'unsupported_platform',
    };
  }
  if (hostIssue === 'wrong_architecture') {
    return {
      error:
        `This checkout runs Intel (x64) Electron under Rosetta on an Apple Silicon Mac, and Intel-Mac ` +
        `PyTorch wheels do not exist. Open a native (arm64) terminal in ${root}, delete node_modules ` +
        'and .venv, run `bun install` and `bun run setup:api` with an arm64 Bun, then start the app again.',
    };
  }
  const python = venvPython(root);
  // Only a source checkout reaches this point: an installed app returned above
  // with its app-managed runtime, which the setup screen repairs in-app (#3480).
  // Retry re-runs this check, so a finished setup needs no app restart.
  const setup = `Open a terminal in ${root}, run \`bun run setup:api\`, wait for it to finish, then press Retry.`;
  if (!existsSync(python)) {
    // Not a source checkout and not a packaged app (a copied folder, a
    // download of the wrong archive): setup:api does not exist there (#2988).
    if (!existsSync(join(root, 'pyproject.toml'))) {
      return {
        error:
          `The Python environment in ${root} is missing (no ${relative(root, python)}), and this is not a VoiceStudio source checkout. ` +
          'Install VoiceStudio from the release installer, or clone the repository and run `bun run setup:api` inside it.',
      };
    }
    return {
      error: `The Python environment in ${root} is missing (no ${relative(root, python)}). ${setup}`,
    };
  }
  // Name the import that failed (#2555): "incomplete" alone cannot tell a
  // setup that never ran from one that finished but cannot load a module.
  let failure = '';
  // A source checkout under a non-ASCII folder gets the same #1783 healing as an
  // installed runtime: each `uv sync` rewrites the editable .pth with that path.
  await asciiSafePthFiles(join(root, '.venv')).catch(() => []);
  if (devProbeStamped(root, python)) {
    return { argv: [python, '-m', ...UVICORN_ARGS, ...portArg], cwd: root };
  }
  if (await runtimeDependenciesReady(root, (detail) => (failure = detail))) {
    writeDevProbeStamp(root, python);
    return { argv: [python, '-m', ...UVICORN_ARGS, ...portArg], cwd: root };
  }
  return {
    error:
      `The Python environment in ${root} is incomplete${failure ? `: ${failure}` : ''}. ${setup} ` +
      'If setup already finished without errors, include this message and the setup output in a bug report.',
  };
}

/** The port of the electron-vite dev renderer URL, if it is a local http URL. */
export function devRendererPort(rendererUrl: string | undefined): string | null {
  if (!rendererUrl) return null;
  try {
    const url = new URL(rendererUrl);
    return url.protocol === 'http:' && url.port ? url.port : null;
  } catch {
    return null;
  }
}

function childEnv(
  port: number,
  _region: RuntimeRegion = 'auto',
  platform = process.platform,
): NodeJS.ProcessEnv {
  const bundled = app.isPackaged && !runtimeSetupSupported();
  const env: NodeJS.ProcessEnv = {
    ...(app.isPackaged && !bundled ? legacyStorageEnv(legacyTauriRoots()) : {}),
    ...process.env,
  };
  const scopedRoot = app.isPackaged ? scopedRuntimeRoot() : null;
  const library = app.isPackaged && !bundled ? storedRuntimeLocation()?.library : undefined;
  if (library && !env.OMNIVOICE_DATA_DIR?.trim()) env.OMNIVOICE_DATA_DIR = library;
  if (scopedRoot) {
    Object.assign(env, scopedStorageEnv(scopedRoot, env));
    for (const dir of [scopedStorage(scopedRoot).temp]) {
      try {
        mkdirSync(dir, { recursive: true });
      } catch {
        /* An unwritable folder surfaces through the setup space/permission checks. */
      }
    }
  }
  // The backend reports the same build commit as the app in bug reports.
  if (!env.OMNIVOICE_BUILD_COMMIT && __BUILD_COMMIT__ !== 'unknown') {
    env.OMNIVOICE_BUILD_COMMIT = __BUILD_COMMIT__;
  }
  delete env.PYTHONHOME;
  delete env.PYTHONPATH;
  env.PYTHONUNBUFFERED = '1';
  env.PYTHONUTF8 = '1';
  // ONNX Runtime reports usage to Microsoft unless told not to before it loads.
  // Setup checks run Python without the backend's own guard (backend/core).
  env.ORT_DISABLE_TELEMETRY = '1';
  if (app.isPackaged && !runtimeSetupSupported()) {
    const selectedData = env.OMNIVOICE_DATA_DIR;
    Object.assign(env, bundledRuntimeEnv(backendRoot(), app.getPath('userData')));
    // Keep an explicit data pointer even when its bookmark is stale/malformed.
    // Access must fail visibly; never redirect existing data to an empty default.
    if (selectedData) env.OMNIVOICE_DATA_DIR = selectedData;
  }
  // Arms backend/core/parent_liveness.py: stdin EOF == "the shell is gone".
  env.OMNIVOICE_DESKTOP_CONTAINED = '1';
  env.OMNIVOICE_PORT = String(port);
  // The dev renderer is served by Vite on a real port; tell the backend so
  // Settings -> Sharing reports it. Packaged builds serve app:// (no port).
  const rendererPort = devRendererPort(env.ELECTRON_RENDERER_URL);
  if (rendererPort && !env.OMNIVOICE_UI_PORT?.trim() && !env.VOICESTUDIO_UI_PORT?.trim())
    env.OMNIVOICE_UI_PORT = rendererPort;
  // #2215: the backend resolves uv as OMNIVOICE_BUNDLED_UV first and
  // `shutil.which("uv")` second. The packaged uv lives in resources/tools,
  // which is on nobody's PATH, and a GUI launch does not inherit the shell's
  // PATH either — so `which` missed a uv the shell had already located, and
  // every one-click sidecar install died at preflight with "uv was not found"
  // while the binary sat inside the app bundle. findUv() knows where to look;
  // hand the answer over instead of keeping it. An explicit override from the
  // environment still wins.
  const uv =
    app.isPackaged && !runtimeSetupSupported()
      ? undefined
      : bundledUvEnv(env.OMNIVOICE_BUNDLED_UV, findUv);
  if (uv) env.OMNIVOICE_BUNDLED_UV = uv;
  else delete env.OMNIVOICE_BUNDLED_UV;
  // #2599: LAN devices load the web UI from this backend. Serve the build
  // shipped inside this app version's resources, never a copy beside the
  // runtime project (absent on updated installs, stale after an update).
  if (app.isPackaged && process.resourcesPath && !env.OMNIVOICE_FRONTEND_DIST?.trim()) {
    env.OMNIVOICE_FRONTEND_DIST = bundledWebUiPath();
  }
  // The managed Python project contains backend/ but no packaged executables.
  if (app.isPackaged && process.resourcesPath) {
    env.OMNIVOICE_ASR_BIN_DIR = join(process.resourcesPath, 'tools', 'asr');
  }
  // #4051: the managed runtime runs a copy of backend/ staged in the runtime
  // folder, which has no bin/, so the GGUF engine's `<root>/bin` lookup found
  // no runtime there. Point it at the one shipped in this version's resources.
  if (app.isPackaged && process.resourcesPath && !env.OMNIVOICE_GGUF_BIN_DIR?.trim()) {
    env.OMNIVOICE_GGUF_BIN_DIR = bundledGgufBinPath();
  }
  // Region defaults must leave HF_ENDPOINT unset so the backend can probe and
  // fail over. Only an explicit user endpoint may disable automatic selection.
  if (platform === 'win32') {
    env.TORCHDYNAMO_DISABLE = '1';
    env.HF_HUB_DISABLE_SYMLINKS = '1';
    env.HF_HUB_DISABLE_SYMLINKS_WARNING = '1';
    // MKL's Fortran runtime aborts the child on console CLOSE/LOGOFF events (#1153).
    env.FOR_DISABLE_CONSOLE_CTRL_HANDLER ??= '1';
    // HF_DEACTIVATE_ASYNC_LOAD (serial weight loading, #3767/#3772/#4024) is
    // defaulted by the backend after it reads the project .env, so a `.env`
    // value of "0" wins. Do not preset it here: Windows env keys are
    // case-insensitive and a preset would also beat the .env.
  }
  return env;
}

/**
 * Capabilities only the managed backend may hold (loopback bridges into main).
 * Kept out of process.env so no other child (agent CLIs, browsers, xdg-open,
 * setup tools) can inherit them.
 */
const backendOnlyEnv: Record<string, string> = {};

export function setBackendOnlyEnv(vars: Record<string, string | undefined>): void {
  for (const [key, value] of Object.entries(vars)) {
    if (value === undefined) delete backendOnlyEnv[key];
    else backendOnlyEnv[key] = value;
  }
}

const endedRunsFile = (): string => join(app.getPath('userData'), 'backend-ended-runs.json');

export function managedBackendSpawnOptions(
  port: number,
  region: RuntimeRegion = 'auto',
  platform = process.platform,
): { env: NodeJS.ProcessEnv; stdio: StdioOptions; drainFd: number | null } {
  const drainFd = platform === 'win32' ? null : 3;
  const env = { ...childEnv(port, region, platform), ...backendOnlyEnv };
  if (drainFd !== null) env.OMNIVOICE_DESKTOP_DRAIN_FD = String(drainFd);
  return {
    env,
    stdio: drainFd === null ? ['pipe', 'pipe', 'pipe'] : ['pipe', 'pipe', 'pipe', 'pipe'],
    drainFd,
  };
}

export type SmartAppControl = 'on' | 'evaluation' | 'off' | 'unknown';

/** Windows keeps Smart App Control in `VerifiedAndReputablePolicyState`: 0 off, 1 on, 2 evaluation. */
export function smartAppControlFromRegistry(output: string): SmartAppControl {
  const match = /VerifiedAndReputablePolicyState\s+REG_DWORD\s+0x([0-9a-f]+)/i.exec(output);
  if (!match) return 'unknown';
  return (
    ({ 0: 'off', 1: 'on', 2: 'evaluation' } as const)[Number.parseInt(match[1], 16) as 0 | 1 | 2] ??
    'unknown'
  );
}

/** The diagnosis runs beside the failure screen, so it must not block the main process. */
async function readSmartAppControlAsync(): Promise<SmartAppControl> {
  const output = await runProbe(
    'reg.exe',
    [
      'query',
      String.raw`HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy`,
      '/v',
      'VerifiedAndReputablePolicyState',
    ],
    { timeoutMs: 3000 },
  );
  return smartAppControlFromRegistry(output);
}

/** Read only after a launch was already refused, so the 3 s cap never delays a healthy start. */
function readSmartAppControl(platform = process.platform): SmartAppControl {
  if (platform !== 'win32') return 'unknown';
  try {
    const result = spawnSync(
      'reg.exe',
      [
        'query',
        String.raw`HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy`,
        '/v',
        'VerifiedAndReputablePolicyState',
      ],
      { encoding: 'utf8', timeout: 3000, windowsHide: true },
    );
    return smartAppControlFromRegistry(result.stdout ?? '');
  } catch {
    return 'unknown';
  }
}

/** A failed spawn names the program, not just the OS error. Windows denies a
 *  blocked executable with a bare `spawn UNKNOWN`; missing runtime-owned programs
 *  point at their install, while custom `OMNIVOICE_BACKEND_CMD` launches point
 *  at their own executable instead (#2440). When Smart App
 *  Control is on, it is named: it has no per-app exceptions, so the usual
 *  antivirus-exclusion advice cannot help (#3224). */
export function spawnFailureMessage(
  command: string,
  error: unknown,
  {
    runtimeOwned = true,
    smartAppControl,
  }: { runtimeOwned?: boolean; smartAppControl?: SmartAppControl } = {},
): string {
  const detail = errorMessage(error);
  const code = (error as NodeJS.ErrnoException | undefined)?.code;
  if (code === 'ETIMEDOUT') {
    // The OS gave up starting the program (on macOS, posix_spawn times out when its
    // security check of the executable stalls); Node throws a bare `spawn ETIMEDOUT` (#4035).
    return `Could not start ${command}: ${detail}. The system did not start it in time, which usually clears after restarting the computer. Restart it, then open VoiceStudio again.`;
  }
  const launchRejected = ['ENOENT', 'UNKNOWN', 'EACCES', 'EPERM'].includes(code ?? '');
  if (!launchRejected) return `Could not start ${command}: ${detail}`;
  if (runtimeOwned && code === 'UNKNOWN') {
    const control = smartAppControl ?? readSmartAppControl();
    if (control === 'on') {
      return `Could not start ${command}: ${detail}. Windows Smart App Control blocked it.`;
    }
  }
  // Refused execution is not evidence of a broken installation. The renderer
  // adds its localized permission/security hint to this diagnostic.
  if (runtimeOwned && code !== 'ENOENT') return `Could not start ${command}: ${detail}`;
  return runtimeOwned
    ? `Could not start ${command}: ${detail}. Install or repair the local runtime, then restart VoiceStudio.`
    : `Could not start ${command}: ${detail}. Check that the program exists and can be launched, then try again.`;
}

/** Waits before each retry of a launch the OS timed out (#4035). */
export const SPAWN_RETRY_DELAYS_MS = [2_000, 5_000];

/** A launch that failed before the backend ran. Any raw spawn error is named
 *  by its program too, not only refusals the runtime probes catch: a bare
 *  `spawn UNKNOWN` tells the user nothing (#4596). */
export function runtimeFailureMessage(error: unknown): string {
  if (error instanceof RuntimeLaunchRefusedError)
    return spawnFailureMessage(error.program, error.cause);
  const spawnError = error as NodeJS.ErrnoException | undefined;
  if (
    typeof spawnError?.syscall === 'string' &&
    spawnError.syscall.startsWith('spawn') &&
    typeof spawnError.path === 'string' &&
    spawnError.path
  )
    return spawnFailureMessage(spawnError.path, error);
  return errorMessage(error);
}

/** A backend that Windows stopped from loading one of its files names who did
 *  it, in words the renderer's hints recognise: Smart App Control (no per-app
 *  exceptions), an antivirus, or another application-control policy (#3209). */
export function loadBlockMessage(
  why: string,
  lastOutput: string,
  block: WindowsLoadBlock,
  smartAppControl: SmartAppControl = block === 'application_control'
    ? readSmartAppControl()
    : 'unknown',
): string {
  const who =
    block === 'antivirus'
      ? 'Your antivirus blocked it.'
      : block === 'application_control' && smartAppControl === 'on'
        ? 'Windows Smart App Control blocked it.'
        : 'A Windows application control policy blocked it.';
  return (
    `Backend exited (${why}): Windows refused to load one of the engine's files. ${who}` +
    (lastOutput ? ` Last output: ${lastOutput}` : '')
  );
}

/** What one managed launch used: its own data dir decides where its log is. */
export interface BackendLaunchLog {
  env: NodeJS.ProcessEnv;
  /** The child's working directory: a relative data dir is relative to it. */
  cwd: string;
  startedAt: number;
}

const EXIT_TAIL_LINES = 20;
const EXIT_TAIL_LINE_CHARS = 300;
const EXIT_TAIL_CHARS = 3000;

/**
 * The backend's last stderr lines for an unexpected-exit message (#3887): a
 * silent exit left only one line to go on. The ring was scrubbed when each
 * line arrived; the tail is bounded by line count, line width and total size
 * so the report stays small. Empty when there is nothing to add.
 */
export function stderrTail(ring: readonly string[]): string {
  const lines = ring
    .slice(-EXIT_TAIL_LINES)
    .map((line) => line.trimEnd().slice(0, EXIT_TAIL_LINE_CHARS))
    .filter(Boolean);
  if (lines.length < 2) return '';
  const body = lines.join('\n');
  return `\nLast stderr:\n${body.length > EXIT_TAIL_CHARS ? body.slice(-EXIT_TAIL_CHARS) : body}`;
}

/** The quoted log evidence, scrubbed and bounded. */
export interface BackendLogTail {
  path: string;
  tail: string[];
  stale: boolean;
}

/**
 * The backend's own log file, resolved the way backend/core/config.py's
 * `get_app_data_dir` does, from the env the child was spawned with (packaged
 * and scoped installs set `OMNIVOICE_DATA_DIR` only there): an explicit
 * `OMNIVOICE_DATA_DIR` wins, then the platform default
 * (`~/Library/Application Support/OmniVoice` on macOS, `%APPDATA%/OmniVoice`
 * on Windows, `~/.omnivoice` on Linux). A relative directory is relative to
 * the child's cwd, as the backend sees it. The backend writes this log
 * independently of the output the shell captured, so it is the evidence that
 * survives a silent readiness timeout.
 */
function backendLogPath(launch: Pick<BackendLaunchLog, 'env' | 'cwd'>): string {
  return join(backendDataDir(launch), 'omnivoice.log');
}

/** The backend's DATA_DIR for one launch (backend/core/config.py `get_app_data_dir`). */
export function backendDataDir(
  launch: Pick<BackendLaunchLog, 'env' | 'cwd'>,
  platform = process.platform,
): string {
  const { env } = launch;
  const custom = env.OMNIVOICE_DATA_DIR?.trim();
  const dataDir = custom
    ? custom
    : platform === 'darwin'
      ? join(homedir(), 'Library', 'Application Support', 'OmniVoice')
      : platform === 'win32'
        ? join(env.APPDATA ?? '', 'OmniVoice')
        : join(homedir(), '.omnivoice');
  return resolve(launch.cwd || '.', dataDir);
}

/** Prove absence of root-changing keys without interpreting dotenv values.
 * Python dotenv never interpolates key names. Scan the entire bounded UTF-8
 * source, including comments/quoted text, so unsupported syntax stays unknown
 * when it mentions either key (or platform selectors for a default root);
 * unrelated settings cannot redirect this root.
 */
const DEFAULT_DATA_SELECTOR_KEY =
  /(?:^|[\r\n])[^\S\r\n]*(?:export[^\S\r\n]+)?(?:'(?:HOME|APPDATA|USERPROFILE|HOMEDRIVE|HOMEPATH)'|(?:HOME|APPDATA|USERPROFILE|HOMEDRIVE|HOMEPATH))[^\S\r\n]*(?:=|[\r\n#]|$)/i;
async function startupEnvPreservesDataRoot(
  path: string,
  derivesDefault: boolean,
): Promise<boolean> {
  const limit = 64 * 1024;
  let file: Awaited<ReturnType<typeof open>> | undefined;
  try {
    file = await open(
      path,
      constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0),
    );
    const info = await file.stat();
    const entry = await lstat(path);
    if (
      !info.isFile() ||
      !entry.isFile() ||
      info.dev !== entry.dev ||
      info.ino !== entry.ino ||
      info.size > limit
    )
      return false;
    const buffer = Buffer.alloc(limit + 1);
    let size = 0;
    while (size < buffer.length) {
      const { bytesRead } = await file.read(buffer, size, buffer.length - size, size);
      if (!bytesRead) break;
      size += bytesRead;
    }
    if (size > limit) return false;
    const text = new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, size));
    return (
      !text.includes('\0') &&
      !/OMNIVOICE_(?:DATA_DIR|ENV_FILE)/i.test(text) &&
      (!derivesDefault || !DEFAULT_DATA_SELECTOR_KEY.test(text))
    );
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
      try {
        await lstat(path);
      } catch (missing) {
        return (missing as NodeJS.ErrnoException).code === 'ENOENT';
      }
    }
    return false;
  } finally {
    await file?.close();
  }
}

/** Python loads saved settings after dotenv, overriding launcher data defaults. */
async function launchDataRootEstablished(launch: BackendLaunchLog): Promise<string | undefined> {
  // Windows environment names are case-insensitive, so Python honours
  // `omnivoice_env_file` or `appdata` where the exact-case lookups below would
  // miss them and prove the wrong root. Leave the identity unknown instead.
  if (
    process.platform === 'win32' &&
    Object.keys(launch.env).some(
      (key) =>
        /^(?:OMNIVOICE_DATA_DIR|OMNIVOICE_ENV_FILE|USERPROFILE|HOMEDRIVE|HOMEPATH|APPDATA)$/i.test(
          key,
        ) && key !== key.toUpperCase(),
    )
  )
    return;
  const raw = launch.env.OMNIVOICE_DATA_DIR;
  // Python uses this string verbatim; backendDataDir's log-only trim must not
  // manufacture authority for a different directory.
  if (raw && raw !== raw.trim()) return;
  const home =
    process.platform === 'win32'
      ? launch.env.USERPROFILE ||
        (launch.env.HOMEDRIVE && launch.env.HOMEPATH
          ? launch.env.HOMEDRIVE + launch.env.HOMEPATH
          : undefined)
      : launch.env.HOME;
  // A missing launch home may be filled by project dotenv before Python picks
  // its default saved-env path; the parent's home is not authority for it.
  if (!launch.env.OMNIVOICE_ENV_FILE && !home) return;
  const derivesDefault = !raw;
  const selector = process.platform === 'win32' ? launch.env.APPDATA : home;
  // config.py's platform defaults use only these exact child values. Neither
  // Node's parent home nor a relative/missing selector proves Python's root.
  if (derivesDefault && (!selector || selector !== selector.trim() || !isAbsolute(selector)))
    return;
  const dataDirectory =
    raw ||
    (process.platform === 'darwin'
      ? join(selector!, 'Library', 'Application Support', 'OmniVoice')
      : process.platform === 'win32'
        ? join(selector!, 'OmniVoice')
        : join(selector!, '.omnivoice'));
  const savedEnv = launch.env.OMNIVOICE_ENV_FILE || join(home!, '.config', 'omnivoice', 'env');
  const paths = new Set([resolve(launch.cwd, savedEnv), join(launch.cwd, 'backend', '.env')]);
  let directory = resolve(launch.cwd);
  // find_dotenv walks from backend/main.py to the filesystem root. A present
  // file can redirect the saved-env location; never expose its values.
  for (let depth = 0; depth < 64; depth++) {
    paths.add(join(directory, '.env'));
    const parent = dirname(directory);
    if (parent === directory) break;
    if (depth === 63) return;
    directory = parent;
  }
  for (const path of paths) if (!(await startupEnvPreservesDataRoot(path, derivesDefault))) return;
  return resolve(launch.cwd, dataDirectory);
}

/** Enough for LOG_TAIL_LINES lines without reading a whole rotated log. */
const LOG_TAIL_BYTES = 64 * 1024;
/** Coarse filesystem clocks (FAT: 2 s) must not make this launch's log look old. */
const LOG_MTIME_SLACK_MS = 2_000;
/** A stalled network or mounted data dir must not hold up the failure report. */
export const LOG_READ_TIMEOUT_MS = 3_000;

async function readLogTail(path: string, startedAt: number): Promise<BackendLogTail> {
  const scrubbed = scrubText(path);
  let handle: Awaited<ReturnType<typeof open>> | undefined;
  try {
    handle = await open(path, 'r');
    const info = await handle.stat();
    if (info.mtimeMs + LOG_MTIME_SLACK_MS < startedAt) {
      return { path: scrubbed, tail: [], stale: true };
    }
    const length = Math.min(info.size, LOG_TAIL_BYTES);
    const buffer = Buffer.alloc(length);
    const { bytesRead } = await handle.read(buffer, 0, length, info.size - length);
    const lines = buffer.subarray(0, bytesRead).toString('utf8').split(/\r?\n/);
    // A read that starts mid-file starts mid-line.
    if (info.size > length) lines.shift();
    const tail = lines
      .map((line) => scrubText(cleanProcessLine(line)))
      .filter((line) => line.length > 0)
      .slice(-LOG_TAIL_LINES);
    return { path: scrubbed, tail, stale: false };
  } finally {
    // Also after a timeout gave up on this read: the handle never leaks.
    await handle?.close().catch(() => undefined);
  }
}

/**
 * The tail of the backend's own log, for quoting in a silent startup timeout.
 *
 * Best-effort and exception-free: a missing log, a directory in its place, a
 * permission error or a read that takes longer than `timeoutMs` all return an
 * empty tail (and the same path), so failure reporting can never be broken or
 * held up by trying to read it. The log is appended across launches, so one
 * not written since this launch started is reported as stale rather than
 * quoted. Only the end of the file is read, asynchronously. Lines are
 * scrubbed like captured process output and bounded by the same tail limit as
 * the status view; the returned path is scrubbed too, so a home directory
 * never leaks.
 */
export async function readBackendLogTail(
  launch: BackendLaunchLog,
  {
    timeoutMs = LOG_READ_TIMEOUT_MS,
    read = readLogTail,
  }: {
    timeoutMs?: number;
    read?: (path: string, startedAt: number) => Promise<BackendLogTail>;
  } = {},
): Promise<BackendLogTail> {
  const path = backendLogPath(launch);
  const unreadable: BackendLogTail = { path: scrubText(path), tail: [], stale: false };
  let timer: NodeJS.Timeout | undefined;
  const timedOut = new Promise<BackendLogTail>((done) => {
    timer = setTimeout(() => done(unreadable), timeoutMs);
  });
  try {
    return await Promise.race([read(path, launch.startedAt).catch(() => unreadable), timedOut]);
  } finally {
    clearTimeout(timer);
  }
}

/** The startup-budget failure says what the launch actually did, so a report
 *  shows where startup stalled instead of asking for the log (#2445): the
 *  backend's last line, the tail of the backend's own log for a managed
 *  process that never printed, or "nothing spawned" for an attach-only wait
 *  that owns no process. */
/** The shortest end of an overlong log line a timeout message still quotes. */
const MIN_QUOTED_LINE_CHARS = 160;

export function startupTimeoutMessage(
  port: number,
  budgetMs: number,
  {
    owned,
    lastOutput,
    logPath,
    logTail,
    logStale,
  }: {
    owned: boolean;
    lastOutput?: string;
    logPath?: string;
    logTail?: readonly string[];
    logStale?: boolean;
  },
): string {
  const base =
    `Backend did not answer on port ${port} within ${Math.round(budgetMs / 1000)} s ` +
    '(OMNIVOICE_STARTUP_BUDGET_S).';
  if (!owned) return `${base} Nothing was spawned for this attempt.`;
  const advice = STARTUP_TIMEOUT_ADVICE;
  if (lastOutput) return `${base} Last output: ${lastOutput} ${advice}`;
  if (logPath !== undefined) {
    // A bug report keeps the first MAX_MSG_CHARS characters of this message:
    // drop the oldest quoted lines so the newest ones and the advice survive.
    const lines = [...(logTail ?? [])];
    const compose = () => `${base} ${backendLogEvidence(logPath, lines, logStale)}\n${advice}`;
    let message = compose();
    while (message.length > MAX_MSG_CHARS && lines.length > 1) {
      lines.shift();
      message = compose();
    }
    if (message.length > MAX_MSG_CHARS && lines.length === 1) {
      // One line longer than the room left: keep its end, where the error is,
      // rather than dropping the only evidence. Even a path that leaves no
      // room keeps a short end: the report cuts the message, not the advice
      // shown on screen. Whole characters only, so no emoji is split.
      const room = Math.max(
        MIN_QUOTED_LINE_CHARS,
        MAX_MSG_CHARS - (message.length - lines[0].length) - 1,
      );
      const chars = Array.from(lines[0]);
      let kept = '';
      for (let i = chars.length - 1; i >= 0 && kept.length + chars[i].length <= room; i--) {
        kept = chars[i] + kept;
      }
      lines[0] = `…${kept}`;
      message = compose();
    }
    return message;
  }
  return `${base} It printed no output. ${advice}`;
}

function delay(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

async function settledWithin(work: Promise<void>, timeoutMs: number): Promise<boolean> {
  let timer: NodeJS.Timeout | undefined;
  const timedOut = new Promise<boolean>((resolve) => {
    timer = setTimeout(() => resolve(false), timeoutMs);
  });
  try {
    return await Promise.race([work.then(() => true), timedOut]);
  } finally {
    clearTimeout(timer);
  }
}

export class BackendSupervisor extends EventEmitter<{
  status: [BackendStatus];
}> {
  private readonly crashes = new CrashJournal(
    join(app.getPath('userData'), 'backend-crashes.json'),
    __APP_VERSION__,
  );
  private readonly remotePath = join(app.getPath('userData'), 'remote-backend.json');
  private readonly configuredPort = resolvePort();
  private localPort = this.configuredPort;
  get port(): number {
    return this.localPort;
  }
  private remoteUrl = loadRemoteBackend(this.remotePath);
  private remoteSession: RemoteSession | null = null;
  private testedRemote: { url: string; session: RemoteSession | null } | null = null;

  private stage: BackendStage = 'idle';
  private failure: InstallFailure | undefined;
  private failureDiagnosis = 0;
  private setupSmartAppControl: SmartAppControl | undefined;
  private managed = false;
  private message: string | undefined;
  private exitCode: number | null | undefined;
  private exitSignal: string | null | undefined;
  private startedAt = Date.now();
  /** The ownership generation that last reached `ready`. */
  private readyGeneration = -1;
  private readonly autoRestarts = new AutoRestartBudget();
  /** When the pending automatic restart of a crashed engine runs (epoch ms). */
  private autoRestartAt: number | undefined;
  private child: ChildProcess | null = null;
  /** The last spawned backend's pid: Windows names a crash's faulting module by it. */
  private childPid: number | undefined;
  private backendRun: BackendRun | null = null;
  private readonly log: string[] = [];
  /** Only the spawned process's own output, for quoting back in failure messages. */
  private readonly childLog: string[] = [];
  /**
   * The spawned process's stderr only.
   *
   * The backend's verdict about a failed start is printed there, while the
   * access log uvicorn writes to stdout can be the last line of a failed
   * launch — every /health poll during startup prints one. Quoting "the last
   * line" therefore reported `503 Service Unavailable` to a user whose real
   * problem was a native extension that would not load (#3058).
   */
  private readonly childErrorLog: string[] = [];
  private setupFailedDownloadSource: { host: string } | null = null;
  /** When the spawned process last printed a line (0 = nothing yet this launch). */
  private lastChildOutputAt = 0;
  /** When the running readiness wait's budget started; a launch retry moves it. */
  private readinessClockAt = 0;
  /** The current managed launch's env and spawn time, for its own log. */
  private launchLog: BackendLaunchLog | null = null;
  /** Bumped on every start/shutdown so stale poll loops and exit handlers no-op. */
  private generation = 0;
  private dataIdentity: string | undefined;
  private dataIdentityChild: ChildProcess | null = null;
  private identityChecked = false;
  private identityProof: {
    generation: number;
    launch: BackendLaunchLog;
    settled: boolean;
    frozen: boolean;
    value?: string;
  } | null = null;
  /** A generation owns at most one health loop, even if readiness is observed twice. */
  private supervisingGeneration: number | null = null;
  /**
   * How the latest probe failed. Only `refused` — no listener, or another
   * service on the port — is evidence the backend is gone. A `timeout` means
   * the kernel accepted the connection while the event loop was blocked (a
   * long job can hold it for hours), and `rejected` means it answered unhealthy.
   */
  private lastProbeOutcome: 'ok' | 'timeout' | 'refused' | 'rejected' = 'ok';
  private shuttingDown = false;
  private diagnosis: BackendStatus['diagnosis'];
  private setupIssue: BackendStatus['setupIssue'];
  private setupRequiredGib: number | undefined;
  private setupHardware: SetupHardware | undefined;
  private setupHardwareProbed = false;
  /** Bumped when the torch choice changes, so an in-flight probe cannot write a stale build. */
  private setupHardwareGeneration = 0;
  /** Free GiB on the drive that will hold the runtime; probed once per location during setup. */
  private runtimeFreeGib: number | undefined;
  private freeProbeRoot: string | undefined;
  private runtimeInterrupted = false;
  private repairAttempted = false;
  private runtimeRepairFailed = false;
  /** The user cancelled this launch's setup: start() must not restart it or call it failed. */
  private setupCancelled = false;
  /** Why the existing runtime was unusable; kept in the log tail across the repair it starts. */
  private unusableRuntimeNote: { project: string; text: string } | undefined;
  private setupPhase: BackendStatus['setupPhase'] = 'checking';
  private readonly setupProgress = new SetupProgressTracker();
  private readonly setupLog = new SetupLog(join(app.getPath('userData'), 'setup.log'));
  private setupCheck: Promise<SetupConnectionCheck> | null = null;
  private installation: AbortController | null = null;
  private installationSettled: Promise<void> = Promise.resolve();
  private installStopTimeoutMs = 30_000;
  private cleaningRuntime = false;
  private runtimeProject: string | null = null;
  private runtimeRegion: RuntimeRegion = loadRuntimeRegion();

  get baseUrl(): string {
    return this.remoteUrl || `http://127.0.0.1:${this.port}`;
  }

  get connection(): BackendConnection {
    return {
      remote: Boolean(this.remoteUrl),
      url: this.baseUrl,
      authenticated: Boolean(this.activeSession()),
    };
  }

  async getSetupDiagnostics(): Promise<string> {
    return scrubSetupText(
      [
        `VoiceStudio ${__APP_VERSION__} (build ${__BUILD_COMMIT__}) setup diagnostics`,
        `Exported: ${new Date().toISOString()}`,
        `OS: ${process.platform} ${release()} (${process.arch})`,
        `Stage: ${this.stage}; phase: ${this.setupPhase}; region: ${this.runtimeRegion}`,
        `Free space (GiB, last checked): ${this.runtimeFreeGib ?? 'unknown'}`,
        `Progress: ${JSON.stringify(this.setupProgress.snapshot())}`,
        this.message ?? '',
        ...(this.failure ? [`Failure: ${JSON.stringify(this.failure)}`] : []),
        '',
        await this.setupLog.read(),
      ].join('\n'),
    );
  }

  /** No URL argument: the sample is chosen from this app's pinned package artifacts. */
  checkSetupConnection(): Promise<SetupConnectionCheck> {
    if (this.setupCheck) return this.setupCheck;
    this.setupCheck = (async (): Promise<SetupConnectionCheck> => {
      if (!['installing', 'setup_required'].includes(this.stage) || this.remoteUrl)
        return { status: 'unavailable', checkedAt: Date.now() };
      // Compile the approved artifact catalog into the app; mutable local files
      // must not supply destinations or data for this diagnostic request.
      // Dynamic import keeps the ~1.7 MB lockfile out of the main startup bundle.
      const { default: setupLock } = await import('../../../uv.lock?raw');
      const url = setupProbeUrl(setupLock, this.setupProgress.snapshot(), {
        platform: process.platform,
        arch: process.arch,
        pythonMinor: Number(/3\.(\d+)/.exec(managedPythonRequest())?.[1] ?? 11),
        torchVariant: resolveTorchVariant().variant,
      });
      if (!url) return { status: 'unavailable', checkedAt: Date.now() };
      await refreshSystemProxy();
      const result = await checkSetupConnection(url, downloadProxyEnv());
      this.setupLog.append(`Connection check: ${JSON.stringify(result)}`);
      return result;
    })()
      .catch((error): SetupConnectionCheck => {
        const result: SetupConnectionCheck = {
          status: 'failed',
          error: scrubSetupText(String(error)),
          checkedAt: Date.now(),
        };
        this.setupLog.append(`Connection check: ${JSON.stringify(result)}`);
        return result;
      })
      .finally(() => {
        this.setupCheck = null;
      });
    return this.setupCheck;
  }

  /** Machine and runtime facts for bug reports; works while the backend is down. */
  async hostSnapshot(): Promise<HostSnapshot> {
    // Same location resolveSpawnPlan() launches from.
    const bundled = app.isPackaged && !runtimeSetupSupported();
    const project = bundled
      ? backendRoot()
      : app.isPackaged
        ? (this.runtimeProject ?? join(storedRuntimeRoot() ?? defaultRuntimeRoot(), 'project'))
        : backendRoot();
    let python: string | null = null;
    try {
      python = bundled ? bundledPython(project) : runtimePython(project);
    } catch {
      // Intel store packages have no local interpreter. A missing/corrupt
      // runtime on any host must not prevent collecting the remaining facts.
    }
    return collectHostSnapshot({
      runtimeProject: project,
      runtimePython: python,
      uv: bundled ? async () => null : findUvAsync,
      gpu: async () => {
        const info = (await app.getGPUInfo('basic')) as {
          gpuDevice?: {
            vendorId?: number;
            deviceId?: number;
            active?: boolean;
            driverVersion?: string;
          }[];
        };
        const devices = info.gpuDevice ?? [];
        const active = devices.find((device) => device.active) ?? devices[0];
        return active
          ? `vendor 0x${(active.vendorId ?? 0).toString(16)} device 0x${(active.deviceId ?? 0).toString(16)}${active.driverVersion ? ` driver ${active.driverVersion}` : ''}`
          : null;
      },
    });
  }

  requestHeaders(): Record<string, string> {
    const session = this.activeSession();
    // Both proxies discard the renderer's Origin. Assert our own identity so
    // backend transport gates can recognize the desktop. Chromium forbids
    // overriding Origin itself in net.fetch.
    return {
      'X-VoiceStudio-Desktop-Origin': APP_ORIGIN,
      ...(session ? { Authorization: `Bearer ${session.token}` } : {}),
    };
  }

  private activeSession(): RemoteSession | null {
    if (this.remoteSession && this.remoteSession.expiresAt > Date.now() / 1000) {
      return this.remoteSession;
    }
    this.remoteSession = null;
    return null;
  }

  get status(): BackendStatus {
    const status: BackendStatus = {
      stage: this.stage,
      baseUrl: this.baseUrl,
      port: this.port,
      managed: this.managed,
      remote: Boolean(this.remoteUrl),
      elapsedMs: Date.now() - this.startedAt,
      logTail: this.log.slice(-LOG_TAIL_LINES),
      lastCrash: this.crashes.latest(),
      ...(this.managed &&
      this.child &&
      this.child === this.dataIdentityChild &&
      !this.remoteUrl &&
      this.dataIdentity
        ? { dataIdentity: this.dataIdentity }
        : {}),
      ...(app.isPackaged
        ? {
            runtimePath: dirname(this.runtimeProject ?? join(defaultRuntimeRoot(), 'project')),
            runtimeCustom: !samePath(
              dirname(this.runtimeProject ?? join(defaultRuntimeRoot(), 'project')),
              defaultRuntimeRoot(),
            ),
            runtimeRegion: this.runtimeRegion,
            ...this.runtimeStorage(),
          }
        : {}),
    };
    if (this.stage === 'setup_required' && this.setupIssue) status.setupIssue = this.setupIssue;
    if (this.stage === 'setup_required' && app.isPackaged)
      status.setupRequiredGib = this.setupRequiredGib ?? runtimeRequiredGib();
    if (this.stage === 'setup_required' && app.isPackaged && this.runtimeFreeGib !== undefined)
      status.runtimeFreeGib = this.runtimeFreeGib;
    if (this.stage === 'setup_required' && app.isPackaged) {
      if (!this.setupHardwareProbed) {
        this.setupHardwareProbed = true;
        const generation = this.setupHardwareGeneration;
        void detectSetupHardware().then((found) => {
          if (generation !== this.setupHardwareGeneration) return;
          this.setupHardware = found;
          // The setup screen may be idle with no other status change coming;
          // publish once so the hardware line appears as soon as it is known.
          if (found && this.stage === 'setup_required') this.emitStatus();
        });
      }
      if (this.setupHardware && !this.setupIssue) status.setupHardware = this.setupHardware;
    }
    if (this.stage === 'setup_required' && this.runtimeInterrupted)
      status.runtimeInterrupted = true;
    if (this.stage === 'setup_required' && this.runtimeRepairFailed)
      status.runtimeRepairFailed = true;
    if (this.stage === 'installing') {
      status.setupPhase = this.setupPhase;
      status.setupProgress = this.setupProgress.snapshot();
    }
    if (this.message !== undefined) status.message = this.message;
    if (this.failure) status.failure = this.failure;
    if (this.stage === 'setup_required' && this.setupSmartAppControl) {
      if (['on', 'evaluation'].includes(this.setupSmartAppControl))
        status.smartAppControlWarning = true;
    }
    if (this.cpuSetupAvailable()) status.cpuSetupAvailable = true;
    if (this.detectedBuildAvailable()) status.detectedBuildAvailable = true;
    if (this.cpuRestartAvailable()) status.cpuRestartAvailable = true;
    if (this.stage === 'crashed' && this.autoRestartAt !== undefined)
      status.autoRestartAt = this.autoRestartAt;
    if (/^(1|true|yes|on)$/i.test((process.env.OMNIVOICE_ANALYTICS_DISABLED ?? '').trim()))
      status.analyticsDisabled = true;
    if (this.diagnosis) status.diagnosis = this.diagnosis;
    if (this.exitCode !== undefined) status.exitCode = this.exitCode;
    if (this.exitSignal !== undefined) status.exitSignal = this.exitSignal;
    return status;
  }

  subscribe(listener: StatusListener): () => void {
    this.on('status', listener);
    return () => {
      this.off('status', listener);
    };
  }

  acknowledgeLastCrash(): NativeCrashRecord | undefined {
    const crash = this.crashes.acknowledgeLatest();
    this.emitStatus();
    return crash;
  }

  /** Attach to a backend already answering on the port, else spawn one. */
  async start(): Promise<void> {
    // Read the GPU once, off the main thread, before any torch-variant resolution.
    // A shutdown (or another start) during the probe must not be undone below.
    const requested = this.generation;
    await primeTorchVariantProbe();
    if (this.generation !== requested) return;
    const gen = ++this.generation;
    this.dataIdentity = undefined;
    this.dataIdentityChild = null;
    this.identityChecked = false;
    this.identityProof = null;
    this.shuttingDown = false;
    this.startedAt = Date.now();
    this.exitCode = undefined;
    this.exitSignal = undefined;
    // Every launch begins with an empty child-output ring. A restart must not
    // quote the backend it just killed, and a completed runtime install must
    // not quote the installer — setupRuntime's uv children share this ring.
    this.childLog.length = 0;
    this.childErrorLog.length = 0;
    this.setupFailedDownloadSource = null;
    this.lastChildOutputAt = 0;
    this.setStage('attaching', { managed: false, message: undefined });
    try {
      if (await this.probe()) {
        if (gen !== this.generation) return;
        this.runtimeInterrupted = false;
        await this.markReady(gen, {}, true);
        return;
      }
      if (gen !== this.generation) return;

      if (this.remoteUrl) {
        this.setStage('failed', {
          managed: false,
          message: `Could not reach the configured remote backend at ${this.remoteUrl}.`,
        });
        // Nothing else probes a `failed` remote. Without this, a Retry made
        // while the server is down leaves the status failed forever, even after
        // the server comes back.
        void this.recoverWhenRemoteReturns(gen);
        return;
      }

      if (process.env.VOICESTUDIO_SKIP_BACKEND === '1') {
        this.setStage('attaching', {
          message: `VOICESTUDIO_SKIP_BACKEND=1 — waiting for an external backend on port ${this.port}`,
        });
        void this.waitUntilReady(gen, Number.POSITIVE_INFINITY);
        return;
      }

      // A terminal or another shell can own a backend whose early-bind
      // health endpoint is still starting. Wait for that owner instead of
      // staging its sources or launching a competing process.
      if (await this.probe(this.baseUrl, true)) {
        if (gen !== this.generation) return;
        void this.waitUntilReady(gen, startupBudgetMs());
        return;
      }

      // A previous fallback is only useful while its backend still answers.
      // Once it is gone, retry the configured endpoint before spawning anew.
      if (this.localPort !== this.configuredPort) {
        this.localPort = this.configuredPort;
        const attached = await this.probe();
        if (gen !== this.generation) return;
        if (attached) {
          this.runtimeInterrupted = false;
          await this.markReady(gen, {}, true);
          return;
        }
      }

      if (
        needsManagedRuntime(
          app.isPackaged,
          runtimeSetupSupported(),
          selectedPythonPath(),
          Boolean(parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD)),
        )
      ) {
        const { project, ready, reason } = await this.resolveRuntimeProject();
        if (!ready) {
          if (gen === this.generation) {
            // Every read first: a restart() or shutdown() during these awaits
            // owns the state, so this older start must not write any of it.
            const previouslyInstalled = await runtimeWasInstalled(project);
            const rocmNotYetInstalled =
              windowsRocmRequested() && !(await windowsRocmInstalled(project));
            const interrupted = await runtimeInstallInterrupted(project);
            if (gen !== this.generation) return;
            const action = decideMissingRuntime({
              packaged: true,
              previouslyInstalled,
              repairAttempted: this.repairAttempted,
              unsupported: isUnsupportedPlatform(),
              rocmNotYetInstalled,
              cancelled: this.setupCancelled,
              interrupted,
            });
            // Name what is wrong with an existing runtime before acting on it,
            // so a rebuild that does not help still says why (BROKEN_VENV).
            this.unusableRuntimeNote =
              previouslyInstalled && reason
                ? {
                    project,
                    text: scrubText(
                      `The Python environment in ${project} is not usable: ${reason}.`,
                    ),
                  }
                : undefined;
            if (this.unusableRuntimeNote) {
              this.pushLog('out', this.unusableRuntimeNote.text);
              // pushLog records the setup log only while installing; this runs before.
              this.setupLog.append(this.unusableRuntimeNote.text);
            }
            this.runtimeRepairFailed = action === 'repair_failed';
            this.runtimeInterrupted = interrupted;
            // Intel Macs can never resolve the runtime (#889), and the Intel
            // build under Rosetta resolves the same wheels (#2598): say so
            // now, before the setup screen offers an install that must fail.
            this.setupIssue = platformSetupIssue();
            this.setStage(
              'setup_required',
              action === 'repair_failed'
                ? {
                    message:
                      'The Python environment is incomplete and automatic repair did not finish. ' +
                      `See the engine log in ${app.getPath('logs')}.`,
                  }
                : undefined,
            );
            if (action === 'repair') {
              // Same flow as the setup wizard, one attempt per launch (no loop).
              this.repairAttempted = true;
              this.pushLog('out', `Repairing the Python environment in ${project}.`);
              void this.setupRuntime();
            }
          }
          return;
        }
        this.runtimeInterrupted = false;
        this.unusableRuntimeNote = undefined;
        await stageRuntimeSources(backendRoot(), project);
        if (gen !== this.generation) return;
      }
      // Explicit ports/custom commands are contracts with external callers. Only
      // the default managed launch may move away from an OS-reserved port.
      if (
        !process.env.OMNIVOICE_PORT?.trim() &&
        !parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD)
      ) {
        let identifiedBackend = false;
        const port = await availableBackendPort(this.port, async (candidate) => {
          identifiedBackend = await this.probe(`http://127.0.0.1:${candidate}`, true);
          return identifiedBackend;
        });
        if (gen !== this.generation) return;
        this.localPort = port;
        if (port !== this.configuredPort) {
          const attached = await this.probe();
          if (gen !== this.generation) return;
          if (attached) {
            await this.markReady(gen, {}, true);
            return;
          }
          if (identifiedBackend) {
            // Another instance owns this listener but is still loading. Never
            // spawn over it; attachment has the same bounded startup budget.
            void this.waitUntilReady(gen, startupBudgetMs());
            return;
          }
        }
      }
      const plan = await resolveSpawnPlan(this.port, this.runtimeProject ?? undefined);
      if (gen !== this.generation) return;
      if ('error' in plan) {
        if (plan.setupIssue) {
          // Same screen an installed app shows on this host: remote-backend
          // guidance instead of a Retry that can never succeed.
          this.setupIssue = plan.setupIssue;
          this.pushLog('err', plan.error);
          this.setStage('setup_required', { message: undefined });
          return;
        }
        this.setStage('failed', { message: plan.error });
        return;
      }
      const modelProxy = await modelDownloadProxy();
      if (gen !== this.generation) return;
      setBackendOnlyEnv({ OMNIVOICE_SYSTEM_PROXY: modelProxy });
      this.spawnChild(plan, gen);
      if (gen !== this.generation || this.stage !== 'starting') return;
      void this.waitUntilReady(gen, startupBudgetMs());
    } catch (error) {
      if (gen !== this.generation) return;
      const message = runtimeFailureMessage(error);
      this.pushLog('err', message);
      this.setStage('failed', {
        ...(error instanceof RuntimeLaunchRefusedError ? { managed: true } : {}),
        message,
      });
    }
  }

  /** Explicit first-run action. Installation never happens in start()/restart(). */
  async setupRuntime(): Promise<void> {
    if (
      !runtimeSetupSupported() ||
      !app.isPackaged ||
      this.installation ||
      this.cleaningRuntime ||
      this.stage !== 'setup_required' ||
      isUnsupportedPlatform()
    )
      return;
    let project =
      this.runtimeProject ?? join(storedRuntimeRoot() ?? defaultRuntimeRoot(), 'project');
    this.runtimeProject = project;
    this.setupCancelled = false;
    const controller = new AbortController();
    this.installation = controller;
    let settled = () => {};
    this.installationSettled = new Promise<void>((resolve) => {
      settled = resolve;
    });
    const gen = ++this.generation;
    this.startedAt = Date.now();
    this.log.length = 0;
    // The reason this repair runs stays readable on the setup screen.
    // Only for the project it describes: a moved runtime location starts clean.
    if (this.unusableRuntimeNote && samePath(this.unusableRuntimeNote.project, project))
      this.log.push(this.unusableRuntimeNote.text);
    else this.unusableRuntimeNote = undefined;
    this.childLog.length = 0;
    this.childErrorLog.length = 0;
    this.setupIssue = undefined;
    this.setupRequiredGib = undefined;
    this.runtimeRepairFailed = false;
    this.runtimeInterrupted = false;
    this.setupPhase = 'checking';
    this.setupProgress.reset();
    this.setupFailedDownloadSource = null;
    this.setupLog.append(
      `Setup attempt: VoiceStudio ${__APP_VERSION__}; ${process.platform}/${process.arch}; region: ${this.runtimeRegion}`,
    );
    this.setStage('installing', { message: undefined });
    const stopWatching = this.watchSetupDownloads(gen, controller.signal);
    try {
      const reusable = await runtimeProjectReady(backendRoot(), project);
      if (gen !== this.generation || controller.signal.aborted) return;
      if (reusable) {
        await this.start();
        return;
      }
      let runtimeRoot = dirname(project);
      const configured = storedRuntimeLocation();
      if (
        configured &&
        !configured.owned &&
        // A folder picked on the setup screen is the user's decision, often because
        // the system drive is full: setup installs there, and the record of what it
        // already held keeps those files out of cleanup. Older records have no such list.
        !configured.existing &&
        samePath(configured.root, runtimeRoot) &&
        !samePath(runtimeRoot, defaultRuntimeRoot()) &&
        holdsUnownedFiles(runtimeRoot)
      ) {
        // An explicit setup action may create a new runtime, but must never
        // take ownership of (or repair in place) a location recorded by an older build.
        runtimeRoot = defaultRuntimeRoot();
        project = join(runtimeRoot, 'project');
        this.runtimeProject = project;
        writeRuntimeLocation(runtimeRoot, true);
        this.pushLog(
          'out',
          'Creating a separate Electron runtime; existing environment preserved.',
        );
        this.emitStatus();
        const fallbackReusable = await runtimeProjectReady(backendRoot(), project);
        if (gen !== this.generation || controller.signal.aborted) return;
        if (fallbackReusable) {
          await this.start();
          return;
        }
      }
      if (
        configured &&
        samePath(configured.root, runtimeRoot) &&
        !samePath(runtimeRoot, defaultRuntimeRoot())
      ) {
        // Electron may create or replace runtime files from this point forward.
        // Keep reused Tauri environments unowned so uninstall never removes them.
        writeRuntimeLocation(runtimeRoot, true);
      }
      await refreshSystemProxy();
      if (gen !== this.generation || controller.signal.aborted) return;
      await installRuntime(
        backendRoot(),
        project,
        findUv(),
        (command, args, cwd, env, options) => {
          // A planning run (uv's dry run) is read, not shown: its package list
          // would read as installs to the progress tracker.
          if (options?.quiet)
            return runRuntimeProbe(
              command,
              args,
              cwd,
              { ...childEnv(this.port, this.runtimeRegion), ...env },
              {
                timeoutMs: options.timeoutMs,
                signal: controller.signal,
                captureStderr: true,
              },
            );
          if (options?.timeoutMs)
            return runRuntimeProbe(
              command,
              args,
              cwd,
              { ...childEnv(this.port, this.runtimeRegion), ...env },
              {
                timeoutMs: options.timeoutMs,
                signal: controller.signal,
                onSpawn: (child) => {
                  this.child = child;
                  this.attachLineReader(child.stdout, 'out');
                  this.attachLineReader(child.stderr, 'err');
                },
                onClose: (child) => {
                  if (this.child === child) this.child = null;
                },
              },
            );
          return new Promise<string>((resolve, reject) => {
            if (controller.signal.aborted) {
              reject(controller.signal.reason);
              return;
            }
            const launchFailed = (err: unknown) =>
              reject(
                Object.assign(new Error(spawnFailureMessage(command, err)), {
                  code: (err as NodeJS.ErrnoException | undefined)?.code,
                }),
              );
            let child: ChildProcess;
            try {
              child = spawn(command, args, {
                cwd,
                env: { ...childEnv(this.port, this.runtimeRegion), ...env },
                windowsHide: true,
                detached: process.platform !== 'win32',
                stdio: ['pipe', 'pipe', 'pipe'],
              });
            } catch (err) {
              // Windows throws a refused launch here instead of emitting `error`.
              launchFailed(err);
              return;
            }
            this.child = child;
            this.setupProgress.restartStallClock();
            let stallError: Error | undefined;
            // uv's own retries did not help, or the user raised its timeout: start over (#3950).
            const stallWatch = setInterval(() => {
              const snapshot = this.setupProgress.snapshot();
              if (stallError || !downloadStallExceeded(snapshot)) return;
              stallError = Object.assign(
                new Error(
                  `Download timed out: no data for ${snapshot.stalledSeconds} s from ${snapshot.downloadHost ?? 'the download server'}`,
                ),
                { code: 'DOWNLOAD_STALLED' },
              );
              this.pushLog('err', stallError.message);
              // Not a backend shutdown: setup's uv has no server to tell.
              void this.killChild();
            }, 5_000);
            let capturedStdout = '';
            let capturedStderr = '';
            child.stderr?.on('data', (chunk: Buffer | string) => {
              capturedStderr = (capturedStderr + chunk.toString()).slice(-8_192);
            });
            child.stdin?.on('error', () => {});
            child.stdout?.on('data', (chunk: Buffer | string) => {
              capturedStdout = (capturedStdout + chunk.toString()).slice(-65_536);
            });
            this.attachLineReader(child.stdout, 'out');
            this.attachLineReader(child.stderr, 'err');
            child.on('error', (err) => {
              clearInterval(stallWatch);
              launchFailed(err);
            });
            child.on('close', (code) => {
              clearInterval(stallWatch);
              if (this.child === child) this.child = null;
              if (stallError) reject(stallError);
              else if (code === 0) resolve(capturedStdout);
              else
                reject(
                  Object.assign(new Error(`Runtime setup exited with code ${code}`), {
                    code,
                    stdout: capturedStdout,
                    stderr: capturedStderr,
                  }),
                );
            });
          });
        },
        controller.signal,
        (phase) => {
          if (gen !== this.generation) return;
          this.setupPhase = phase;
          this.setupLog.append(`Phase: ${phase}`);
          this.emitStatus();
        },
        this.runtimeRegion,
        {
          keepExistingFiles: sameStoredRoot(runtimeRoot)?.existing?.includes('project') === true,
          log: (line) => {
            if (gen === this.generation) this.pushLog('out', line);
          },
          transfer: (name, received, total, host) => {
            if (gen !== this.generation) return;
            this.setupProgress.observeTransfer(name, received, total, undefined, host);
            this.emitStatus();
          },
          pypiHost: (host, torchHost) => {
            if (gen !== this.generation) return;
            void runtimeDownloadHosts(
              backendRoot(),
              process.platform,
              process.arch,
              host,
              torchHost,
            )
              .then((hosts) => this.setupProgress.setDownloadHosts(hosts))
              .catch(() => undefined);
          },
        },
      );
      if (gen === this.generation) {
        this.setupLog.append('Runtime installation completed');
        await this.start();
      }
    } catch (error) {
      // Read before writing any state: a Cancel (restart) during this await
      // owns the stage, and a stale failure must not overwrite its Resume screen.
      const interrupted =
        gen === this.generation ? await runtimeInstallInterrupted(project) : false;
      if (gen === this.generation) {
        this.setupFailedDownloadSource = runtimeFailureDownloadSource(error);
        const code = (error as NodeJS.ErrnoException)?.code;
        const output = setupErrorOutput(error);
        this.setupIssue =
          code === 'INTEL_MAC_UNSUPPORTED'
            ? (platformSetupIssue() ?? 'unsupported_platform')
            : code === 'ENOSPC'
              ? 'space'
              : code === MISSING_SYSTEM_LIBRARY_CODE
                ? 'missing_system_library'
                : code === OUTDATED_SYSTEM_LIBRARY_CODE
                  ? 'outdated_system_library'
                  : code === TORCH_DLL_INIT_FAILED_CODE
                    ? 'torch_dll_init_failed'
                    : code === RUNTIME_FILES_LOCKED_CODE
                      ? 'files_locked'
                      : ['EACCES', 'EPERM', 'EROFS'].includes(code || '')
                        ? 'access'
                        : setupOutputIssue(output);
        this.setupRequiredGib =
          code === 'ENOSPC' ? (error as { requiredGib?: number }).requiredGib : undefined;
        this.runtimeRepairFailed = this.repairAttempted;
        this.runtimeInterrupted = interrupted;
        const message = [runtimeFailureMessage(error), shortSetupError(output)]
          .filter(Boolean)
          .join('\n');
        this.pushLog('err', message);
        this.setStage('setup_required', { message });
      }
    } finally {
      stopWatching();
      if (this.installation === controller) this.installation = null;
      settled();
    }
  }

  /**
   * uv prints nothing while a large wheel downloads, so watch its cache for
   * in-flight bytes. Growth keeps the stall watchdog alive (#3411) and is the
   * byte count on the setup card when uv prints no received/total line (#4836).
   */
  private watchSetupDownloads(gen: number, signal: AbortSignal): () => void {
    const reporter = new SetupDownloadReporter();
    void Promise.resolve()
      .then(() =>
        runtimeDownloadHosts(
          backendRoot(),
          process.platform,
          process.arch,
          pypiFilesHost(this.runtimeRegion),
        ),
      )
      .then((hosts) => this.setupProgress.setDownloadHosts(hosts))
      .catch(() => undefined);
    let sampling = false;
    const timer = setInterval(() => {
      if (sampling || signal.aborted || gen !== this.generation || this.stage !== 'installing')
        return;
      if (this.setupPhase !== 'installing_deps' || !this.runtimeProject) return;
      sampling = true;
      void inFlightDownloadBytes(runtimeUvCache(this.runtimeProject))
        .then((bytes) => {
          if (signal.aborted || gen !== this.generation || this.stage !== 'installing') return;
          this.setupProgress.observeInFlight(bytes);
          const snapshot = this.setupProgress.snapshot();
          for (const line of reporter.lines(snapshot)) this.pushLog('out', line);
          if (snapshot.downloadsComplete === false) this.emitStatus();
        })
        .catch(() => undefined)
        .finally(() => {
          sampling = false;
        });
    }, 3_000);
    timer.unref?.();
    return () => clearInterval(timer);
  }

  private cpuSetupAvailable(): boolean {
    if (!['setup_required', 'installing'].includes(this.stage)) return false;
    if (!app.isPackaged || !runtimeSetupSupported()) return false;
    return cpuSetupOffered({
      stage: this.stage,
      ...(this.failure ? { failureCode: this.failure.code } : {}),
      progress: this.setupProgress.snapshot(),
      choice: resolveTorchVariant(),
      cpuApplies: cpuTorchApplies(process.platform, process.arch),
    });
  }

  /**
   * A CPU choice saved by an earlier setup outlives an uninstall, and the setup
   * screen then showed "CPU build (set by you)" with no way back (#4730). Offer the
   * build this host would get without it, before an install starts.
   */
  private detectedBuildAvailable(): boolean {
    if (this.stage !== 'setup_required' || this.setupIssue) return false;
    if (!app.isPackaged || !runtimeSetupSupported() || !savedCpuChoiceActive()) return false;
    const { OMNIVOICE_TORCH_VARIANT: _saved, ...unpinned } = process.env;
    // Only CPU versus GPU matters here. The legacy-card check behind cu126 runs
    // nvidia-smi synchronously, which must not block the status getter; the
    // setup hardware probe primes it once the saved choice is gone.
    const choice = resolveTorchVariant(
      unpinned,
      process.platform,
      process.arch,
      undefined,
      () => false,
    );
    return choice.variant !== 'cpu';
  }

  /** Forget the saved CPU choice; setup then names and installs the detected build. */
  useDetectedBuild(): void {
    if (!this.detectedBuildAvailable()) return;
    if (!forgetSavedCpuChoice()) return;
    this.setupHardware = undefined;
    this.setupHardwareProbed = false;
    this.setupHardwareGeneration += 1;
    this.emitStatus();
  }

  /** Give up on the CUDA download, even a stuck one, and install the smaller CPU build. */
  async setupRuntimeOnCpu(): Promise<void> {
    if (!this.cpuSetupAvailable()) return;
    const installing = this.installation;
    // Abort alone doesn't stop a running uv: its runner only checks before spawning.
    installing?.abort();
    const gen = ++this.generation;
    await this.killChild(true);
    const stopped =
      !installing || (await settledWithin(this.installationSettled, this.installStopTimeoutMs));
    // Cancel or quit during those waits wins: nothing here may undo it.
    if (gen !== this.generation) return;
    if (!stopped) {
      // Two installs must not share one folder, so don't start the CPU one.
      const message = 'Could not stop the running download. Restart VoiceStudio and try again.';
      this.pushLog('err', message);
      this.setupIssue = 'install_stuck';
      this.setStage('setup_required', { message });
      // It may still stop late; setup can run again from then on.
      void this.installationSettled.then(() => {
        if (this.setupIssue !== 'install_stuck') return;
        this.setupIssue = undefined;
        // A restart or shutdown since then owns the stage now.
        if (gen === this.generation) this.setStage('setup_required', { message: undefined });
      });
      return;
    }
    process.env.OMNIVOICE_TORCH_VARIANT = 'cpu';
    // The setup screen names the build it will install; detect it again.
    this.setupHardware = undefined;
    this.setupHardwareProbed = false;
    this.setupHardwareGeneration += 1;
    if (!saveTorchVariant('cpu'))
      this.setupLog.append('Could not save the CPU choice; the next launch may ask again');
    await this.start();
    await this.setupRuntime();
  }

  /** Remove only an Electron-owned Python project, then perform a fresh install. */
  async cleanSetupRuntime(): Promise<void> {
    if (
      !runtimeSetupSupported() ||
      !app.isPackaged ||
      this.installation ||
      this.cleaningRuntime ||
      this.stage !== 'setup_required'
    )
      return;
    const configured = storedRuntimeLocation();
    const candidate =
      this.runtimeProject ?? join(configured?.root ?? defaultRuntimeRoot(), 'project');
    const runtimeRoot = dirname(candidate);
    const project = join(runtimeRoot, 'project');
    if (!samePath(candidate, project))
      throw new Error('Runtime cleanup refused for an invalid project path');
    const owned =
      samePath(runtimeRoot, defaultRuntimeRoot()) ||
      Boolean(configured?.owned && samePath(configured.root, runtimeRoot));
    if (!owned) throw new Error('Runtime cleanup refused for an unowned environment');
    this.runtimeProject = project;
    const gen = this.generation;
    this.cleaningRuntime = true;
    try {
      if (configured?.existing?.includes('project') && samePath(configured.root, runtimeRoot)) {
        // The folder was there before the user picked this location. Setup repairs
        // it in place; deleting it could remove files that are not ours.
        this.pushLog('out', 'Keeping the existing project folder; repairing it in place.');
      } else {
        await promoteLegacyRuntimeCaches(project);
        await rm(project, { recursive: true, force: true });
      }
    } catch (error) {
      if (gen === this.generation) {
        this.setupIssue = ['EACCES', 'EPERM', 'EROFS'].includes(
          (error as NodeJS.ErrnoException).code || '',
        )
          ? 'access'
          : undefined;
        const message = runtimeFailureMessage(error);
        this.pushLog('err', message);
        this.setStage('setup_required', { message });
      }
      return;
    } finally {
      this.cleaningRuntime = false;
    }
    if (gen !== this.generation) return;
    this.setupIssue = undefined;
    this.setupRequiredGib = undefined;
    this.runtimeInterrupted = false;
    this.setupPhase = 'checking';
    this.message = undefined;
    await this.setupRuntime();
  }

  /**
   * Whether "Restart on CPU" can work: our own local backend crashed, and the
   * stored Settings choice decides its device. An `OMNIVOICE_DEVICE` the user
   * set in the environment wins over Settings, and a custom
   * `OMNIVOICE_BACKEND_CMD` may not read VoiceStudio's settings at all, so
   * writing them would not help in either case.
   */
  private cpuRestartAvailable(): boolean {
    return (
      this.stage === 'crashed' &&
      this.managed &&
      !this.remoteUrl &&
      !parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD) &&
      Boolean(this.launchLog) &&
      !this.launchLog?.env.OMNIVOICE_DEVICE?.trim()
    );
  }

  /**
   * Recovery that needs no running backend: Settings → Performance & Device
   * cannot load or save while the engine is down, so the failure screen stores
   * the same CPU choice in the backend's prefs.json and starts it again. The
   * user switches back in that Settings control once a driver update is in.
   */
  async restartOnCpu(): Promise<void> {
    const launch = this.launchLog;
    if (!this.cpuRestartAvailable() || !launch)
      throw new Error('Restart on CPU is only available after the local engine crashed');
    // This restart replaces a pending automatic one, which could otherwise
    // start the engine on the old device while the preference is written.
    this.autoRestartAt = undefined;
    this.emitStatus();
    await pinComputeDeviceToCpu(backendDataDir(launch));
    this.pushLog(
      'out',
      'Compute device set to CPU from the failure screen; restarting the engine.',
    );
    await this.restart();
  }

  /** Kill the managed child (if any) and run the attach-or-spawn sequence again. */
  async restart(): Promise<void> {
    if (this.installation) {
      this.setupLog.append('Setup cancelled by restart; completed downloads retained');
      // Cancel on the progress screen lands here. Offer Resume instead of
      // starting the same install again or reporting a failed repair.
      this.setupCancelled = true;
    }
    this.installation?.abort();
    this.generation++;
    await this.killChild(true);
    await this.start();
  }

  /** Tear the backend down: process tree first, then the stdin liveness pipe. */
  async shutdown(): Promise<void> {
    if (this.installation)
      this.setupLog.append('Application closing during setup; completed downloads retained');
    this.generation++;
    this.shuttingDown = true;
    this.installation?.abort();
    await this.killChild(true);
    this.exitCode = undefined;
    this.exitSignal = undefined;
    this.setStage('idle', { managed: false, message: undefined });
    await this.setupLog.flush();
  }

  async testRemote(url: string, apiKey: string): Promise<RemoteBackendProbe> {
    const result = await probeRemoteBackend(url, apiKey);
    if (result.ok) this.testedRemote = { url: result.target, session: result.session };
    else this.testedRemote = null;
    return result.ok
      ? {
          ok: true,
          detail: result.detail,
          target: result.target,
          authenticated: Boolean(result.session),
        }
      : result;
  }

  async useRemote(url: string, apiKey: string): Promise<RemoteBackendProbe> {
    const trimmed = url.trim().replace(/\/+$/, '');
    let result;
    if (!apiKey.trim() && this.testedRemote?.url === trimmed) {
      result = {
        ok: true as const,
        detail: '',
        target: this.testedRemote.url,
        session: this.testedRemote.session,
      };
    } else {
      result = await probeRemoteBackend(url, apiKey);
    }
    if (!result.ok) return result;
    saveRemoteBackend(this.remotePath, result.target);
    this.remoteUrl = result.target;
    this.remoteSession = result.session;
    this.testedRemote = null;
    await this.restart();
    return {
      ok: true,
      detail: result.detail,
      target: result.target,
      authenticated: Boolean(result.session),
    };
  }

  async useLocal(): Promise<BackendConnection> {
    const target = this.remoteUrl;
    const session = this.activeSession();
    this.remoteUrl = null;
    this.remoteSession = null;
    this.testedRemote = null;
    saveRemoteBackend(this.remotePath, null);
    if (target && session) {
      void fetch(`${target}/api/auth/session`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${session.token}` },
        signal: AbortSignal.timeout(1500),
      }).catch(() => {});
    }
    await this.restart();
    return this.connection;
  }

  private runtimeStorage(): Pick<BackendStatus, 'runtimeStorage'> {
    const stored = storedRuntimeLocation();
    const root = this.runtimeProject ? dirname(this.runtimeProject) : null;
    if (!stored || !root || !samePath(stored.root, root)) return {};
    const scoped = scopedRuntimeRoot();
    if (scoped)
      return { runtimeStorage: { ...scopedStorage(scoped), data: launcherDataDir(stored) } };
    // Back in the default folder, only a library kept elsewhere is worth naming.
    return stored.library ? { runtimeStorage: { data: launcherDataDir(stored) } } : {};
  }

  setRuntimeLocation(parent: string | null): { path: string; custom: boolean } {
    if (
      !app.isPackaged ||
      // A failed start can be fixed by moving the runtime (permission, synced
      // folder, missing environment), so those stages may change location too.
      !['setup_required', 'failed', 'crashed', 'port_in_use'].includes(this.stage) ||
      this.installation ||
      this.cleaningRuntime
    )
      throw new Error('runtime_location_unavailable');
    const defaultRoot = defaultRuntimeRoot();
    const root = parent === null ? defaultRoot : selectedRuntimeRoot(parent);
    if (parent !== null) assertOutsideAppFolder(root);
    const locationFile = join(app.getPath('userData'), RUNTIME_LOCATION_FILE);
    const defaults = { root: defaultRoot, owned: true, scoped: false };
    if (samePath(root, defaultRoot) && !libraryToKeep(defaults)) {
      rmSync(locationFile, { force: true });
    } else if (samePath(root, defaultRoot)) {
      writeRuntimeLocation(root, true, false);
    } else {
      // Picking the same folder again must not treat setup's own files as the user's.
      const stored = sameStoredRoot(root);
      if (stored?.existing) writeRuntimeLocation(root, stored.owned, true);
      else writeRuntimeLocation(root, false, true, existingRuntimeEntries(root));
    }
    this.runtimeProject = join(root, 'project');
    this.message = undefined;
    this.emitStatus();
    return { path: root, custom: !samePath(root, defaultRoot) };
  }

  setRuntimeRegion(raw: unknown): RuntimeRegion {
    if (this.stage !== 'setup_required' || this.installation || this.cleaningRuntime)
      throw new Error('runtime_region_unavailable');
    if (typeof raw !== 'string' || !RUNTIME_REGIONS.has(raw as RuntimeRegion))
      throw new Error('invalid_runtime_region');
    const path = runtimePreferencesPath();
    const temporary = path + '.' + process.pid + '.tmp';
    try {
      writeFileSync(temporary, JSON.stringify({ region: raw }, null, 2));
      renameSyncWithRetry(temporary, path);
    } finally {
      rmSync(temporary, { force: true });
    }
    this.runtimeRegion = raw as RuntimeRegion;
    this.emitStatus();
    return this.runtimeRegion;
  }

  /** A custom runtime is removable only when this Electron install created it. */
  get ownedRuntimeRoot(): string | null {
    const configured = storedRuntimeLocation();
    return configured?.owned === true && !samePath(configured.root, defaultRuntimeRoot())
      ? configured.root
      : null;
  }

  /**
   * What an uninstall may remove from the runtime location. A location chosen in
   * setup also holds the user's data and models, which the uninstall prompt
   * handles as separate choices, so only the runtime's own folders are listed,
   * without any that were already there when the location was picked.
   */
  get ownedRuntimeEntries(): string | string[] | null {
    const root = this.ownedRuntimeRoot;
    const stored = storedRuntimeLocation();
    if (!root || stored?.scoped !== true) return root;
    return RUNTIME_ENTRIES.filter((name) => !stored.existing?.includes(name)).map((name) =>
      join(root, name),
    );
  }

  websocketUrl(path: '/ws/transcribe' | '/ws/events' | '/ws/tts'): Promise<string> {
    return remoteWebSocketUrl(this.baseUrl, path, this.remoteUrl ? this.activeSession() : null);
  }

  private setStage(
    stage: BackendStage,
    patch: {
      managed?: boolean;
      message?: string | undefined;
      diagnosis?: BackendStatus['diagnosis'];
    } = {},
  ): void {
    this.stage = stage;
    if (stage !== 'crashed') this.autoRestartAt = undefined;
    this.diagnosis = patch.diagnosis;
    if ('managed' in patch) this.managed = patch.managed ?? false;
    if ('message' in patch) this.message = patch.message;
    this.diagnoseFailure();
    this.warnAboutSmartAppControl();
    this.emitStatus();
  }

  /** Read before the large download. It warns only; the user can still install. */
  private warnAboutSmartAppControl(): void {
    if (this.stage !== 'setup_required' || process.platform !== 'win32') return;
    if (this.setupSmartAppControl) return;
    this.setupSmartAppControl = 'unknown';
    void readSmartAppControlAsync()
      .then((state) => {
        this.setupSmartAppControl = state;
        this.emitStatus();
      })
      .catch(() => undefined);
  }

  /**
   * Names the current failure straight away, then adds what the OS can say about
   * a refusal. The probes run after the failure is on screen and only after a
   * refusal, so they can neither delay the error nor slow a healthy start.
   */
  private diagnoseFailure(): void {
    const diagnosis = ++this.failureDiagnosis;
    const failing =
      ['failed', 'crashed', 'port_in_use', 'unresponsive'].includes(this.stage) ||
      (this.stage === 'setup_required' && (Boolean(this.message) || Boolean(this.setupIssue)));
    if (!failing || this.remoteUrl) {
      this.failure = undefined;
      return;
    }
    const progress = this.setupProgress.snapshot();
    const failedSource = this.stage === 'setup_required' ? this.setupFailedDownloadSource : null;
    const downloadHost = failedSource?.host ?? progress.downloadHost;
    // Quoted log lines are evidence, not the cause (#3724).
    const causeText = withoutBackendLogEvidence(this.message ?? '');
    const program = refusedProgram(causeText);
    const refused =
      launchRefused(causeText) ||
      /Windows refused to load/.test(causeText) ||
      windowsLoadBlock(this.childErrorLog) !== null;
    const custom = Boolean(parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD));
    const build = (trust: TrustFacts & FaultFacts = {}): InstallFailure => ({
      code: classifyInstallFailure({
        stage: this.stage,
        message: this.message,
        setupIssue: this.setupIssue,
        exitCode: this.exitCode,
        signal: this.exitSignal,
        logLines: [...this.childLog, ...this.childErrorLog],
        stalled: progress.stalled,
        ...trust,
      }),
      stage: this.stage,
      elapsedSeconds: Math.round((Date.now() - this.startedAt) / 1000),
      setupPhase: this.stage === 'setup_required' ? this.setupPhase : undefined,
      ...(program
        ? {
            program: programBasename(program),
            programLocation: custom
              ? ('custom' as const)
              : this.runtimeProject && program.startsWith(dirname(this.runtimeProject))
                ? ('runtime' as const)
                : ('other' as const),
          }
        : {}),
      errorCode: /\b(UNKNOWN|EPERM|EACCES|ENOENT|ENOSPC)\b/.exec(this.message ?? '')?.[1],
      ...(typeof this.exitCode === 'number' ? { exitCode: this.exitCode } : {}),
      ...(this.exitSignal ? { signal: String(this.exitSignal) } : {}),
      ...(downloadHost ? { downloadHost } : {}),
      ...(failedSource?.host ? { failedDownloadHost: failedSource.host } : {}),
      // The transfer total belongs to the progress source, not a different failed archive.
      ...(progress.downloadedBytes && (!failedSource || failedSource.host === progress.downloadHost)
        ? { downloadedBytes: progress.downloadedBytes }
        : {}),
      ...(progress.stalledSeconds ? { stalledSeconds: progress.stalledSeconds } : {}),
      proxyConfigured: Boolean(
        process.env.HTTPS_PROXY || process.env.https_proxy || process.env.ALL_PROXY,
      ),
      region: this.runtimeRegion,
      ...(this.runtimeFreeGib !== undefined ? { diskFreeGb: this.runtimeFreeGib } : {}),
      ...trust,
    });
    this.failure = build();
    if (!refused && this.stage === 'crashed' && this.managed) {
      // A native fault's Python dump names a frame, not the library that crashed.
      if (!isNativeFaultExit({ exitCode: this.exitCode, signal: this.exitSignal })) return;
      void collectFaultFacts({
        pid: this.childPid,
        launchedAt: this.launchLog?.startedAt,
      }).then((fault) => {
        if (diagnosis !== this.failureDiagnosis || !fault.faultingModule) return;
        this.failure = build(fault);
        this.emitStatus();
      });
      return;
    }
    if (!refused) return;
    void collectTrustFacts({
      program,
      runtimeRoot: this.runtimeProject ? dirname(this.runtimeProject) : undefined,
      run: runProbe,
      readSmartAppControl: readSmartAppControlAsync,
    }).then((trust) => {
      if (diagnosis !== this.failureDiagnosis) return;
      this.failure = build(trust);
      this.emitStatus();
    });
  }

  private async resolveRuntimeProject(): Promise<{
    project: string;
    ready: boolean;
    /** Why the selected project is not usable, when it was checked. */
    reason?: string;
  }> {
    const bundle = backendRoot();
    const own = join(defaultRuntimeRoot(), 'project');
    const configuredRoot = storedRuntimeRoot();
    const configured = configuredRoot ? join(configuredRoot, 'project') : null;
    // Explicit selection is authoritative, including when it needs setup.
    const candidates = (
      configured ? [configured] : [this.runtimeProject, own, ...legacyTauriRuntimeProjects()]
    ).filter((candidate): candidate is string => Boolean(candidate));
    const selected = configured ?? own;
    let selectedRefusal: RuntimeLaunchRefusedError | undefined;
    let reason: string | undefined;
    // Only the selected project's reason is reported: legacy candidates are optional.
    const noteReason = (project: string) => (why: string) => {
      if (samePath(project, selected)) reason = why;
    };
    for (const project of new Set(candidates.map((candidate) => resolve(candidate)))) {
      try {
        if (await runtimeProjectReady(bundle, project, noteReason(project))) {
          this.runtimeProject = project;
          rememberTorchVariant();
          if (project !== own && project !== configured)
            this.pushLog('out', `Reusing compatible Tauri runtime: ${project}`);
          return { project, ready: true };
        }
      } catch (error) {
        if (!(error instanceof RuntimeLaunchRefusedError)) throw error;
        // A legacy candidate must not prevent setup or reuse of another one.
        if (samePath(project, selected)) selectedRefusal = error;
      }
    }
    this.runtimeProject = selected;
    if (selectedRefusal) throw selectedRefusal;
    return { project: this.runtimeProject, ready: false, reason };
  }

  private emitStatus(): void {
    this.probeRuntimeFree();
    this.emit('status', this.status);
  }

  /** Reads the free space of the install drive once per location so the setup screen can show it. */
  private probeRuntimeFree(): void {
    if (this.stage !== 'setup_required' || !app.isPackaged) {
      this.freeProbeRoot = undefined;
      return;
    }
    const root = dirname(this.runtimeProject ?? join(defaultRuntimeRoot(), 'project'));
    if (this.freeProbeRoot === root) return;
    this.freeProbeRoot = root;
    void freeGb(root)
      .then((gb) => {
        if (this.freeProbeRoot !== root) return;
        this.runtimeFreeGib = gb ?? undefined;
        this.emit('status', this.status);
      })
      .catch(() => undefined);
  }

  private pushLog(
    stream: 'out' | 'err',
    line: string,
    fromChild = false,
    /** From a child replaced since: logged, but says nothing about the current one. */
    staleChild = false,
  ): void {
    // Backend output can carry a token or a home directory (and with it the
    // user's name). It is quoted in failure messages, shown in the log tail and
    // forwarded to repair agents, so it is scrubbed once, here, at the source.
    line = scrubText(cleanProcessLine(line));
    if (!line) return;
    if (stream === 'err' && !staleChild) this.crashes.captureLine(line);
    this.log.push(line);
    if (this.log.length > LOG_RING_LINES) this.log.splice(0, this.log.length - LOG_RING_LINES);
    // Failure messages quote the backend, not this shell. `log` also carries
    // the supervisor's own "Reusing compatible Tauri runtime"/"spawning in …"
    // lines, so taking its tail would report a launch banner as the backend's
    // last word — exactly the evidence a startup failure needs.
    if (fromChild) {
      this.lastChildOutputAt = Date.now();
      this.childLog.push(line);
      if (this.childLog.length > LOG_RING_LINES)
        this.childLog.splice(0, this.childLog.length - LOG_RING_LINES);
      if (stream === 'err') {
        this.childErrorLog.push(line);
        if (this.childErrorLog.length > LOG_RING_LINES)
          this.childErrorLog.splice(0, this.childErrorLog.length - LOG_RING_LINES);
      }
    }
    (stream === 'err' ? console.error : console.log)(`[backend] ${line}`);
    if (this.stage === 'installing') {
      this.setupLog.append(`[${stream}] ${line}`);
      this.setupProgress.ingest(line);
      this.emitStatus();
    }
  }

  private attachLineReader(
    readable: NodeJS.ReadableStream | null,
    stream: 'out' | 'err',
    gen?: number,
  ): void {
    if (!readable) return;
    let pending = '';
    const stale = () => gen !== undefined && gen !== this.generation;
    const flushPending = () => {
      if (pending.length > 0) this.pushLog(stream, pending, true, stale());
      pending = '';
    };
    readable.setEncoding('utf8');
    readable.on('data', (chunk: string) => {
      pending += chunk;
      const lines = pending.split(/[\r\n]+/);
      pending = lines.pop() ?? '';
      for (const line of lines)
        if (line.length > 0) this.pushLog(stream, readableProbeLine(line), true, stale());
    });
    readable.on('end', flushPending);
    readable.on('error', (error: unknown) => {
      flushPending();
      if (!isExpectedPipeClose(error)) {
        this.pushLog('err', `Backend ${stream} stream failed: ${errorMessage(error)}`);
      }
    });
  }

  /** Launch the resolved backend command and wire its lifecycle events. */
  /**
   * Schedules another launch after a transient spawn failure (the OS timed out or
   * had no room for the process, #4035). False when the failure is final.
   */
  private retrySpawn(err: unknown, plan: SpawnPlan, gen: number, attempt: number): boolean {
    const code = (err as NodeJS.ErrnoException | undefined)?.code;
    if (code !== 'ETIMEDOUT' && code !== 'EAGAIN') return false;
    if (attempt >= SPAWN_RETRY_DELAYS_MS.length) return false;
    // A synchronous first failure leaves start() without a readiness wait; an
    // asynchronous one keeps the wait that is already running for this launch.
    const needsReadyWait = this.stage !== 'starting';
    // Anything that moves the stage meanwhile (a backend answered, the user
    // stopped it, a failure was reported) owns what happens next.
    const stageAtFailure = this.stage;
    const delay = SPAWN_RETRY_DELAYS_MS[attempt];
    // The readiness wait already running counts its budget from the retried
    // launch, not from the attempt that failed.
    if (!needsReadyWait) this.readinessClockAt = Date.now() + delay;
    this.pushLog(
      'err',
      `Starting the backend failed (${errorMessage(err)}); retrying in ${delay / 1000} s.`,
    );
    setTimeout(() => {
      if (gen !== this.generation || this.shuttingDown || this.child) return;
      if (this.stage !== stageAtFailure) return;
      this.spawnChild(plan, gen, attempt + 1);
      if (needsReadyWait && gen === this.generation && this.stage === 'starting') {
        void this.waitUntilReady(gen, startupBudgetMs());
      }
    }, delay);
    return true;
  }

  /** Optional proof starts before spawn and never delays readiness. */
  private async prepareDataIdentity(launch: BackendLaunchLog, generation: number): Promise<void> {
    const proof = {
      generation,
      launch,
      settled: false,
      frozen: false,
      value: undefined as string | undefined,
    };
    this.identityProof = proof;
    this.identityChecked = false;
    this.dataIdentity = undefined;
    this.dataIdentityChild = null;
    try {
      if (
        !app.isPackaged ||
        this.remoteUrl ||
        parseBackendCmdOverride(launch.env.OMNIVOICE_BACKEND_CMD)
      )
        return;
      const directory = await launchDataRootEstablished(launch);
      if (!directory) return;
      if (proof.frozen || this.identityProof !== proof || generation !== this.generation) return;
      const value = await localDataIdentity(directory);
      if (!proof.frozen && this.identityProof === proof && generation === this.generation)
        proof.value = value;
    } catch {
      /* Unknown provenance must not affect backend startup. */
    } finally {
      proof.settled = true;
    }
  }

  private spawnChild(plan: SpawnPlan, gen: number, attempt = 0): void {
    this.crashes.startProcess();
    const [command, ...args] = plan.argv;
    // A custom command bypasses the managed runtime; its own executable is the
    // only thing that can be repaired.
    const runtimeOwned = !parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD);
    if (!command) {
      this.setStage('failed', { message: 'Empty backend command' });
      return;
    }
    console.log(`[backend] spawning in ${plan.cwd}: ${plan.argv.join(' ')}`);
    let child: ChildProcess;
    const processOptions = managedBackendSpawnOptions(this.port, this.runtimeRegion);
    const fallback = applyWeightLoadFallback(processOptions.env, this.crashes.all());
    if (fallback) {
      console.log(`[backend] ${fallback}`);
      this.pushLog('out', fallback);
    }
    const runId = randomUUID();
    processOptions.env[RUN_ID_ENV] = runId;
    processOptions.env[ENDED_RUNS_ENV] = endedRunsFile();
    // Per launch: a failed spawn must not leave an older launch's log in place.
    this.launchLog = null;
    const launch: BackendLaunchLog = {
      env: processOptions.env,
      cwd: plan.cwd,
      startedAt: Date.now(),
    };
    void this.prepareDataIdentity(launch, gen);
    try {
      child = spawn(command, args, {
        cwd: plan.cwd,
        env: processOptions.env,
        // stdin is the liveness contract: it stays open, unwritten, until quit.
        stdio: processOptions.stdio,
        windowsHide: true,
        // POSIX: own process group so the whole tree can be signalled at once.
        detached: process.platform !== 'win32',
      });
    } catch (err) {
      if (this.retrySpawn(err, plan, gen, attempt)) return;
      // The launch was ours: reports must not call this an attached backend.
      this.setStage('failed', {
        managed: runtimeOwned,
        message: spawnFailureMessage(command, err, { runtimeOwned }),
      });
      return;
    }
    this.child = child;
    this.backendRun = { id: runId, child };
    this.childPid = child.pid;
    this.launchLog = launch;
    if (processOptions.drainFd !== null) {
      // Python passes this child-side descriptor to every nested operation.
      // Reading the parent side keeps the ownership channel live and lets
      // Node observe EOF only after the complete backend subtree releases it.
      const drain = child.stdio?.[processOptions.drainFd] as
        | NodeJS.ReadableStream
        | null
        | undefined;
      drain?.on('error', (error: unknown) => {
        if (!isExpectedPipeClose(error)) {
          this.pushLog('err', `Backend drain stream failed: ${errorMessage(error)}`);
        }
      });
      drain?.resume();
    }
    // EPIPE on a dying child must never take main down with it.
    child.stdin?.on('error', () => {});
    this.attachLineReader(child.stdout, 'out', gen);
    this.attachLineReader(child.stderr, 'err', gen);
    child.on('error', (err) => {
      if (gen !== this.generation) return;
      this.child = null;
      // Node reports EAGAIN (and other resource limits) here rather than throwing;
      // a child that never got a pid can be launched again.
      if (child.pid === undefined && this.retrySpawn(err, plan, gen, attempt)) return;
      this.setStage('failed', {
        managed: runtimeOwned,
        message: spawnFailureMessage(command, err, { runtimeOwned }),
      });
    });
    child.on('exit', (code, signal) => {
      if (this.child === child) this.child = null;
      if (gen !== this.generation || this.shuttingDown) return;
      void this.recoverAfterChildExit(gen, code, signal);
    });
    this.setStage('starting', { managed: true, message: undefined });
  }

  private async recoverAfterChildExit(
    gen: number,
    code: number | null,
    signal: NodeJS.Signals | null,
  ): Promise<void> {
    const exitedAt = Date.now();
    // A second VoiceStudio shell can deliberately replace this child between
    // process exit and its own listener becoming ready. Treat that handoff as
    // attachment, not a crash, and keep renderer requests paused meanwhile.
    this.setStage('attaching', { managed: false, message: undefined });
    const deadline = Date.now() + REPLACEMENT_ATTACH_GRACE_MS;
    let attachAttempt = 0;
    while (gen === this.generation && !this.shuttingDown) {
      if (await this.probe()) {
        if (gen !== this.generation || this.shuttingDown) return;
        this.exitCode = undefined;
        this.exitSignal = undefined;
        this.pushLog('out', 'Attached to the replacement VoiceStudio backend.');
        await this.markReady(gen, { managed: false, message: undefined }, true);
        return;
      }
      if (Date.now() >= deadline) break;
      await delay(readyPollDelayMs(attachAttempt++));
    }
    if (gen !== this.generation || this.shuttingDown) return;

    // End every readiness/supervisor loop for the dead ownership generation
    // before publishing the terminal result.
    this.generation++;
    // The engine this one replaces still holds the data folder: Windows can keep
    // a crashed process for a while to save its dump. Try again by itself (#5087).
    const heldFolder = busyDataFolder(this.childErrorLog);
    // Waiting for a predecessor is not a crash: recording each try would push the
    // crash that explains it out of the journal and out of the report.
    if (heldFolder) this.crashes.resetCapture(false);
    const recorded = heldFolder
      ? undefined
      : this.crashes.record(code, signal, exitedAt - this.startedAt, this.log, exitedAt);
    this.exitCode = code;
    this.exitSignal = signal;
    const bindFailure =
      code === EXIT_PORT_IN_USE ? 'in_use' : bindFailureFromLog(this.childLog.join('\n'));
    if (bindFailure === 'in_use') {
      this.setStage('port_in_use', {
        message: `Port ${this.port} is already in use by another process. Stop it or set OMNIVOICE_PORT.`,
      });
      return;
    }
    if (bindFailure === 'denied') {
      this.setStage('port_in_use', {
        message:
          `Windows or another program refused access to port ${this.port}. It is often in a reserved ` +
          'port range (Hyper-V, WSL, Docker) - run "netsh interface ipv4 show excludedportrange protocol=tcp" ' +
          'to check - or held exclusively. Set OMNIVOICE_PORT to a free port and restart.',
      });
      return;
    }
    // A native fault's last line is whatever followed the dump: the stdlib
    // frame that started the process, an extension-module list or an access
    // log line. Name the fault and where it happened instead (#2382, #2187).
    const lastLine = nativeFaultSummary(recorded?.logTail.join('\n') ?? '') || this.childLog.at(-1);
    const why = signal ? `signal ${signal}` : `exit code ${code}`;
    // The backend's own verdict names the cause of a failed start. Without it
    // the message quoted uvicorn's access log for the last /health poll —
    // "503 Service Unavailable" — and hid the import error that actually
    // killed the process (#3058).
    const startup = backendStartupFailure(this.childErrorLog);
    // Windows refused to load one of the runtime's files: name who did, since
    // the quoted DLL error alone reads like a broken install (#3209).
    // Python words the refusal in the Windows display language, so a non-English
    // message is matched by the Smart App Control state instead.
    const loadBlock =
      windowsLoadBlock(this.childErrorLog) ??
      (process.platform === 'win32' &&
      /dll load failed/i.test(this.childErrorLog.slice(-20).join('\n')) &&
      // A missing DLL is a broken runtime that repair can fix, not a refusal.
      !/the specified module could not be found|could not find module/i.test(
        this.childErrorLog.slice(-20).join('\n'),
      ) &&
      readSmartAppControl() === 'on'
        ? 'application_control'
        : null);
    if (loadBlock) {
      this.setStage('crashed', {
        managed: true,
        message: loadBlockMessage(why, lastLine ?? '', loadBlock),
      });
      return;
    }
    // A backend that died while importing its own dependencies is a broken
    // environment, not a crash to retry: its wheels are damaged or a system
    // library they link against is gone. Repair the managed runtime once per
    // launch instead of leaving the user with a dead app (#3058).
    if (this.canRepairRuntime() && isBrokenEnvironmentOutput(this.childErrorLog)) {
      this.repairAttempted = true;
      this.pushLog(
        'out',
        'The backend died while loading its Python dependencies; repairing the runtime.',
      );
      this.setStage('setup_required', { managed: true, message: undefined });
      void this.setupRuntime();
      return;
    }
    // An engine that was serving and then died is restarted on its own, with
    // backoff and a crash-loop limit. One that never started is not, unless it
    // was only waiting for its predecessor: that crash repeats, and its failure
    // screen names the fix.
    const served = this.readyGeneration === gen;
    const wait = served || heldFolder ? this.autoRestarts.next(exitedAt) : null;
    if (wait !== null) this.autoRestartAt = Date.now() + wait;
    // An engine that served and then died may have logged a full disk without dying of it.
    // The engine prints paths under a relative OMNIVOICE_DATA_DIR as it got them.
    const givenDataDir = this.launchLog?.env.OMNIVOICE_DATA_DIR?.trim();
    const storage =
      served || !this.launchLog
        ? undefined
        : dataStorageMessage(
            this.childErrorLog,
            scrubText(backendDataDir(this.launchLog)),
            ...(givenDataDir ? [scrubText(givenDataDir)] : []),
          );
    this.setStage('crashed', {
      // The child was ours: the failure belongs to the managed runtime, and a
      // report that says "Managed: false" sends the triage the wrong way.
      managed: true,
      message: heldFolder
        ? busyDataFolderMessage(heldFolder)
        : storage
          ? storage
          : startup
            ? `Backend failed to start during '${startup.step}' (${why}): ${startup.reason}`
            : `Backend exited unexpectedly (${why}).${lastLine ? ` Last output: ${lastLine}` : ''}${stderrTail(this.childErrorLog)}`,
    });
    if (wait === null) return;
    const crashedGeneration = this.generation;
    const scheduled = this.autoRestartAt;
    await delay(wait);
    // Retry, Restart on CPU or quitting during the wait takes over.
    if (
      crashedGeneration !== this.generation ||
      this.shuttingDown ||
      this.stage !== 'crashed' ||
      this.autoRestartAt !== scheduled
    )
      return;
    this.pushLog('out', `Restarting the engine automatically after the crash (${why}).`);
    await this.restart();
  }

  /**
   * Whether this launch may rebuild the managed runtime on its own.
   *
   * The same guard the setup flow uses: a packaged app with a user-initiated
   * runtime, no custom backend command, a resolved runtime project and no
   * install already running.
   */
  /**
   * Whether the resolved runtime project is one this install created. A
   * compatible legacy Tauri project can be adopted as the runtime; a crash-time
   * repair must never run `uv sync` inside files another install owns.
   */
  private ownsRuntimeProject(): boolean {
    const project = this.runtimeProject;
    if (!project) return false;
    if (samePath(project, join(defaultRuntimeRoot(), 'project'))) return true;
    const configured = storedRuntimeLocation();
    return Boolean(configured?.owned && samePath(project, join(configured.root, 'project')));
  }

  private canRepairRuntime(): boolean {
    return (
      app.isPackaged &&
      runtimeSetupSupported() &&
      !parseBackendCmdOverride(process.env.OMNIVOICE_BACKEND_CMD) &&
      !isUnsupportedPlatform() &&
      this.ownsRuntimeProject() &&
      !this.repairAttempted &&
      !this.installation &&
      !this.cleaningRuntime
    );
  }

  private async probe(baseUrl = this.baseUrl, identityOnly = false): Promise<boolean> {
    this.lastProbeOutcome = 'ok';
    try {
      // This runs for the entire desktop session. Use the canonical, tiny
      // liveness response instead of repeatedly serializing full hardware,
      // settings and path information from /system/info.
      const res = await fetch(`${baseUrl}/health`, {
        headers: this.requestHeaders(),
        signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
        redirect: this.remoteUrl ? 'follow' : 'error',
      });
      // Every local backend this shell can spawn or attach to stamps the
      // marker on every response (BackendMarkerMiddleware, #1385). A generic
      // health JSON on a loopback port, configured or fallback, must never
      // redirect renderer content to another service; an unmarked listener
      // is left alone and the launch reports the port as in use instead.
      // Remote backends were chosen explicitly and may predate the marker.
      const marked = Boolean(res.headers.get('x-omnivoice-backend'));
      if (identityOnly) return marked;
      if (!this.remoteUrl && !marked) {
        this.lastProbeOutcome = 'refused';
        return false;
      }
      if (!res.ok) {
        this.lastProbeOutcome = 'rejected';
        return false;
      }
      const body: unknown = await res.json();
      const healthy =
        typeof body === 'object' &&
        body !== null &&
        (body as { status?: unknown }).status === 'ok' &&
        typeof (body as { version?: unknown }).version === 'string';
      if (!healthy) this.lastProbeOutcome = 'rejected';
      return healthy;
    } catch (error) {
      const name = (error as { name?: unknown } | null)?.name;
      this.lastProbeOutcome =
        name === 'TimeoutError' || name === 'AbortError' ? 'timeout' : 'refused';
      return false;
    }
  }

  /** Keep probing a configured remote that was unreachable; resume supervision when it answers. */
  private async recoverWhenRemoteReturns(gen: number): Promise<void> {
    while (gen === this.generation && this.stage === 'failed' && this.remoteUrl) {
      await delay(SUPERVISE_POLL_MS);
      if (gen !== this.generation || this.stage !== 'failed') return;
      if (await this.probe()) {
        if (gen !== this.generation || this.stage !== 'failed') return;
        await this.markReady(gen, { message: undefined }, true);
        return;
      }
    }
  }

  /**
   * Whether a remote accepts this client's credentials. /health needs no admin
   * session, so it can answer while every authenticated call fails (the session
   * expired during an outage, or the key was rotated). Same check the remote
   * probe applies when connecting: an authenticated /system/info. Three-way,
   * because a timeout or a 5xx proves nothing about the session: only a 2xx is
   * `valid` and only 401/403 is `rejected`.
   */
  private async remoteCredentials(): Promise<'valid' | 'rejected' | 'inconclusive'> {
    if (!this.remoteUrl) return 'valid';
    try {
      const res = await fetch(`${this.baseUrl}/system/info`, {
        headers: this.requestHeaders(),
        signal: AbortSignal.timeout(REMOTE_AUTH_CHECK_TIMEOUT_MS),
        redirect: 'follow',
      });
      if (res.ok) return 'valid';
      return res.status === 401 || res.status === 403 ? 'rejected' : 'inconclusive';
    } catch {
      return 'inconclusive';
    }
  }

  /**
   * The one place a backend that just answered /health becomes `ready`. A local
   * backend is trusted on /health alone; a remote must also prove its
   * credentials are accepted, otherwise the workspace would resume while every
   * authenticated API and WebSocket call fails.
   *
   *  - valid: `ready`.
   *  - rejected: `failed` with the auth diagnosis.
   *  - inconclusive: the CURRENT state is kept. A `failed`/`unresponsive` remote
   *    is never promoted on an unverified session, and a first start reports
   *    uncertain connectivity (`unresponsive`) instead of `ready`. The
   *    supervisor re-checks on its next tick.
   *
   * Returns whether the stage is now `ready`.
   */
  private async markReady(
    gen: number,
    patch: { managed?: boolean; message?: string | undefined },
    superviseAfter: boolean,
  ): Promise<boolean> {
    const credentials = await this.remoteCredentials();
    if (gen !== this.generation) return false;
    if (credentials === 'valid') {
      if (!this.identityChecked) {
        this.identityChecked = true;
        const proof = this.identityProof;
        if (proof) proof.frozen = true;
        if (
          proof?.settled &&
          proof.generation === gen &&
          proof.launch === this.launchLog &&
          this.managed &&
          this.child &&
          !this.remoteUrl
        ) {
          this.dataIdentity = proof.value;
          this.dataIdentityChild = this.child;
        }
      }
      // A healthy run must not leave import errors behind: a later unrelated
      // exit would otherwise match them and be misread as a broken runtime.
      this.childErrorLog.length = 0;
      this.readyGeneration = gen;
      this.setStage('ready', patch);
    } else if (credentials === 'rejected') {
      if (this.diagnosis !== 'auth_required' || this.stage !== 'failed') {
        this.setStage('failed', {
          managed: false,
          message: `The remote backend at ${this.baseUrl} no longer accepts this app's credentials (its admin session expired or the key changed). Reconnect it with the API key.`,
          diagnosis: 'auth_required',
        });
      }
    } else if (this.stage !== 'failed' && this.stage !== 'unresponsive') {
      this.setStage('unresponsive', {
        managed: false,
        message: `Cannot confirm that the remote backend at ${this.baseUrl} accepts this app's credentials: its authenticated check did not complete. Retrying automatically.`,
        diagnosis: 'remote_unreachable',
      });
    }
    if (superviseAfter) this.supervise(gen);
    return credentials === 'valid';
  }

  /** Poll /health until ready, retiring the launch when the budget expires. */
  private async waitUntilReady(gen: number, budgetMs: number): Promise<void> {
    // `OMNIVOICE_STARTUP_BUDGET_S` bounds how long the *backend* may take to
    // answer, so it is measured from the moment this poll loop begins — which
    // is right after the process was spawned. Anchoring it to `startedAt`
    // charged the launch against the backend's window (#2445), and everything
    // ahead of the spawn is slow and independently bounded: resolving the
    // runtime imports torch in a child interpreter (30 s each, once per
    // candidate project, then again in resolveSpawnPlan), staging the bundled
    // sources is a recursive copy, and port selection walks up to 17
    // candidates. Once that pre-spawn work outlasted the budget, this loop
    // failed on its very first probe — killing a backend that had been alive
    // for a second and reporting "did not answer within 300 s".
    this.readinessClockAt = Date.now();
    const waitingStage = this.stage;
    let readyAttempt = 0;
    while (gen === this.generation && this.stage === waitingStage) {
      const ready = await this.probe();
      // Child-exit recovery owns its own grace period. Its transition from
      // starting to attaching must retire this launch's readiness deadline.
      if (gen !== this.generation || this.stage !== waitingStage) return;
      if (ready) {
        await this.markReady(gen, { message: undefined }, true);
        return;
      }
      if (gen !== this.generation || (this.stage !== 'starting' && this.stage !== 'attaching')) {
        return;
      }
      if (Date.now() > readinessDeadline(this.readinessClockAt, budgetMs, this.lastChildOutputAt)) {
        this.generation++;
        // killChild() nulls this.child, so record whether this launch owned a
        // process *before* tearing it down. Checking afterwards would
        // suppress the one diagnostic that matters — a managed backend that
        // died silently — and would let an attach-only wait blame output from
        // a backend this attempt never started.
        const owned = this.child !== null;
        // Taken before teardown too: killing the child can append shutdown
        // output, which must not replace the startup line the report needs.
        const lastOutput = owned ? this.childLog.at(-1) : undefined;
        // A managed backend that never printed still wrote its own log, so
        // quote that instead of reporting a bare "It printed no output.".
        const launch = owned && !lastOutput ? this.launchLog : null;
        const timedOutGeneration = this.generation;
        const log = launch ? await readBackendLogTail(launch) : undefined;
        // A restart or shutdown during the read advances the generation and
        // owns the backend now: never apply this launch's result over it. (The
        // child exiting meanwhile is still this timeout: its exit handler
        // already stands down for the advanced generation.)
        if (this.generation !== timedOutGeneration || this.shuttingDown) return;
        await this.killChild();
        this.setStage('failed', {
          message: startupTimeoutMessage(this.port, budgetMs, {
            owned,
            lastOutput,
            logPath: log?.path,
            logTail: log?.tail,
            logStale: log?.stale,
          }),
        });
        return;
      }
      await delay(readyPollDelayMs(readyAttempt++));
    }
  }

  private supervise(gen: number): void {
    if (this.supervisingGeneration === gen) return;
    this.supervisingGeneration = gen;
    let misses = 0;
    // Consecutive refused connections, classified from the LATEST probes: a
    // refusal followed by a timeout or an answer means the listener is back.
    let refusals = 0;
    // Consecutive answered-but-unhealthy probes, counted apart from refusals.
    let rejections = 0;
    // Healthy ticks since an auth_required remote was last re-validated.
    let authRecheck = 0;
    // Consecutive healthy probes: a steady backend is probed less often.
    let healthy = 0;
    const noteMiss = (): number => {
      refusals = this.lastProbeOutcome === 'refused' ? refusals + 1 : 0;
      rejections = this.lastProbeOutcome === 'rejected' ? rejections + 1 : 0;
      healthy = 0;
      return ++misses;
    };
    const release = (): void => {
      if (this.supervisingGeneration === gen) this.supervisingGeneration = null;
    };
    const tick = async (): Promise<void> => {
      await delay(superviseDelayMs(healthy));
      if (gen !== this.generation) {
        release();
        return;
      }
      if (await this.probe()) {
        // Only a backend that is ready and settled earns the slower cadence; a
        // recovering or auth_required one keeps the active period, so its
        // tick-counted re-validation (AUTH_RECHECK_TICKS) stays about 30 s.
        healthy = this.stage === 'ready' && !this.diagnosis ? healthy + 1 : 0;
        misses = 0;
        refusals = 0;
        rejections = 0;
        if (gen === this.generation && RECOVERABLE_STAGES.has(this.stage)) {
          // A remote parked on auth_required is re-validated only every Nth
          // healthy tick: the rejection will repeat until credentials change
          // (possibly outside this app), so checking each tick is wasted load,
          // but never checking would leave it failed after they are fixed.
          if (this.diagnosis !== 'auth_required' || ++authRecheck >= AUTH_RECHECK_TICKS) {
            authRecheck = 0;
            await this.markReady(gen, { message: undefined }, false);
          }
        }
      } else if (noteMiss() >= SUPERVISE_MISSES && gen === this.generation) {
        // The child-exit handler owns this bounded replacement handoff. It
        // will either attach or invalidate the generation before reporting a
        // crash, so this concurrent health loop must not race it.
        if (this.stage === 'attaching') {
          if (gen === this.generation) void tick();
          return;
        }
        // The listener keeps answering /health with something unhealthy. It is
        // neither busy nor dead, so say what is true instead of waiting
        // forever. `failed` is recoverable: the next healthy probe clears it,
        // and nothing is killed or respawned here.
        if (rejections >= SUPERVISE_REJECTIONS) {
          if (this.stage !== 'failed') {
            this.setStage('failed', {
              message: `The backend at ${this.baseUrl} answers /health but reports that it is not healthy.`,
              diagnosis: 'unhealthy',
            });
          }
          if (gen === this.generation) void tick();
          return;
        }
        // An answered-but-unhealthy probe is neither a stall nor a death, so it
        // must not announce "busy" or fall through to the crash path below
        // while the count above is still building.
        if (this.lastProbeOutcome === 'rejected') {
          if (gen === this.generation) void tick();
          return;
        }
        // Inference can monopolize Python's event loop longer than the health
        // deadline. A missed HTTP probe is not proof of process death. Keep
        // observing our live child; its exit handler owns crash reporting.
        //
        // Report this as `unresponsive`, NOT `failed` (#2430): the process is
        // demonstrably alive, so the failure channel would be a lie. `failed`
        // tears the workspace down behind an error gate, pauses every query
        // and dead-ends in-flight requests, all for a stall that the very next
        // probe clears. Announced once, then left to recover on its own.
        if (this.child && this.child.exitCode === null && this.child.signalCode === null) {
          if (this.stage !== 'unresponsive') {
            this.setStage('unresponsive', {
              message: `Backend is running but busy on port ${this.port}; it is not answering health checks right now. This resolves on its own once the current job finishes.`,
            });
          }
          if (gen === this.generation) void tick();
          return;
        }
        // An attached or remote backend has no child handle, but a refused
        // connection and a silent one differ: the kernel still accepts TCP for
        // a live process whose event loop is blocked, so timeouts alone are
        // never proof of death (#2601) — a long job can hold the loop for
        // hours. Stay `unresponsive`, keep probing, and let the user reconnect
        // from the status bar. Only consecutive refusals (the listener is
        // gone) declare it crashed.
        if (!this.managed && refusals < SUPERVISE_MISSES) {
          if (this.stage !== 'unresponsive') {
            this.setStage('unresponsive', {
              message: this.remoteUrl
                ? `Cannot confirm connectivity to the remote backend at ${this.baseUrl}: its health checks are timing out (a network problem, or the server is busy). Retrying automatically.`
                : `The external backend at ${this.baseUrl} is running but busy; it is not answering health checks right now. This resolves on its own once the current job finishes.`,
              // English above is for logs and bug reports; the renderer shows
              // the localized catalog string for this code.
              diagnosis: this.remoteUrl ? 'remote_unreachable' : undefined,
            });
          }
          if (gen === this.generation) void tick();
          return;
        }
        this.generation++;
        release();
        const wasManaged = this.managed;
        await this.killChild();
        this.setStage('crashed', {
          message: wasManaged
            ? `Backend stopped answering /health on port ${this.port}.`
            : `The external backend at ${this.baseUrl} stopped answering.`,
        });
        return;
      }
      if (gen === this.generation) void tick();
      else release();
    };
    void tick();
  }

  private async prepareDeliberateShutdown(): Promise<void> {
    if (!this.managed || this.remoteUrl) return;
    try {
      await fetch(`${this.baseUrl}/system/shutdown-intent`, {
        method: 'POST',
        headers: this.requestHeaders(),
        signal: AbortSignal.timeout(SHUTDOWN_INTENT_TIMEOUT_MS),
      });
    } catch {
      // Best effort: quitting must remain possible when the backend is wedged.
    }
  }

  /** This app is ending the engine on purpose: its next launch must not call that a crash. */
  endBackendRun(): void {
    if (this.backendRun) recordEndedRun(endedRunsFile(), this.backendRun, this.child, this.stage);
  }

  private async killChild(deliberate = false): Promise<void> {
    const child = this.child;
    if (!child || child.pid === undefined || child.exitCode !== null) {
      this.child = null;
      return;
    }
    const pid = child.pid;
    const exited = new Promise<void>((r) => {
      child.once('exit', () => r());
    });
    if (deliberate) {
      this.endBackendRun();
      await this.prepareDeliberateShutdown();
    }
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], {
        windowsHide: true,
      });
    } else {
      try {
        process.kill(-pid, 'SIGTERM');
      } catch {
        /* group already gone */
      }
      const result = await Promise.race([
        exited.then(() => 'exited'),
        delay(POSIX_SIGKILL_AFTER_MS),
      ]);
      if (result !== 'exited') {
        try {
          process.kill(-pid, 'SIGKILL');
        } catch {
          /* group already gone */
        }
      }
    }
    child.stdin?.end();
    await Promise.race([exited, delay(3000)]);
    if (this.child === child) this.child = null;
  }
}

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
