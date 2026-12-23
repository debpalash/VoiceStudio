import { registerSiteBrowser } from './site-browser';
import { portableFilename } from './portable-filename';
import { saveFiltersFor } from './save-filters';
import { resolveBackendDownloadUrl } from './backend-download';
import {
  assertMediaTool,
  authorizeMediaTool,
  authorizeModelsDirectory,
  authorizeModelsDirectoryReadOnly,
} from './media-authorization';
import {
  assertTrustedMainFrame as trustedIpcMainFrame,
  assertTrustedTopLevel as trustedTopLevel,
  trustedOwner,
} from './trusted-ipc';
import { replaceFile } from './replace-file';
import { encodeDownloadFailure, MAX_FAILURE_BODY_CHARS } from '../shared/download-failure';
import { homedir, tmpdir } from 'node:os';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { randomUUID } from 'node:crypto';
import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  net,
  shell,
  systemPreferences,
  type IpcMainInvokeEvent,
} from 'electron';
import type { BackendSupervisor } from './backend';
import { extractWordScript } from './script-import';
import type {
  BackendStatus,
  NativePermissions,
  NativePermissionStatus,
  SaveAudioRequest,
  SaveAudioResult,
  SaveDataRequest,
} from '../preload/index.d';
import {
  DISK_RESET_SCOPES,
  purgeResetScopes,
  scanResetScopes,
  type ResetRoots,
} from './reset-data';
import { assertOutsideAppFolder } from './app-folder';
import { inspectDataRelocation, relocateDataDirectory } from './data-relocation';
import { createUninstallPlan, scanUninstallTargets, type UninstallRoots } from './uninstall-data';
import { scheduleUninstallCleanup } from './uninstall-cleanup';
import { sendToLiveWindow } from './window-safety';
import {
  retainSecurityScopedDirectory,
  securityScopedDialogOptions,
  withSecurityScopedBookmark,
} from './security-scoped-files';
import {
  clearPythonRuntimeSelection,
  loadPythonRuntimeSelection,
  savePythonRuntimeSelection,
  validatePythonRuntime,
  sanitizedPythonEnvironment,
} from './runtime-python-selection';
import { backendRoot } from './backend';
import { discoverPythonRuntimes, type PythonDiscoveryResult } from './python-runtime-discovery';
import { createOpaqueToken, type PythonRepairPlan } from './runtime-python-selection';
import { runRuntimeProbe } from './runtime-probe';
import {
  armSystemAudio,
  currentSystemAudioSupport,
  isSystemAudioEnabled,
  saveSystemAudioEnabled,
  setSystemAudioEnabled,
} from './system-audio';

const PYTHON_REPAIR_DIALOG_FALLBACK = {
  title: 'Install Python dependencies',
  message: 'Install these packages into the selected Python environment?',
  install: 'Install',
  cancel: 'Cancel',
} as const;

/** Translated native-dialog labels from the renderer, English when absent or malformed. */
export function pythonRepairDialogLabels(raw: unknown): Record<keyof typeof PYTHON_REPAIR_DIALOG_FALLBACK, string> {
  const input = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  const pick = (key: keyof typeof PYTHON_REPAIR_DIALOG_FALLBACK) => {
    const value = input[key];
    return typeof value === 'string' && value.trim() && value.length <= 300
      ? value
      : PYTHON_REPAIR_DIALOG_FALLBACK[key];
  };
  return { title: pick('title'), message: pick('message'), install: pick('install'), cancel: pick('cancel') };
}

export const CHANNELS = {
  permissionsGetState: 'permissions:getState',
  permissionsOpenSettings: 'permissions:openSettings',
  recordingSystemAudioSupport: 'recording:systemAudioSupport',
  recordingArmSystemAudio: 'recording:armSystemAudio',
  recordingGetSystemAudioEnabled: 'recording:getSystemAudioEnabled',
  recordingSetSystemAudioEnabled: 'recording:setSystemAudioEnabled',
  filesAuthorizeMediaTool: 'files:authorizeMediaTool',
  filesAuthorizeModelsDirectory: 'files:authorizeModelsDirectory',
  filesChooseEngineModelDirectory: 'files:chooseEngineModelDirectory',
  filesExtractScript: 'files:extractScript',
  backendGetStatus: 'backend:getStatus',
  backendAcknowledgeCrash: 'backend:acknowledgeCrash',
  backendRestart: 'backend:restart',
  backendRestartOnCpu: 'backend:restartOnCpu',
  backendSetupRuntime: 'backend:setupRuntime',
  backendCleanSetupRuntime: 'backend:cleanSetupRuntime',
  backendSetupRuntimeOnCpu: 'backend:setupRuntimeOnCpu',
  backendUseDetectedBuild: 'backend:useDetectedBuild',
  backendSetRuntimeRegion: 'backend:setRuntimeRegion',
  backendChooseRuntimeLocation: 'backend:chooseRuntimeLocation',
  backendUseDefaultRuntimeLocation: 'backend:useDefaultRuntimeLocation',
  backendGetPythonRuntime: 'backend:getPythonRuntime',
  backendChoosePythonRuntime: 'backend:choosePythonRuntime',
  backendUseManagedPython: 'backend:useManagedPython',
  backendDiscoverPythonRuntimes: 'backend:discoverPythonRuntimes',
  backendUseDiscoveredPythonRuntime: 'backend:useDiscoveredPythonRuntime',
  backendConfirmPythonRuntime: 'backend:confirmPythonRuntime',
  backendPlanPythonRepair: 'backend:planPythonRepair',
  backendInstallPythonRepair: 'backend:installPythonRepair',
  backendPythonRepairProgress: 'backend:pythonRepairProgress',
  backendGetConnection: 'backend:getConnection',
  backendHostSnapshot: 'backend:hostSnapshot',
  backendSetupDiagnostics: 'backend:setupDiagnostics',
  backendCheckSetupConnection: 'backend:checkSetupConnection',
  backendTestRemote: 'backend:testRemote',
  backendUseRemote: 'backend:useRemote',
  backendUseLocal: 'backend:useLocal',
  backendWebsocketUrl: 'backend:websocketUrl',
  backendStatus: 'backend:status',
  maintenanceScanReset: 'maintenance:scanReset',
  maintenancePurgeReset: 'maintenance:purgeReset',
  maintenanceChooseDataDirectory: 'maintenance:chooseDataDirectory',
  maintenanceRelocateDataDirectory: 'maintenance:relocateDataDirectory',
  maintenanceRelocationProgress: 'maintenance:relocationProgress',
  maintenanceScanUninstall: 'maintenance:scanUninstall',
  maintenancePurgeUninstall: 'maintenance:purgeUninstall',
  filesSaveAudio: 'files:saveAudio',
  filesSaveData: 'files:saveData',
  filesRevealPath: 'files:revealPath',
  filesOpenExternal: 'files:openExternal',
  windowMinimize: 'window:minimize',
  windowToggleMaximize: 'window:toggleMaximize',
  windowClose: 'window:close',
  windowIsMaximized: 'window:isMaximized',
  windowMaximized: 'window:maximized',
} as const;

function microphonePermission(): NativePermissionStatus {
  if (process.platform === 'linux') return 'unknown';
  const status = systemPreferences.getMediaAccessStatus('microphone');
  if (status === 'granted' || status === 'denied') return status;
  if (status === 'not-determined') return 'prompt';
  return 'unknown';
}

function nativePermissions(): NativePermissions {
  return {
    platform: process.platform,
    microphone: microphonePermission(),
    ...(process.platform === 'darwin'
      ? {
          accessibility: systemPreferences.isTrustedAccessibilityClient(false)
            ? ('granted' as const)
            : ('denied' as const),
        }
      : {}),
  };
}

async function openPermissionSettings(kind: unknown): Promise<boolean> {
  if (kind !== 'microphone' && kind !== 'accessibility') {
    throw new Error('Invalid permission settings request');
  }
  let target = '';
  if (process.platform === 'darwin') {
    target = `x-apple.systempreferences:com.apple.preference.security?Privacy_${
      kind === 'microphone' ? 'Microphone' : 'Accessibility'
    }`;
  } else if (process.platform === 'win32' && kind === 'microphone') {
    target = 'ms-settings:privacy-microphone';
  }
  if (!target) return false;
  await shell.openExternal(target);
  return true;
}

const RELOCATION_SELECTION_TTL_MS = 10 * 60 * 1000;

// Web and mail only. A `file:` URL, and an absolute path handed to
// `shell.openPath`, both launch a local file through its OS association — the
// renderer has `files:revealPath` for showing a saved file, and nothing in the
// app needs openExternal to run a local path. Keeping the two local forms out
// means a hostile or compromised backend reply (a notification's `action`,
// a gallery item's link) cannot become local code execution on a click.
const OPEN_EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);

function windowFor(event: IpcMainInvokeEvent | Electron.IpcMainEvent): BrowserWindow | null {
  return BrowserWindow.fromWebContents(event.sender);
}

function broadcast(channel: string, payload: unknown): void {
  for (const win of BrowserWindow.getAllWindows()) {
    sendToLiveWindow(win, channel, payload);
  }
}

function assertString(value: unknown, what: string): string {
  if (typeof value !== 'string' || value.length === 0) throw new Error(`Invalid ${what}`);
  return value;
}

function assertSaveAudioRequest(value: unknown): SaveAudioRequest {
  if (typeof value !== 'object' || value === null) throw new Error('Invalid save request');
  const req = value as Partial<SaveAudioRequest>;
  if (req.method !== undefined && req.method !== 'GET' && req.method !== 'POST') {
    throw new Error('Invalid download method');
  }
  return {
    url: assertString(req.url, 'audio url'),
    suggestedName: portableFilename(assertString(req.suggestedName, 'file name')),
    method: req.method,
  };
}

function assertSaveDataRequest(value: unknown): SaveDataRequest {
  if (typeof value !== 'object' || value === null) throw new Error('Invalid save request');
  const req = value as Partial<SaveDataRequest>;
  if (!(req.data instanceof Uint8Array)) throw new Error('Invalid file data');
  return {
    data: req.data,
    suggestedName: portableFilename(assertString(req.suggestedName, 'file name')),
  };
}

export function assertTrustedMainFrame(
  event: IpcMainInvokeEvent,
  owner: BrowserWindow | null,
  message?: string,
): asserts owner is BrowserWindow {
  // One implementation lives in trusted-ipc.ts; the name stays exported for the
  // callers that already import it from here.
  trustedIpcMainFrame(event, owner, message);
}

/** Read-only connection metadata is also needed by trusted utility windows. */
function assertTrustedTopLevelFrame(event: IpcMainInvokeEvent): void {
  trustedTopLevel(event);
}

function remoteInput(raw: unknown): { url: string; apiKey: string } {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw))
    throw new Error('Invalid remote backend request');
  const input = raw as { url?: unknown; apiKey?: unknown };
  if (
    typeof input.url !== 'string' ||
    input.url.length > 2048 ||
    typeof input.apiKey !== 'string' ||
    input.apiKey.length > 8192
  ) {
    throw new Error('Invalid remote backend request');
  }
  return { url: input.url, apiKey: input.apiKey };
}

async function backendDataDirectory(supervisor: BackendSupervisor): Promise<string> {
  const response = await fetch(`${supervisor.baseUrl}/system/info`, {
    headers: supervisor.requestHeaders(),
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw new Error('Backend unavailable');
  const info = (await response.json()) as {
    app_version?: unknown;
    data_dir?: unknown;
  };
  if (
    typeof info.app_version !== 'string' ||
    typeof info.data_dir !== 'string' ||
    !isAbsolute(info.data_dir)
  ) {
    throw new Error('Backend did not advertise its data directory');
  }
  return info.data_dir;
}

function samePath(left: string, right: string): boolean {
  const a = resolve(left);
  const b = resolve(right);
  return process.platform === 'win32'
    ? a.toLocaleLowerCase('en-US') === b.toLocaleLowerCase('en-US')
    : a === b;
}

async function waitForBackendDataDirectory(
  supervisor: BackendSupervisor,
  expected: string,
  timeoutMs = 30_000,
): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      if (samePath(await backendDataDirectory(supervisor), expected)) return true;
    } catch {
      // Startup probes fail until the backend binds; keep waiting within the deadline.
    }
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
  return false;
}

async function resetRoots(supervisor: BackendSupervisor): Promise<ResetRoots> {
  if (supervisor.connection.remote)
    throw new Error('Reset is available for the local backend only');
  const headers = supervisor.requestHeaders();
  const [infoResponse, modelsResponse] = await Promise.all([
    fetch(`${supervisor.baseUrl}/system/info`, {
      headers,
      signal: AbortSignal.timeout(5000),
    }),
    fetch(`${supervisor.baseUrl}/api/settings/storage/models-dir`, {
      headers,
      signal: AbortSignal.timeout(5000),
    }),
  ]);
  if (!infoResponse.ok || !modelsResponse.ok)
    throw new Error('Backend storage state is unavailable');
  const info = (await infoResponse.json()) as {
    app_version?: unknown;
    data_dir?: unknown;
    crash_log_path?: unknown;
  };
  const models = (await modelsResponse.json()) as {
    configured?: unknown;
    effective?: unknown;
    default?: unknown;
  };
  const data = info.data_dir;
  const modelPath = models.configured || models.effective || models.default;
  if (
    typeof info.app_version !== 'string' ||
    typeof data !== 'string' ||
    !isAbsolute(data) ||
    typeof modelPath !== 'string' ||
    !isAbsolute(modelPath)
  ) {
    throw new Error('Backend returned invalid storage paths');
  }
  const crash = info.crash_log_path;
  return {
    data,
    models: modelPath,
    logs: typeof crash === 'string' && isAbsolute(crash) ? dirname(crash) : null,
    temp: tmpdir(),
  };
}

async function uninstallRoots(supervisor: BackendSupervisor): Promise<UninstallRoots> {
  const roots = await resetRoots(supervisor);
  return {
    data: roots.data,
    environment: app.getPath('userData'),
    runtimeEnvironment: supervisor.ownedRuntimeEntries,
    logs: app.getPath('logs'),
    userEnvironment: join(homedir(), '.config', 'omnivoice'),
    models: roots.models,
  };
}

/** The failed response's status and body, encoded so the renderer can show
 *  the backend's own `detail` instead of a bare status code (#2616). */
async function downloadFailureMessage(res: Response): Promise<string> {
  let body = '';
  try {
    body = (await res.text()).slice(0, MAX_FAILURE_BODY_CHARS);
  } catch {
    // Unreadable body: the status alone still goes through.
  }
  return encodeDownloadFailure({ status: res.status, statusText: res.statusText, body });
}

export function registerIpc(
  supervisor: BackendSupervisor,
  getMainWindow: () => BrowserWindow | null,
  exitForUninstall: () => Promise<void> = async () => app.exit(0),
  runOperation: <T>(work: () => T) => T = (work) => work(),
): void {
  const handle: typeof ipcMain.handle = (channel, listener) =>
    ipcMain.handle(channel, (event, ...args) => runOperation(() => listener(event, ...args)));
  registerSiteBrowser(getMainWindow);
  let maintenanceBusy = false;
  let relocationSelection: {
    authorization: string;
    source: string;
    target: string;
    createdAt: number;
  } | null = null;
  let discoveredPythonPaths = new Set<string>();
  let discoveryInFlight: Promise<PythonDiscoveryResult> | null = null;
  const PYTHON_STAGE_TTL_MS = 10 * 60 * 1000;
  const MAX_PYTHON_STAGES = 32;
  const stagedPython = new Map<string, { pythonPath: string; validated: boolean; senderId: number; frameId: number; createdAt: number }>();
  const stagedRepairs = new Map<string, { plan: PythonRepairPlan; senderId: number; frameId: number; createdAt: number }>();
  const prunePythonStages = () => {
    const now = Date.now();
    for (const [token, value] of stagedPython) if (now - value.createdAt > PYTHON_STAGE_TTL_MS) stagedPython.delete(token);
    for (const [token, value] of stagedRepairs) if (now - value.createdAt > PYTHON_STAGE_TTL_MS) stagedRepairs.delete(token);
    while (stagedPython.size > MAX_PYTHON_STAGES) stagedPython.delete(stagedPython.keys().next().value!);
    while (stagedRepairs.size > MAX_PYTHON_STAGES) stagedRepairs.delete(stagedRepairs.keys().next().value!);
  };
  const stagePython = (pythonPath: string, event: IpcMainInvokeEvent, validated: boolean) => {
    prunePythonStages();
    const token = createOpaqueToken();
    stagedPython.set(token, { pythonPath, validated, senderId: event.sender.id, frameId: event.frameId, createdAt: Date.now() });
    return token;
  };
  const consumeStage = (token: unknown, event: IpcMainInvokeEvent) => {
    prunePythonStages();
    if (typeof token !== 'string') throw new Error('invalid_python_confirmation');
    const staged = stagedPython.get(token);
    stagedPython.delete(token);
    if (!staged || staged.senderId !== event.sender.id || staged.frameId !== event.frameId) throw new Error('python_confirmation_expired');
    if (!staged.validated) throw new Error('python_runtime_not_validated');
    return staged;
  };
  supervisor.subscribe((status: BackendStatus) => broadcast(CHANNELS.backendStatus, status));

  handle(CHANNELS.permissionsGetState, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return nativePermissions();
  });
  handle(CHANNELS.permissionsOpenSettings, (event, kind: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return openPermissionSettings(kind);
  });
  handle(CHANNELS.recordingSystemAudioSupport, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    return currentSystemAudioSupport();
  });
  handle(CHANNELS.recordingGetSystemAudioEnabled, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    return isSystemAudioEnabled();
  });
  handle(CHANNELS.recordingSetSystemAudioEnabled, (event, value: unknown) => {
    assertTrustedMainFrame(event, getMainWindow());
    if (typeof value !== 'boolean') throw new Error('Invalid system audio setting');
    // Throws when the write fails, so the renderer never sees an unsaved value confirmed.
    saveSystemAudioEnabled(app.getPath('userData'), value);
    setSystemAudioEnabled(value);
    return value;
  });
  handle(CHANNELS.recordingArmSystemAudio, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    return armSystemAudio();
  });

  handle(CHANNELS.backendGetStatus, (): BackendStatus => supervisor.status);
  handle(CHANNELS.backendAcknowledgeCrash, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.acknowledgeLastCrash();
  });
  handle(CHANNELS.backendGetConnection, () => supervisor.connection);
  handle(CHANNELS.backendDiscoverPythonRuntimes, async (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (!discoveryInFlight) {
      discoveryInFlight = discoverPythonRuntimes().then((result) => {
        // The discovery result is informational. It is not a compatibility check.
        discoveredPythonPaths = new Set(
          result.candidates
            .filter((candidate) => isAbsolute(candidate.pythonPath))
            .map((candidate) => resolve(candidate.pythonPath)),
        );
        return result;
      }).finally(() => {
        discoveryInFlight = null;
      });
    }
    return discoveryInFlight;
  });
  handle(CHANNELS.backendUseDiscoveredPythonRuntime, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (typeof raw !== 'string' || !isAbsolute(raw)) throw new Error('Invalid Python runtime path');
    const pythonPath = resolve(raw);
    if (!discoveredPythonPaths.has(pythonPath)) throw new Error('Python runtime was not discovered; search again');
    const validation = await validatePythonRuntime(pythonPath, backendRoot());
    return { ...validation, token: stagePython(pythonPath, event, validation.ok) };
  });
  handle(CHANNELS.backendConfirmPythonRuntime, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const staged = consumeStage(raw, event);
    const validation = await validatePythonRuntime(staged.pythonPath, backendRoot());
    if (!validation.ok) return validation;
    savePythonRuntimeSelection(validation.pythonPath);
    await supervisor.restart();
    return validation;
  });
  handle(CHANNELS.backendPlanPythonRepair, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (typeof raw !== 'string') throw new Error('Python selection token is required');
    prunePythonStages();
    const staged = stagedPython.get(raw);
    if (!staged || staged.senderId !== event.sender.id || staged.frameId !== event.frameId) throw new Error('python_selection_expired');
    const validation = await validatePythonRuntime(staged.pythonPath, backendRoot());
    if (!validation.repairPlan) return validation;
    prunePythonStages();
    const repairToken = createOpaqueToken();
    stagedRepairs.set(repairToken, { plan: validation.repairPlan, senderId: event.sender.id, frameId: event.frameId, createdAt: Date.now() });
    return { ...validation, repairToken };
  });
  handle(CHANNELS.backendInstallPythonRepair, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (!raw || typeof raw !== 'object') throw new Error('Invalid Python repair confirmation');
    const input = raw as { token?: unknown; pythonPath?: unknown; packages?: unknown };
    if (typeof input.token !== 'string' || typeof input.pythonPath !== 'string' || !Array.isArray(input.packages) || input.packages.some((p) => typeof p !== 'string'))
      throw new Error('Explicit confirmation of the exact Python repair is required');
    prunePythonStages();
    const staged = stagedRepairs.get(input.token);
    if (!staged || staged.senderId !== event.sender.id || staged.frameId !== event.frameId) throw new Error('python_repair_expired');
    if (resolve(input.pythonPath) !== staged.plan.interpreter || JSON.stringify(input.packages) !== JSON.stringify(staged.plan.packages)) throw new Error('python_repair_changed');
    const recheck = await validatePythonRuntime(staged.plan.interpreter, backendRoot());
    if (recheck.ok || !recheck.repairPlan || JSON.stringify(recheck.repairPlan) !== JSON.stringify(staged.plan)) throw new Error('python_repair_changed');
    // The renderer supplies only translated labels; the interpreter and packages
    // shown come from the trusted staged plan.
    const labels = pythonRepairDialogLabels((raw as { dialog?: unknown }).dialog);
    const choice = await dialog.showMessageBox(owner, {
      type: 'question', buttons: [labels.install, labels.cancel], defaultId: 0, cancelId: 1,
      title: labels.title,
      message: labels.message,
      detail: `${staged.plan.interpreter}\n\n${staged.plan.packages.join('\n')}`,
    });
    if (choice.response !== 0) return { ...recheck, installed: false, canceled: true, token: stagePython(recheck.pythonPath, event, false) };
    if (maintenanceBusy) throw new Error('maintenance_busy');
    maintenanceBusy = true;
    stagedRepairs.delete(input.token);
    let output = '';
    let installError: unknown;
    try {
      const finalCheck = await validatePythonRuntime(staged.plan.interpreter, backendRoot());
      if (finalCheck.ok || !finalCheck.repairPlan || JSON.stringify(finalCheck.repairPlan) !== JSON.stringify(staged.plan)) throw new Error('python_repair_changed');
      try {
        output = await runRuntimeProbe(staged.plan.interpreter, ['-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', ...staged.plan.packages], backendRoot(), sanitizedPythonEnvironment(), { timeoutMs: 15 * 60 * 1000, captureStderr: true, onOutput: (text, stream) => sendToLiveWindow(owner, CHANNELS.backendPythonRepairProgress, { text, stream }) });
      } catch (error) {
        installError = error;
        const failure = error as { stdout?: unknown; stderr?: unknown; message?: unknown };
        output = `${String(failure.stdout ?? '')}\n${String(failure.stderr ?? '')}\n${String(failure.message ?? '')}`;
      }
    } finally {
      maintenanceBusy = false;
    }
    const after = await validatePythonRuntime(staged.plan.interpreter, backendRoot());
    if (!after.ok && after.repairPlan) {
      const repairToken = createOpaqueToken();
      stagedRepairs.set(repairToken, { plan: after.repairPlan, senderId: event.sender.id, frameId: event.frameId, createdAt: Date.now() });
      // A fresh unvalidated selection token keeps "Review dependency installation"
      // available for the next missing dependency without choosing the interpreter again.
      return { ...after, installed: false, repairToken, token: stagePython(after.pythonPath, event, false), outputTail: output.slice(-4000) };
    }
    return { ...after, installed: after.ok && !installError, token: after.ok && !installError ? stagePython(after.pythonPath, event, true) : undefined, outputTail: output.slice(-4000) };
  });
  handle(CHANNELS.backendHostSnapshot, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.hostSnapshot();
  });
  handle(CHANNELS.backendSetupDiagnostics, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    return supervisor.getSetupDiagnostics();
  });
  handle(CHANNELS.backendCheckSetupConnection, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    return supervisor.checkSetupConnection();
  });
  handle(CHANNELS.backendTestRemote, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const input = remoteInput(raw);
    return supervisor.testRemote(input.url, input.apiKey);
  });
  handle(CHANNELS.backendUseRemote, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const input = remoteInput(raw);
    return supervisor.useRemote(input.url, input.apiKey);
  });
  handle(CHANNELS.backendUseLocal, async (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.useLocal();
  });
  handle(CHANNELS.backendWebsocketUrl, async (event, raw: unknown) => {
    assertTrustedTopLevelFrame(event);
    if (raw !== '/ws/transcribe' && raw !== '/ws/events' && raw !== '/ws/tts')
      throw new Error('Unsupported backend WebSocket path');
    return supervisor.websocketUrl(raw);
  });
  handle(CHANNELS.maintenanceScanReset, async (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return scanResetScopes(await resetRoots(supervisor));
  });
  handle(CHANNELS.maintenancePurgeReset, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (
      !Array.isArray(raw) ||
      raw.length === 0 ||
      raw.length > DISK_RESET_SCOPES.length ||
      raw.some((scope) => typeof scope !== 'string' || !DISK_RESET_SCOPES.includes(scope as never))
    ) {
      throw new Error('Invalid reset scope selection');
    }
    if (maintenanceBusy) throw new Error('Reset is already running');
    maintenanceBusy = true;
    let stopped = false;
    try {
      const roots = await resetRoots(supervisor);
      await supervisor.shutdown();
      stopped = true;
      await new Promise((resolve) => setTimeout(resolve, 600));
      const report = await purgeResetScopes(roots, raw, homedir());
      report.restarted = true;
      return report;
    } finally {
      if (stopped) await supervisor.start();
      maintenanceBusy = false;
    }
  });
  handle(CHANNELS.maintenanceChooseDataDirectory, async (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (supervisor.connection.remote) throw new Error('local_only');
    if (!supervisor.status.managed) throw new Error('backend_not_managed');
    const source = await backendDataDirectory(supervisor);
    const picked = await dialog.showOpenDialog(
      owner,
      securityScopedDialogOptions<Electron.OpenDialogOptions>({
        defaultPath: dirname(source),
        properties: ['openDirectory', 'createDirectory'],
      }),
    );
    if (picked.canceled || !picked.filePaths[0]) return null;
    assertOutsideAppFolder(picked.filePaths[0]);
    retainSecurityScopedDirectory(picked);
    const plan = await inspectDataRelocation(source, picked.filePaths[0]);
    relocationSelection = {
      authorization: randomUUID(),
      source: plan.source,
      target: plan.target,
      createdAt: Date.now(),
    };
    return { ...plan, authorization: relocationSelection.authorization };
  });
  handle(CHANNELS.maintenanceRelocateDataDirectory, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (
      typeof raw !== 'string' ||
      !relocationSelection ||
      raw !== relocationSelection.authorization
    ) {
      throw new Error('invalid_authorization');
    }
    const selected = relocationSelection;
    relocationSelection = null;
    if (Date.now() - selected.createdAt > RELOCATION_SELECTION_TTL_MS) {
      throw new Error('authorization_expired');
    }
    if (maintenanceBusy) throw new Error('maintenance_busy');
    if (supervisor.connection.remote) throw new Error('local_only');
    if (!supervisor.status.managed) throw new Error('backend_not_managed');
    if (!samePath(await backendDataDirectory(supervisor), selected.source)) {
      throw new Error('source_changed');
    }
    const progress = (stage: string) =>
      sendToLiveWindow(owner, CHANNELS.maintenanceRelocationProgress, { stage });
    maintenanceBusy = true;
    try {
      return await relocateDataDirectory(selected.source, selected.target, {
        stop: () => supervisor.shutdown(),
        start: () => supervisor.start(),
        verify: (target) => waitForBackendDataDirectory(supervisor, target),
        progress,
      });
    } finally {
      maintenanceBusy = false;
    }
  });
  handle(CHANNELS.maintenanceScanUninstall, async (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (supervisor.connection.remote) throw new Error('local_only');
    return scanUninstallTargets(await uninstallRoots(supervisor));
  });
  handle(CHANNELS.maintenancePurgeUninstall, async (event, includeModels: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (typeof includeModels !== 'boolean') throw new Error('invalid_uninstall_request');
    if (maintenanceBusy) throw new Error('maintenance_busy');
    if (supervisor.connection.remote) throw new Error('local_only');
    if (!supervisor.status.managed) throw new Error('backend_not_managed');
    maintenanceBusy = true;
    let stopped = false;
    try {
      const targets = await scanUninstallTargets(await uninstallRoots(supervisor));
      const plan = await createUninstallPlan(targets, includeModels, homedir());
      if (plan.refused.length) throw new Error('unsafe_uninstall_target');
      await supervisor.shutdown();
      stopped = true;
      await new Promise((resolve) => setTimeout(resolve, 600));
      await scheduleUninstallCleanup(plan.targets);
      await exitForUninstall();
      return { scheduled: true, size_bytes: plan.size_bytes };
    } catch (error) {
      if (stopped) await supervisor.start().catch(() => undefined);
      maintenanceBusy = false;
      throw error;
    }
  });
  handle(CHANNELS.backendSetupRuntime, (event) => {
    assertTrustedMainFrame(event, getMainWindow(), 'Untrusted runtime setup request');
    return supervisor.setupRuntime();
  });
  handle(CHANNELS.backendCleanSetupRuntime, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.cleanSetupRuntime();
  });
  handle(CHANNELS.backendSetupRuntimeOnCpu, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.setupRuntimeOnCpu();
  });
  handle(CHANNELS.backendUseDetectedBuild, (event) => {
    assertTrustedMainFrame(event, getMainWindow());
    supervisor.useDetectedBuild();
  });
  handle(CHANNELS.backendSetRuntimeRegion, (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.setRuntimeRegion(raw);
  });
  handle(CHANNELS.backendChooseRuntimeLocation, async (event, rawTitle: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const title = typeof rawTitle === 'string' && rawTitle.length <= 200 ? rawTitle : undefined;
    const picked = await dialog.showOpenDialog(owner, {
      ...(title ? { title } : {}),
      properties: ['openDirectory', 'createDirectory'],
    });
    if (picked.canceled || !picked.filePaths[0]) return null;
    return supervisor.setRuntimeLocation(picked.filePaths[0]);
  });
  handle(CHANNELS.backendUseDefaultRuntimeLocation, (event) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return supervisor.setRuntimeLocation(null);
  });
  handle(CHANNELS.backendGetPythonRuntime, (event: IpcMainInvokeEvent) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    return {
      selection: loadPythonRuntimeSelection(),
      overrideActive: Boolean(String(process.env.OMNIVOICE_BACKEND_CMD ?? '').trim()),
    };
  });
  handle(CHANNELS.backendChoosePythonRuntime, async (event: IpcMainInvokeEvent, rawTitle: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const title = typeof rawTitle === 'string' && rawTitle.length <= 200 ? rawTitle : undefined;
    const picked = await dialog.showOpenDialog(owner, {
      ...(title ? { title } : {}),
      properties: ['openFile'],
    });
    if (picked.canceled || !picked.filePaths[0]) return { ok: false, canceled: true };
    const validation = await validatePythonRuntime(picked.filePaths[0], backendRoot());
    return { ...validation, token: stagePython(validation.pythonPath, event, validation.ok) };
  });
  handle(CHANNELS.backendUseManagedPython, async (event: IpcMainInvokeEvent) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    clearPythonRuntimeSelection();
    await supervisor.restart();
    return { ok: true };
  });
  handle(CHANNELS.backendRestart, (event: IpcMainInvokeEvent) => {
    // It stops and restarts the backend: only the app's own window may ask.
    assertTrustedMainFrame(event, getMainWindow());
    return supervisor.restart();
  });
  handle(CHANNELS.backendRestartOnCpu, async (event: IpcMainInvokeEvent) => {
    // It changes a stored setting: only the app's own window may ask.
    assertTrustedMainFrame(event, getMainWindow());
    await supervisor.restartOnCpu();
  });
  handle(CHANNELS.filesExtractScript, (_event, input: unknown) => extractWordScript(input));

  handle(CHANNELS.filesAuthorizeMediaTool, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const kind = assertMediaTool(raw);
    const picked = await dialog.showOpenDialog(
      owner,
      securityScopedDialogOptions<Electron.OpenDialogOptions>({
        properties: ['openFile'],
      }),
    );
    if (picked.canceled || !picked.filePaths[0]) return null;
    retainSecurityScopedDirectory(picked);
    return authorizeMediaTool(await backendDataDirectory(supervisor), picked.filePaths[0], kind);
  });

  handle(CHANNELS.filesAuthorizeModelsDirectory, async (event, raw: unknown = false) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (typeof raw !== 'boolean') throw new Error('Invalid models-directory request');
    let selected = '';
    if (!raw) {
      const picked = await dialog.showOpenDialog(
        owner,
        securityScopedDialogOptions<Electron.OpenDialogOptions>({
          properties: ['openDirectory', 'createDirectory'],
        }),
      );
      if (picked.canceled || !picked.filePaths[0]) return null;
      assertOutsideAppFolder(picked.filePaths[0]);
      retainSecurityScopedDirectory(picked);
      selected = picked.filePaths[0];
    }
    return authorizeModelsDirectory(await backendDataDirectory(supervisor), selected);
  });
  handle(CHANNELS.filesChooseEngineModelDirectory, async (event: IpcMainInvokeEvent, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    if (supervisor.connection.remote) throw new Error('Local model selection requires a local backend');
    if (typeof raw !== 'string' || !['omnivoice', 'mlx-audio'].includes(raw))
      throw new Error('Unsupported engine local model selector');
    const picked = await dialog.showOpenDialog(owner,
      securityScopedDialogOptions<Electron.OpenDialogOptions>({ properties: ['openDirectory'] }),
    );
    if (picked.canceled || !picked.filePaths[0]) return null;
    retainSecurityScopedDirectory(picked);
    const dataDirectory = await backendDataDirectory(supervisor);
    if (supervisor.connection.remote) throw new Error('Local model selection requires a local backend');
    return authorizeModelsDirectoryReadOnly(dataDirectory, picked.filePaths[0], raw);
  });

  handle(CHANNELS.filesSaveAudio, async (event, raw: unknown): Promise<SaveAudioResult> => {
    const owner = windowFor(event) ?? getMainWindow();
    assertTrustedMainFrame(event, owner);
    const req = assertSaveAudioRequest(raw);
    const source = resolveBackendDownloadUrl(req.url, supervisor.baseUrl);
    const options = securityScopedDialogOptions<Electron.SaveDialogOptions>({
      defaultPath: req.suggestedName,
      filters: saveFiltersFor(req.suggestedName),
    });
    const picked = owner
      ? await dialog.showSaveDialog(owner, options)
      : await dialog.showSaveDialog(options);
    if (picked.canceled || !picked.filePath) return { canceled: true };
    const res = await net.fetch(source, {
      method: req.method ?? 'GET',
      headers: supervisor.requestHeaders(),
      bypassCustomProtocolHandlers: true,
    });
    if (!res.ok) throw new Error(await downloadFailureMessage(res));
    await withSecurityScopedBookmark(picked.bookmark, async () =>
      replaceFile(picked.filePath, Buffer.from(await res.arrayBuffer())),
    );
    return { canceled: false, path: picked.filePath };
  });

  handle(CHANNELS.filesSaveData, async (event, raw: unknown): Promise<SaveAudioResult> => {
    const owner = windowFor(event) ?? getMainWindow();
    assertTrustedMainFrame(event, owner);
    const req = assertSaveDataRequest(raw);
    const picked = await dialog.showSaveDialog(
      owner,
      securityScopedDialogOptions<Electron.SaveDialogOptions>({
        defaultPath: req.suggestedName,
        filters: saveFiltersFor(req.suggestedName),
      }),
    );
    if (picked.canceled || !picked.filePath) return { canceled: true };
    await withSecurityScopedBookmark(picked.bookmark, () => replaceFile(picked.filePath, req.data));
    return { canceled: false, path: picked.filePath };
  });

  handle(CHANNELS.filesRevealPath, (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const path = assertString(raw, 'path');
    if (!isAbsolute(path)) throw new Error('revealPath needs an absolute path');
    shell.showItemInFolder(path);
  });

  handle(CHANNELS.filesOpenExternal, async (event, raw: unknown) => {
    const owner = getMainWindow();
    assertTrustedMainFrame(event, owner);
    const target = assertString(raw, 'url');
    // Web and mail only. A local path is not a URL at all (`new URL` refuses a
    // POSIX path) and `file:` is in no allowlist here: both would launch a local
    // file through its OS association, which is what `files:revealPath` is for.
    let url: URL;
    try {
      url = new URL(target);
    } catch {
      throw new Error('Refusing to open a non-URL target');
    }
    if (!OPEN_EXTERNAL_PROTOCOLS.has(url.protocol)) {
      throw new Error(`Refusing to open ${url.protocol} URLs`);
    }
    await shell.openExternal(url.toString());
  });

  ipcMain.on(CHANNELS.windowMinimize, (event) => {
    trustedOwner(event, windowFor(event) ?? getMainWindow())?.minimize();
  });
  ipcMain.on(CHANNELS.windowToggleMaximize, (event) => {
    const win = trustedOwner(event, windowFor(event) ?? getMainWindow());
    if (!win) return;
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
  });
  ipcMain.on(CHANNELS.windowClose, (event) => {
    trustedOwner(event, windowFor(event) ?? getMainWindow())?.close();
  });
  handle(CHANNELS.windowIsMaximized, (event) => {
    const owner = windowFor(event);
    assertTrustedMainFrame(event, owner);
    return owner.isMaximized();
  });
}

/** Push `window:maximized` to the window renderer after maximize state changes. */
export function wireWindowMaximizeEvents(win: BrowserWindow): void {
  const send = (maximized: boolean) => sendToLiveWindow(win, CHANNELS.windowMaximized, maximized);
  win.on('maximize', () => send(true));
  win.on('unmaximize', () => send(false));
}
