/**
 * One classifier for install and startup failures.
 *
 * Reporters rarely come back with more detail, so a failure has to identify
 * itself: a stable code, the fix for that code, and the facts a maintainer
 * needs. A code is only given with evidence for it; `UNCLASSIFIED` is a valid
 * answer and the raw message is always kept beside it.
 *
 * Adding a code: add it here, give it guidance, add the matching
 * `### CODE` section to docs/install/troubleshooting.md and the mirror entries
 * in backend/core/error_docs_map.py and errorDocsMap.ts, then add a real report
 * to installFailure.corpus.test.ts. installFailure.test.ts fails on any gap.
 */

import {
  backendStartupFailure,
  windowsLoadBlock,
  withoutBackendLogEvidence,
} from './backendOutput';
import {
  hasFaultEvidence,
  isExternalKillExit,
  isNativeFaultExit,
  normalizeExitCode,
  normalizeSignal,
} from './nativeExit';

export const INSTALL_FAILURE_CODES = [
  'WINDOWS_APP_CONTROL_BLOCKED',
  'ANTIVIRUS_BLOCKED',
  'CERTIFICATE_UNTRUSTED',
  'EXEC_REFUSED',
  'GATEKEEPER_QUARANTINE',
  'EXEC_NOEXEC_MOUNT',
  'RUNTIME_DOWNLOAD_STALLED',
  'RUNTIME_DOWNLOAD_INTERRUPTED',
  'DISK_FULL',
  'RUNTIME_FOLDER_DENIED',
  'RUNTIME_FILES_LOCKED',
  'RUNTIME_IN_SYNCED_FOLDER',
  'SYSTEM_LIBRARY_PROBLEM',
  'UNSUPPORTED_PLATFORM',
  'SOURCE_ENV_INCOMPLETE',
  'BROKEN_VENV',
  'NATIVE_ACCESS_VIOLATION',
  'NATIVE_ILLEGAL_INSTRUCTION',
  'NATIVE_IN_PAGE_ERROR',
  'NATIVE_CRASH',
  'STARTUP_TIMEOUT_SILENT',
  'STARTUP_TIMEOUT_OUTPUT',
  'BACKEND_STARTUP_FAILED',
  'PORT_IN_USE',
  'ROCM_NOT_CONFIGURED',
  'UNCLASSIFIED',
] as const;

export type InstallFailureCode = (typeof INSTALL_FAILURE_CODES)[number];

export type SmartAppControlState = 'on' | 'evaluation' | 'off' | 'unknown';

/** Everything a failure report states about itself. Every fact may be absent. */
export interface InstallFailure {
  code: InstallFailureCode;
  stage: string;
  setupPhase?: string;
  elapsedSeconds?: number;
  /** Basename only. */
  program?: string;
  programLocation?: 'runtime' | 'bundled' | 'custom' | 'other';
  errorCode?: string;
  exitCode?: number;
  signal?: string;
  smartAppControl?: SmartAppControlState;
  /** Basenames from recent Windows CodeIntegrity block events. */
  blockedFiles?: string[];
  signature?: string;
  antivirus?: string[];
  quarantined?: boolean;
  noexecMount?: boolean;
  downloadHost?: string;
  /** Host of the request that failed; absent when only the progress source is known. */
  failedDownloadHost?: string;
  downloadedBytes?: number;
  stalledSeconds?: number;
  proxyConfigured?: boolean;
  region?: string;
  diskFreeGb?: number;
  pathFlags?: string[];
  /** Windows Error Reporting's faulting module for a native crash: basename only. */
  faultingModule?: string;
  faultingModuleVersion?: string;
  /** Offset of the fault inside that module, e.g. `0x1e3f4`. */
  faultOffset?: string;
}

export interface FailureEvidence {
  stage?: string;
  message?: string;
  setupIssue?: string;
  exitCode?: number | null;
  signal?: number | string | null;
  logLines?: readonly string[];
  stalled?: boolean;
  smartAppControl?: SmartAppControlState;
  blockedFiles?: readonly string[];
  quarantined?: boolean;
  noexecMount?: boolean;
}

/** Cloud-sync clients whose placeholders / locks break a Python environment. */
const SYNCED_FOLDER =
  /(^|[\\/])(onedrive(\s+-\s+[^\\/]+)?|dropbox|icloud\s*drive|google\s*drive|nextcloud)([\\/]|$)/i;

/** True when the text names a path inside a cloud-synced folder. */
export function inSyncedFolder(text: string): boolean {
  return SYNCED_FOLDER.test(text);
}

const SPAWN_REFUSED = /\bspawn\s+(UNKNOWN|EPERM|EACCES)\b/;
const COULD_NOT_START = /\bCould not start\b.*\b(UNKNOWN|EPERM|EACCES)\b/s;
const LOAD_REFUSED = /Windows refused to load one of the engine's files/;

/** The OS refused to run the engine, as opposed to the engine running and failing. */
export function launchRefused(message: string | undefined): boolean {
  return Boolean(message && (SPAWN_REFUSED.test(message) || COULD_NOT_START.test(message)));
}

/** The program named by `spawnFailureMessage`, if the message came from there. */
export function refusedProgram(message: string | undefined): string | undefined {
  return message ? /\bCould not start (.+?): spawn\b/s.exec(message)?.[1] : undefined;
}

const SETUP_ISSUE_CODES: Record<string, InstallFailureCode> = {
  certificate: 'CERTIFICATE_UNTRUSTED',
  space: 'DISK_FULL',
  access: 'RUNTIME_FOLDER_DENIED',
  files_locked: 'RUNTIME_FILES_LOCKED',
  missing_system_library: 'SYSTEM_LIBRARY_PROBLEM',
  outdated_system_library: 'SYSTEM_LIBRARY_PROBLEM',
  torch_dll_init_failed: 'SYSTEM_LIBRARY_PROBLEM',
  unsupported_platform: 'UNSUPPORTED_PLATFORM',
  wrong_architecture: 'UNSUPPORTED_PLATFORM',
};

const DOWNLOAD_INTERRUPTED =
  /peer closed connection|close_notify|error decoding response body|error sending request|failed to download|failed to fetch|connection (?:reset|closed|refused|timed out)|operation timed out|network (?:is )?unreachable|dns error/i;

const TORCH_DLL_INIT = /WinError 1114[^\r\n]*\btorch[\\/]+lib[\\/]+\w+\.dll/i;

/** STATUS_DLL_NOT_FOUND from the interpreter: it ran before any package was involved (#4835). */
const PYTHON_DLL_MISSING = /\bpython(?:\.exe)?\b[^\r\n]*\b0xc0000135\b/i;

const ILLEGAL_INSTRUCTION = 0xc000001d;
const ACCESS_VIOLATION = 0xc0000005;
const IN_PAGE_ERROR = 0xc0000006;

function nativeCode(evidence: FailureEvidence, message: string): InstallFailureCode | null {
  const exitText = /exit code (-?\d+)/.exec(message)?.[1];
  const signalText = /signal (SIG[A-Z]+)/.exec(message)?.[1];
  const exitCode = evidence.exitCode ?? (exitText ? Number(exitText) : null);
  const signal = evidence.signal ?? signalText ?? null;
  if (!isNativeFaultExit({ exitCode, signal })) return null;
  const nt = normalizeExitCode(exitCode);
  const posix = normalizeSignal(signal);
  if (nt === ILLEGAL_INSTRUCTION || posix === 4) return 'NATIVE_ILLEGAL_INSTRUCTION';
  if (nt === ACCESS_VIOLATION || posix === 11) return 'NATIVE_ACCESS_VIOLATION';
  if (nt === IN_PAGE_ERROR) return 'NATIVE_IN_PAGE_ERROR';
  return 'NATIVE_CRASH';
}

const DATA_FOLDER_BUSY =
  /\bDataDirectoryBusy: Another VoiceStudio backend is already using (.+?)\. Quit VoiceStudio/;
const DATA_FOLDER_BUSY_MESSAGE = 'An earlier VoiceStudio engine is still running and is using';

/** The data folder another engine still holds, when that is why this one could not start (#5087). */
export function busyDataFolder(lines: readonly string[]): string | undefined {
  for (const line of lines.slice(-60)) {
    const folder = DATA_FOLDER_BUSY.exec(line)?.[1];
    if (folder) return folder;
  }
  return undefined;
}

/** The fact, for the log and reports; the failure screen says what to do in the user's language. */
export function busyDataFolderMessage(folder: string): string {
  return `${DATA_FOLDER_BUSY_MESSAGE} ${folder}.`;
}

/** What is wrong with the drive or folder that holds the user's data. */
export type DataStorageProblem =
  | 'disk_full'
  | 'other_disk_full'
  | 'folder_denied'
  | 'database_damaged';

const DATA_STORAGE_MESSAGE: Record<DataStorageProblem, string> = {
  disk_full: 'The engine could not start because the disk is full',
  // Such as a model folder the user keeps on another drive.
  other_disk_full: 'The engine could not start because the disk of another folder is full',
  folder_denied: 'The engine could not start because it cannot write to its data folder',
  database_damaged: 'The engine could not start because its database is damaged',
};

const DISK_IS_FULL = /\[(?:Errno 28|Errno 122|WinError 112|WinError 39)\]|database or disk is full/;
const DATABASE_IS_DAMAGED = /file is not a database|database disk image is malformed/;
const DATABASE_READ_ONLY = /attempt to write a readonly database/;
const WRITE_DENIED = /\[(?:Errno (?:1|13|30)|WinError (?:5|19))\]/;
const REFUSED_PATH = /\[(?:Errno|WinError) \d+\][^\r\n]*?: (['"])(.+?)\1/;

/** A path as Python's `repr` and this shell both write it, for comparison only. */
function comparablePath(path: string): string {
  const plain = path.replace(/[\\/]+/g, '/').replace(/\/$/, '');
  // Only Windows writes backslashes, and only there is `Data` surely the same as `data`.
  return path.includes('\\') ? plain.toLowerCase() : plain;
}

/**
 * The exception that ended a start, from the three places it can be printed: the
 * startup verdict, the exit note, or the line before uvicorn gives up. A handled
 * error logged earlier is not the cause.
 */
function startupException(lines: readonly string[]): string | undefined {
  const verdict = backendStartupFailure(lines);
  if (verdict) return verdict.reason;
  const exception = /^[\w.]+(?:Error|Exception): .+/;
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index]!.trim();
    const uncaught = /uncaught exception ends the main thread: (.+)/.exec(line)?.[1];
    if (uncaught) return uncaught;
    if (/\bApplication startup failed\b/.test(line))
      return lines
        .slice(0, index)
        .reverse()
        .find((earlier) => exception.test(earlier.trim()))
        ?.trim();
  }
  return undefined;
}

/** Why an engine that never started could not use its data folder, if that is what stopped it. */
export function dataStorageMessage(
  lines: readonly string[],
  /** The absolute folder, and the relative one the engine was given, if it was. */
  ...dataDirs: string[]
): string | undefined {
  const reason = startupException(lines);
  if (!reason) return undefined;
  // A file elsewhere, such as in the engine's own folder, has another fix.
  const path = REFUSED_PATH.exec(reason)?.[2];
  const within = (inner: string, outer: string) =>
    `${comparablePath(inner)}/`.startsWith(`${comparablePath(outer)}/`);
  // A missing parent, such as an unplugged drive, is refused before the folder itself.
  const inDataDir = path
    ? dataDirs.some((dir) => within(path, dir) || within(dir, path))
    : undefined;
  let problem: DataStorageProblem | undefined;
  if (DISK_IS_FULL.test(reason)) problem = inDataDir === false ? 'other_disk_full' : 'disk_full';
  else if (DATABASE_IS_DAMAGED.test(reason)) problem = 'database_damaged';
  else if (DATABASE_READ_ONLY.test(reason) || (WRITE_DENIED.test(reason) && inDataDir))
    problem = 'folder_denied';
  return problem && `${DATA_STORAGE_MESSAGE[problem]}: ${reason.slice(0, 300)}`;
}

/** The problem a `dataStorageMessage` names; the failure screen explains it in the app language. */
export function dataStorageProblem(message: string | undefined): DataStorageProblem | undefined {
  return (Object.keys(DATA_STORAGE_MESSAGE) as DataStorageProblem[]).find((problem) =>
    message?.startsWith(`${DATA_STORAGE_MESSAGE[problem]}:`),
  );
}

const DATA_STORAGE_CODES: Record<DataStorageProblem, InstallFailureCode> = {
  disk_full: 'DISK_FULL',
  other_disk_full: 'DISK_FULL',
  folder_denied: 'RUNTIME_FOLDER_DENIED',
  database_damaged: 'BACKEND_STARTUP_FAILED',
};

/** The most specific code the evidence supports, or `UNCLASSIFIED`. */
export function classifyInstallFailure(evidence: FailureEvidence): InstallFailureCode {
  // Quoted log lines are evidence, not the cause (#3724).
  const message = withoutBackendLogEvidence(evidence.message ?? '');
  const lines = evidence.logLines ?? [];
  if (evidence.stage === 'port_in_use') return 'PORT_IN_USE';
  const storage = dataStorageProblem(evidence.message);
  if (storage) return DATA_STORAGE_CODES[storage];
  const issue = evidence.setupIssue ? SETUP_ISSUE_CODES[evidence.setupIssue] : undefined;
  if (issue) return issue;

  // A refused DLL is named by the main process, or quoted by Python in the log.
  const block = windowsLoadBlock(lines);
  if (block === 'antivirus' || (LOAD_REFUSED.test(message) && /Your antivirus/.test(message)))
    return 'ANTIVIRUS_BLOCKED';
  if (block || LOAD_REFUSED.test(message)) return 'WINDOWS_APP_CONTROL_BLOCKED';
  // uv could not write a file an antivirus had taken for a virus.
  if (/contains a virus|\(os error 225\)/i.test(message)) return 'ANTIVIRUS_BLOCKED';

  if (launchRefused(message)) {
    if (
      /Smart App Control/.test(message) ||
      evidence.smartAppControl === 'on' ||
      evidence.blockedFiles?.length
    )
      return 'WINDOWS_APP_CONTROL_BLOCKED';
    if (evidence.quarantined) return 'GATEKEEPER_QUARANTINE';
    if (evidence.noexecMount) return 'EXEC_NOEXEC_MOUNT';
    return 'EXEC_REFUSED';
  }

  if (message.startsWith(DATA_FOLDER_BUSY_MESSAGE) || DATA_FOLDER_BUSY.test(message))
    return 'RUNTIME_FILES_LOCKED';
  if (inSyncedFolder(message)) return 'RUNTIME_IN_SYNCED_FOLDER';
  const native = nativeCode(evidence, message);
  if (native) return native;

  // torch could not initialise c10.dll: the Visual C++ runtime, not the wheels (#4230).
  if (
    PYTHON_DLL_MISSING.test(message) ||
    lines.some((line) => PYTHON_DLL_MISSING.test(line)) ||
    TORCH_DLL_INIT.test(message) ||
    lines.some((line) => TORCH_DLL_INIT.test(line)) ||
    /Windows could not initialise PyTorch's c10\.dll/.test(message)
  )
    return 'SYSTEM_LIBRARY_PROBLEM';

  if (/Python environment\b.*\b(is missing|is incomplete|missing or incomplete)\b/is.test(message))
    return /setup:api/.test(message) ? 'SOURCE_ENV_INCOMPLETE' : 'BROKEN_VENV';
  if (/\bENOSPC\b|no space left on device/i.test(message)) return 'DISK_FULL';
  if (/\b(EPERM|EACCES|permission denied|access is denied)\b/i.test(message))
    return 'RUNTIME_FOLDER_DENIED';

  if (/did not answer on port \d+ within \d+ s/.test(message))
    return /printed no output/.test(message) ? 'STARTUP_TIMEOUT_SILENT' : 'STARTUP_TIMEOUT_OUTPUT';
  if (/\bBackend failed to start during\b|FATAL: backend startup/.test(message))
    return 'BACKEND_STARTUP_FAILED';
  if (/\bROCm\b.*\b(not configured|not installed|missing)\b/i.test(message))
    return 'ROCM_NOT_CONFIGURED';

  // Setup only: a dropped connection in a running engine's log is not an install failure.
  if (evidence.stage === 'setup_required' || evidence.stage === 'installing') {
    if (evidence.stalled) return 'RUNTIME_DOWNLOAD_STALLED';
    if (
      DOWNLOAD_INTERRUPTED.test(message) ||
      DOWNLOAD_INTERRUPTED.test(lines.slice(-20).join('\n'))
    )
      return 'RUNTIME_DOWNLOAD_INTERRUPTED';
  }
  return 'UNCLASSIFIED';
}

/** The one named reason a local engine start failed. */
export type BackendCause =
  | 'smart_app_control'
  | 'app_control_policy'
  | 'antivirus'
  | 'spawn_blocked'
  | 'gatekeeper'
  | 'noexec'
  | 'download'
  | 'native_crash'
  | 'disk_read'
  | 'external_kill'
  | 'illegal_instruction'
  | 'missing_env'
  | 'permission'
  | 'synced_folder'
  | 'slow_start';

export type BackendHintKey =
  | 'backend.hint_spawn_blocked'
  | 'backend.hint_smart_app_control'
  | 'backend.hint_smart_app_control_local'
  | 'backend.hint_app_control_policy'
  | 'backend.hint_antivirus'
  | 'backend.hint_gatekeeper'
  | 'backend.hint_noexec'
  | 'backend.hint_download'
  | 'backend.hint_illegal_instruction'
  | 'backend.hint_in_page_error'
  | 'backend.hint_gpu_driver_fault'
  | 'backend.hint_external_kill'
  | 'backend.hint_slow_start'
  | 'backend.hint_synced_folder';

export interface FailureGuidance {
  cause: BackendCause | null;
  hints: BackendHintKey[];
}

const NO_GUIDANCE: FailureGuidance = { cause: null, hints: [] };

/**
 * What the failure screen says for each code. `null` causes keep the screen's
 * existing text: those codes already have their own wording (setup issues,
 * port conflicts) or have no single fix to name, and still get a docs link.
 */
export const FAILURE_GUIDANCE: Record<InstallFailureCode, FailureGuidance> = {
  WINDOWS_APP_CONTROL_BLOCKED: {
    cause: 'app_control_policy',
    hints: ['backend.hint_app_control_policy'],
  },
  ANTIVIRUS_BLOCKED: { cause: 'antivirus', hints: ['backend.hint_antivirus'] },
  // The setup issue's own text says what to do.
  CERTIFICATE_UNTRUSTED: NO_GUIDANCE,
  EXEC_REFUSED: { cause: 'spawn_blocked', hints: ['backend.hint_spawn_blocked'] },
  GATEKEEPER_QUARANTINE: { cause: 'gatekeeper', hints: ['backend.hint_gatekeeper'] },
  EXEC_NOEXEC_MOUNT: { cause: 'noexec', hints: ['backend.hint_noexec'] },
  RUNTIME_DOWNLOAD_STALLED: { cause: 'download', hints: ['backend.hint_download'] },
  RUNTIME_DOWNLOAD_INTERRUPTED: { cause: 'download', hints: ['backend.hint_download'] },
  DISK_FULL: NO_GUIDANCE,
  RUNTIME_FOLDER_DENIED: { cause: 'permission', hints: [] },
  RUNTIME_FILES_LOCKED: NO_GUIDANCE,
  RUNTIME_IN_SYNCED_FOLDER: { cause: 'synced_folder', hints: ['backend.hint_synced_folder'] },
  SYSTEM_LIBRARY_PROBLEM: NO_GUIDANCE,
  UNSUPPORTED_PLATFORM: NO_GUIDANCE,
  SOURCE_ENV_INCOMPLETE: { cause: 'missing_env', hints: [] },
  BROKEN_VENV: { cause: 'missing_env', hints: [] },
  NATIVE_ACCESS_VIOLATION: { cause: 'native_crash', hints: [] },
  NATIVE_ILLEGAL_INSTRUCTION: {
    cause: 'illegal_instruction',
    hints: ['backend.hint_illegal_instruction'],
  },
  NATIVE_IN_PAGE_ERROR: { cause: 'disk_read', hints: ['backend.hint_in_page_error'] },
  NATIVE_CRASH: { cause: 'native_crash', hints: [] },
  STARTUP_TIMEOUT_SILENT: { cause: 'slow_start', hints: ['backend.hint_slow_start'] },
  STARTUP_TIMEOUT_OUTPUT: { cause: 'slow_start', hints: ['backend.hint_slow_start'] },
  BACKEND_STARTUP_FAILED: NO_GUIDANCE,
  PORT_IN_USE: NO_GUIDANCE,
  ROCM_NOT_CONFIGURED: NO_GUIDANCE,
  UNCLASSIFIED: NO_GUIDANCE,
};

/**
 * Graphics driver and GPU runtime libraries (NVIDIA, Intel, AMD), by the names
 * their vendors ship. A native crash whose faulting module is one of these is a
 * driver or GPU-library fault, which a driver update or CPU mode avoids. CPU
 * runtimes that share a vendor prefix (Intel MKL `mkl_*`, OpenMP `libiomp5md`,
 * oneAPI `ur_loader`) are deliberately not here: their crash is not a driver's.
 */
const GPU_DRIVER_MODULE = new RegExp(
  '^(?:' +
    [
      // NVIDIA driver and CUDA libraries.
      'nvcuda\\w*',
      'nvoglv\\w*',
      'nvwgf2um\\w*',
      'nvd3dum\\w*',
      'nvrtc\\w*',
      'nvjitlink\\w*',
      'cudart\\w*',
      'cublas\\w*',
      'cudnn\\w*',
      'cufft\\w*',
      'curand\\w*',
      'cusolver\\w*',
      'cusparse\\w*',
      // Intel graphics driver, compiler and Level Zero GPU runtime.
      'igc\\d*',
      'igd\\w*',
      'ze_loader',
      'ze_intel_gpu\\w*',
      'ur_adapter_level_zero\\w*',
      // AMD driver and HIP/ROCm libraries.
      'amdhip\\w*',
      'amd_comgr\\w*',
      'amdxc\\w*',
      'atio\\w*',
      'atiu\\w*',
      'aticfx\\w*',
      'hiprt\\w*',
      'rocblas\\w*',
      'miopen\\w*',
    ].join('|') +
    ')\\.dll$',
  'i',
);

/** True when Windows Error Reporting named a graphics driver or GPU library. */
export function isGpuDriverModule(module: string | undefined): boolean {
  return Boolean(module && GPU_DRIVER_MODULE.test(module));
}

function exitCodeInMessage(message: string | undefined): number | null {
  const text = message ? /exit code (-?\d+)/.exec(message)?.[1] : undefined;
  return text ? Number(text) : null;
}

/**
 * Guidance for one failure. An application control block is Smart App Control
 * only when that is known: a work PC's WDAC or AppLocker policy must not be told
 * to turn off a setting it may not even have.
 */
export function failureGuidance(
  code: InstallFailureCode,
  {
    message,
    smartAppControl,
    exitCode,
    logLines,
    faultingModule,
  }: {
    message?: string;
    smartAppControl?: SmartAppControlState;
    exitCode?: number | null;
    logLines?: readonly string[];
    faultingModule?: string;
  } = {},
): FailureGuidance {
  // The screen's own text says what to do; moving the engine folder would not help.
  if (dataStorageProblem(message)) return NO_GUIDANCE;
  const base = FAILURE_GUIDANCE[code];
  let guidance = base;
  if (base.cause === 'native_crash' || base.cause === 'illegal_instruction') {
    // The module Windows blamed decides the fix: a driver fault is not a CPU gap.
    if (isGpuDriverModule(faultingModule))
      guidance = { cause: 'native_crash', hints: ['backend.hint_gpu_driver_fault'] };
  }
  // Exit 0xFFFFFFFF / -1: ended from outside the app. Only claimed when no more
  // specific cause was named and the output shows no traceback or fault dump.
  if (
    base.cause === null &&
    isExternalKillExit(exitCode ?? exitCodeInMessage(message)) &&
    !hasFaultEvidence(message) &&
    !hasFaultEvidence(logLines)
  )
    guidance = { cause: 'external_kill', hints: ['backend.hint_external_kill'] };
  if (message) message = withoutBackendLogEvidence(message);
  if (
    code === 'WINDOWS_APP_CONTROL_BLOCKED' &&
    (smartAppControl === 'on' || /Smart App Control/.test(message ?? ''))
  ) {
    guidance = {
      cause: 'smart_app_control',
      hints: ['backend.hint_smart_app_control', 'backend.hint_smart_app_control_local'],
    };
  }
  if (message && inSyncedFolder(message) && !guidance.hints.includes('backend.hint_synced_folder'))
    return { ...guidance, hints: [...guidance.hints, 'backend.hint_synced_folder'] };
  return guidance;
}

/** Docs anchor of a code's section in docs/install/troubleshooting.md. */
export function failureDocsAnchor(code: InstallFailureCode): string {
  return code.toLowerCase();
}

/** Encoded budget for the facts block; the report's 7000 limit leaves the rest to logs. */
export const MAX_ENCODED_FACTS = 1500;

export function failureMarker(code: InstallFailureCode): string {
  return `<!-- vs-failure:${code}:1 -->`;
}

/** Facts for an issue body, most useful first, cut to fit before logs are. */
export function formatFailureFacts(failure: InstallFailure): string[] {
  const line = (label: string, value: unknown): string[] => {
    if (value === undefined || value === null || value === '') return [];
    if (Array.isArray(value) && value.length === 0) return [];
    return [`- ${label}: ${Array.isArray(value) ? value.join(', ') : String(value)}`];
  };
  const download = [
    failure.downloadHost,
    failure.downloadedBytes === undefined
      ? undefined
      : `${Math.round(failure.downloadedBytes / 1024 ** 2)} MB received`,
    failure.stalledSeconds === undefined
      ? undefined
      : `no progress for ${failure.stalledSeconds} s`,
  ]
    .filter(Boolean)
    .join(', ');
  const facts = [
    ...line('Code', failure.code),
    ...line('Stage', [failure.stage, failure.setupPhase].filter(Boolean).join(' / ')),
    ...line(
      'Program',
      failure.program &&
        `${failure.program}${failure.programLocation ? ` (${failure.programLocation})` : ''}`,
    ),
    ...line('Error', failure.errorCode),
    ...line('Exit code', failure.exitCode),
    ...line('Signal', failure.signal),
    ...line(
      'Faulting module',
      failure.faultingModule &&
        [
          failure.faultingModule,
          failure.faultingModuleVersion,
          failure.faultOffset && `at ${failure.faultOffset}`,
        ]
          .filter(Boolean)
          .join(' '),
    ),
    ...line('Smart App Control', failure.smartAppControl),
    ...line('Blocked by Windows', failure.blockedFiles),
    ...line('Signature', failure.signature),
    ...line('Antivirus', failure.antivirus),
    ...line('Quarantined', failure.quarantined),
    ...line('noexec mount', failure.noexecMount),
    ...line('Download', download),
    ...line('Proxy set', failure.proxyConfigured),
    ...line('Region', failure.region),
    ...line('Free disk (GB)', failure.diskFreeGb),
    ...line('Path flags', failure.pathFlags),
    ...line('Elapsed (s)', failure.elapsedSeconds),
  ];
  const section = (lines: string[]) => [
    failureMarker(failure.code),
    '## Install failure',
    '',
    ...lines,
    '',
  ];
  while (
    facts.length > 1 &&
    encodeURIComponent(section(facts).join('\n')).length > MAX_ENCODED_FACTS
  )
    facts.pop();
  return section(facts);
}

/** `spawn UNKNOWN` quoted 40 times says less than quoting it once with a count. */
export function collapseRepeatedLines(lines: readonly string[]): string[] {
  const output: string[] = [];
  let count = 0;
  const flush = () => {
    if (count > 1) output[output.length - 1] += ` (×${count})`;
  };
  for (const line of lines) {
    if (count > 0 && output[output.length - 1] === line) {
      count += 1;
      continue;
    }
    flush();
    output.push(line);
    count = 1;
  }
  flush();
  return output;
}
