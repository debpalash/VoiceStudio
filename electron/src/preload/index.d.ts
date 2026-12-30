import type { CrashContext } from '../shared/utils/crashContext';
import type { HostSnapshotLike } from '../shared/utils/hostSnapshot';
import type { InstallFailure } from '../shared/utils/installFailure';
import type { DiagnosticInput, DiagnosticState } from './diagnostics';
export type {
  DiagnosticInput,
  DiagnosticState,
  DiagnosticCategory,
  DiagnosticStage,
} from './diagnostics';
/**
 * The contextBridge surface exposed to the renderer as `window.voicestudio`.
 *
 * Keep this file the single contract between main (src/main), preload
 * (src/preload/index.ts) and the renderer. Both tsconfigs include it.
 */

export interface TerminalCommandStatus {
  supported: boolean;
  linked: boolean;
  onPath: boolean;
  command: string;
}

export type BackendStage =
  | 'setup_required'
  | 'installing'
  | 'idle'
  | 'attaching' // an already-running backend on the port answered → we reuse it
  | 'starting' // we spawned it and are polling /system/info
  | 'ready'
  | 'unresponsive' // alive, but too busy to answer /health — self-recovering, never terminal
  | 'crashed' // the spawned process exited unexpectedly
  | 'port_in_use' // backend exited 78 (EX_CONFIG): another process holds the port
  | 'failed'; // could not start within the budget / spawn error

export interface NativeCrashRecord {
  timestamp: number;
  version: string;
  exitCode: number | null;
  signal: string | null;
  uptimeMs: number;
  logTail: string[];
  /** The backend's last reported activity and free memory. */
  context?: CrashContext;
  /** Viewing or dismissing a crash marks it seen while retaining evidence for reports. */
  acknowledged: boolean;
}
export interface BackendStatus {
  lastCrash?: NativeCrashRecord;
  /** The CUDA download failed or stuck, and the smaller CPU build could get past it. */
  cpuSetupAvailable?: boolean;
  /** Setup can drop a CPU build saved by an earlier install for the detected one. */
  detectedBuildAvailable?: boolean;
  /** Set on the setup screen when Windows Smart App Control may block the engine. */
  smartAppControlWarning?: boolean;
  /** OMNIVOICE_ANALYTICS_DISABLED is set: nothing may be sent, whatever was chosen. */
  analyticsDisabled?: boolean;
  /** Code and facts for the current install or startup failure. */
  failure?: InstallFailure;
  /** The local engine crashed and can be started again on CPU (`backend.restartOnCpu`). */
  cpuRestartAvailable?: boolean;
  /** The engine crashed after it had started and restarts on its own at this time (epoch ms). */
  autoRestartAt?: number;
  stage: BackendStage;
  setupIssue?:
    | 'space'
    | 'access'
    | 'unsupported_platform'
    | 'wrong_architecture'
    | 'missing_system_library'
    | 'outdated_system_library'
    | 'torch_dll_init_failed'
    | 'files_locked'
    | 'certificate'
    | 'install_stuck';
  /** Free disk (GiB) the failed install needed; the CPU-only install needs less than the CUDA one. */
  setupRequiredGib?: number;
  /** Detected hardware and the PyTorch build the runtime install will pick (setup screen). */
  setupHardware?: {
    gpu?: string;
    build: 'metal' | 'cuda' | 'rocm' | 'cpu';
    reason?: 'no_nvidia' | 'windows_arm' | 'explicit';
  };
  /** A prior explicit install stopped after creating its resumable project/cache. */
  runtimeInterrupted?: boolean;
  /** Automatic repair of a lost Python environment already ran this launch and failed. */
  runtimeRepairFailed?: boolean;
  setupPhase?: 'checking' | 'downloading_uv' | 'installing_deps' | 'verifying';
  setupProgress?: {
    resolvedPackages?: number;
    preparedPackages?: number;
    installedPackages?: number;
    completedDownloads: number;
    downloadedBytes?: number;
    totalBytes?: number;
    bytesPerSecond?: number;
    etaSeconds?: number;
    transferUpdatedAt?: number;
    activityUpdatedAt?: number;
    activePackage?: string;
    downloadsComplete?: boolean;
    estimatedBytes?: boolean;
    /** Host serving the active download, from the wheel URLs pinned in uv.lock. */
    downloadHost?: string;
    /** Pending downloads received no bytes for `stalledSeconds`. */
    stalled?: boolean;
    stalledSeconds?: number;
  };
  /** http://127.0.0.1:<port> — no trailing slash. */
  baseUrl: string;
  port: number;
  /** True when this shell spawned the process (vs. attached to an external one). */
  managed: boolean;
  /** True when API traffic is routed to a user-configured remote backend. */
  remote: boolean;
  /** Human-readable detail for failed/crashed/port_in_use. */
  message?: string;
  /**
   * Machine-readable reason behind `message` for the two connectivity states
   * whose wording the renderer localizes: a remote backend whose health checks
   * time out, and a backend that keeps answering /health unhealthy.
   */
  diagnosis?: 'remote_unreachable' | 'unhealthy' | 'auth_required';
  exitCode?: number | null;
  /** Termination signal for the current backend run, never the persisted crash journal. */
  exitSignal?: string | null;
  /** Milliseconds since the spawn/attach attempt started. */
  elapsedMs: number;
  /** Last ~40 lines of backend stdout/stderr (newest last) for the splash log. */
  logTail: string[];
  /** Managed Python environment root shown during first-run setup. */
  runtimePath?: string;
  runtimeCustom?: boolean;
  /** Free GiB on the drive that will hold the runtime, while setup is required. */
  runtimeFreeGib?: number;
  runtimeRegion?: RuntimeRegion;
  /**
   * Where data, models and temp files go when the location was chosen during setup. In the
   * default location only `data` is named, when voices and projects stay in another folder.
   */
  runtimeStorage?: { data: string; models?: string; temp?: string };
  /** Opaque identity of a proven owned data root; absent means unknown. */
  dataIdentity?: string;
}

export type RuntimeRegion = 'auto' | 'global' | 'china' | 'russia' | 'restricted';

export interface RuntimeLocation {
  path: string;
  custom: boolean;
}

export interface PythonRuntimeCandidate {
  pythonPath: string;
  source: string;
  version?: string;
}
export interface PythonRuntimeDiscoveryWarning {
  path: string;
  reason: 'permission_denied' | 'scan_limit' | 'read_error';
}
export interface PythonDiscoveryResult {
  candidates: PythonRuntimeCandidate[];
  warnings: PythonRuntimeDiscoveryWarning[];
  partial: boolean;
  scannedRoots: string[];
}
export interface PythonRepairPlan {
  interpreter: string;
  packages: string[];
}

export interface BackendConnection {
  remote: boolean;
  url: string;
  /** A scoped remote administrator session is currently held in main memory. */
  authenticated: boolean;
}

export type UpdateStatus =
  | 'unsupported'
  | 'idle'
  | 'checking'
  | 'available'
  | 'downloading'
  | 'downloaded'
  | 'error';
export type UpdateChannel = 'stable' | 'beta';
/** Which step failed; `not-applied` means an installed update did not take effect. */
export type UpdateErrorKind = 'check' | 'download' | 'verify' | 'install' | 'not-applied';
export interface UpdateState {
  status: UpdateStatus;
  currentVersion: string;
  /** Absent when this build cannot switch channels (Store builds, dev runs). */
  channel?: UpdateChannel;
  /** Set only while status is 'unsupported': why this build cannot update itself. */
  unsupportedReason?: 'development' | 'store' | 'package-manager' | 'no-update-config';
  availableVersion?: string;
  notes?: string | null;
  progress: number;
  transferredBytes?: number;
  totalBytes?: number;
  bytesPerSecond?: number;
  etaSeconds?: number;
  lastCheckedAt?: number;
  error?: string;
  errorKind?: UpdateErrorKind;
  /** Downloads a found update without asking (packaged builds that update themselves). */
  autoDownload?: boolean;
  /** Quitting installs a downloaded update on this install type (not on .deb). */
  installOnQuit?: boolean;
  /** The version the user chose "Later" for; it still installs on quit. */
  dismissedVersion?: string;
}
export interface UpdateReleaseInfo {
  version: string;
  name: string;
  date: string;
  prerelease: boolean;
  notes: string;
}

export type RemoteBackendProbe =
  | { ok: true; detail: string; target: string; authenticated: boolean }
  | {
      ok: false;
      kind: 'invalid' | 'tls' | 'network' | 'timeout' | 'http' | 'wrong_port' | 'auth';
      status?: number;
      target: string;
    };

export interface SaveAudioRequest {
  /** App-relative API path (`/api/audio/<id>.wav`) or an absolute backend URL.
   *  Main resolves app-relative paths against the live backend base. */
  url: string;
  suggestedName: string;
  /** Backend request method. POST supports generated download endpoints such as persona export. */
  method?: 'GET' | 'POST';
}

export interface SaveAudioResult {
  canceled: boolean;
  path?: string;
}

export interface SaveDataRequest {
  data: Uint8Array;
  suggestedName: string;
}

export type RepairAgentId = 'codex' | 'claude' | 'opencode' | 'pi';
export type RepairAgentStatus = 'idle' | 'running' | 'complete' | 'failed' | 'stopped';
export interface RepairAgentInfo {
  id: RepairAgentId;
  label: string;
  available: boolean;
  version: string;
}
export interface RepairAgentRunRequest {
  workspace?: 'app' | 'source';
  features?: import('../shared/agent-workspace').AgentFeature[];
  history?: import('../shared/agent-workspace').AgentChatMessage[];
  agent: RepairAgentId;
  mode: 'diagnose' | 'fix';
  report: string;
  context: string;
}
export interface DubAgentTranslationSegment {
  id: string;
  sourceText: string;
  currentText?: string;
  start: number;
  end: number;
  measuredSeconds?: number;
}
export interface DubAgentTranslationRequest {
  requestId?: string;
  agent: RepairAgentId;
  purpose: 'translate' | 'fit';
  sourceLanguage?: string;
  targetLanguage: string;
  dialect?: string;
  translationInstructions?: string;
  glossary?: Array<{ source: string; target: string; note?: string }>;
  /** Lines just before these, already translated: for continuity only, never returned. */
  context?: Array<{ sourceText: string; text: string }>;
  segments: DubAgentTranslationSegment[];
}
export interface DubAgentTranslationResult {
  agent: RepairAgentId;
  translations: Array<{ id: string; text: string }>;
}
export interface StoryCastCharacter {
  name: string;
  gender?: 'female' | 'male';
  age?: 'child' | 'teen' | 'young' | 'adult' | 'elderly';
  /** A few words on how the voice sounds, from the story's own evidence. */
  about?: string;
}
export interface StoryCastAgentRequest {
  requestId?: string;
  agent: RepairAgentId;
  /** BCP 47 tag of the language the voice notes are written in. */
  describeIn?: string;
  /** Characters found so far, so one person keeps one name across batches. */
  knownCharacters?: Array<{ name: string; about?: string }>;
  /** Consecutive story text; only quotes are cast, narration is context. */
  passages: Array<{ id: string; kind: 'quote' | 'narration'; text: string }>;
}
export interface StoryCastAgentResult {
  agent: RepairAgentId;
  /** One entry per quote, in order; "Narrator" where no character speaks. */
  speakers: Array<{ id: string; name: string }>;
  characters: StoryCastCharacter[];
}
export interface RepairAgentState {
  sessionId?: string;
  agent?: RepairAgentId;
  mode?: 'diagnose' | 'fix';
  status: RepairAgentStatus;
  output: string;
  exitCode?: number | null;
  workspaceAvailable: boolean;
  workspacePath?: string;
  /** Set only on a chooseWorkspace reply whose picked folder was rejected. */
  workspaceError?: 'installed_app' | 'not_git' | 'not_voicestudio' | 'read_only';
}
export type RepairAgentEvent =
  | { sessionId: string; type: 'output'; text: string }
  | { sessionId: string; type: 'state'; status: RepairAgentStatus; exitCode?: number | null };

export type SystemAudioSupport = 'supported' | 'linux' | 'macos_version' | 'unavailable';

export type NativePermissionStatus = 'granted' | 'denied' | 'prompt' | 'unknown';

export interface NativePermissions {
  platform: NodeJS.Platform;
  microphone: NativePermissionStatus;
  accessibility?: 'granted' | 'denied';
}

export interface AuthorizedPathSelection {
  authorization: string;
  path: string;
}

export interface WatchEntry {
  name: string;
  size: number;
  mtime: number;
}
export interface WatchSelection {
  token: string;
  path: string;
}
export interface WatchUpload {
  token: string;
  entry: WatchEntry;
  langs: string[];
  voiceId: string;
  preserveBg: boolean;
}

export interface ResetScope {
  key: string;
  paths: string[];
  size_bytes: number;
  exists: boolean;
  shared: boolean;
  needs_restart: boolean;
}

export interface ResetReport {
  removed: string[];
  failed: string[];
  refused: string[];
  freed_bytes: number;
  restarted: boolean;
}

export interface DataDirectorySelection {
  authorization: string;
  source: string;
  target: string;
  size_bytes: number;
  file_count: number;
}

export interface DataRelocationResult {
  path: string;
  size_bytes: number;
  file_count: number;
  removed_source: boolean;
}

export type DataRelocationStage =
  | 'stopping'
  | 'copying'
  | 'switching'
  | 'restarting'
  | 'cleaning'
  | 'rolling_back'
  | 'done';

export interface UninstallTarget {
  key: 'data' | 'env' | 'logs' | 'userenv' | 'models';
  path: string;
  size_bytes: number;
  exists: boolean;
  shared: boolean;
}

export interface AccountSignInOptions {
  /** `signup` opens the dashboard on account creation; `login` (default) on sign-in. */
  intent: 'login' | 'signup';
}

export interface AccountPublicState {
  /** The signed-in account's ID; token presence alone does not count as signed in. */
  accountId?: string | null;
  available: boolean;
  accountEnabled: boolean;
  syncEnabled: boolean;
  prompted: boolean;
  /** False when the OS keyring is unavailable: sign-in lasts until the app quits. */
  remembered: boolean;
  signedIn: boolean;
  signingIn: boolean;
  notice: 'signed_out_expired' | 'sign_in_failed' | 'offline' | null;
  profile: {
    email: string | null;
    displayName: string | null;
    avatarUrl: string | null;
    personalOrganizationId: string | null;
    organizations: Array<{
      id: string;
      slug: string;
      displayName: string;
      role: string;
      kind: string;
    }>;
  } | null;
  /** Why the account details could not be loaded (an HTTP status, or "offline"); null when fine. */
  profileError: string | null;
  /** The personal Organization's plan and storage (entitlements); null when signed out. */
  plan: {
    planCode: string;
    planName: string;
    /** Where the plan comes from (for example `default`, a purchase or a grant). */
    planOrigin: string;
    /** When the plan ends (a yearly plan or a grant); null for no end. */
    planEndsAt: string | null;
    storageUsedBytes: number;
    storageLimitBytes: number;
    /** What the plan includes; null when the entitlements could not be read. */
    settingsSync: boolean | null;
    proDesktop: boolean | null;
  } | null;
  /** Dashboard pages for the profile, the plan, account deletion and the Pro download; null when signed out. */
  links: { profile: string; plan: string; deletion: string; proDownload: string } | null;
}

export interface SetupConnectionCheck {
  status: 'ok' | 'failed' | 'unavailable';
  host?: string;
  bytes?: number;
  elapsedMs?: number;
  bytesPerSecond?: number;
  error?: string;
  checkedAt: number;
}

export interface VoiceStudioBridge {
  diagnostics: {
    getStatus(): Promise<DiagnosticState>;
    setConsent(enabled: boolean): Promise<DiagnosticState>;
    capture(event: DiagnosticInput, expectedEpoch: string): Promise<void>;
  };
  /** VoiceStudio Cloud account; never carries a token. */
  account: {
    get(): Promise<AccountPublicState>;
    /** Reload profile, plan and photo, then notify every open window. */
    refresh(): Promise<AccountPublicState>;
    signIn(options?: AccountSignInOptions): Promise<void>;
    cancelSignIn(): Promise<void>;
    signOut(): Promise<void>;
    setSwitches(patch: {
      accountEnabled?: boolean;
      syncEnabled?: boolean;
    }): Promise<AccountPublicState>;
    updateProfile(patch: { display_name?: string }): Promise<AccountPublicState>;
    onState(cb: (state: AccountPublicState) => void): () => void;
  };
  browser: import('../shared/site-browser').SiteBrowserBridge;
  repair: {
    /** Cached for a short TTL; `refresh` rescans for CLIs installed since. */
    list(options?: { refresh?: boolean }): Promise<RepairAgentInfo[]>;
    getState(): Promise<RepairAgentState>;
    chooseWorkspace(): Promise<RepairAgentState>;
    start(request: RepairAgentRunRequest): Promise<{ sessionId: string }>;
    stop(): Promise<RepairAgentState>;
    translate(request: DubAgentTranslationRequest): Promise<DubAgentTranslationResult>;
    /** Who speaks each quote of a story passage. Stopped by `stopTranslation`. */
    cast(request: StoryCastAgentRequest): Promise<StoryCastAgentResult>;
    stopTranslation(): Promise<void>;
    onTranslationEvent(callback: (event: { requestId: string; text: string }) => void): () => void;
    onEvent(callback: (event: RepairAgentEvent) => void): () => void;
  };
  permissions: {
    getState(): Promise<NativePermissions>;
    openSettings(kind: 'microphone' | 'accessibility'): Promise<boolean>;
  };
  /** Recording a voice reference from system audio (#4707). */
  recording?: {
    /** `supported`, or why loopback is unavailable on this computer. */
    systemAudioSupport(): Promise<SystemAudioSupport>;
    /** The Settings opt-in (off by default); main refuses capture while it is off. */
    getSystemAudioEnabled(): Promise<boolean>;
    setSystemAudioEnabled(enabled: boolean): Promise<boolean>;
    /** Allows the next system-audio capture request; false while off or unsupported. */
    armSystemAudio(): Promise<boolean>;
  };
  updates: {
    getState(): Promise<UpdateState>;
    check(): Promise<UpdateState>;
    download(): Promise<UpdateState>;
    dismiss(): Promise<UpdateState>;
    setChannel(channel: UpdateChannel): Promise<UpdateState>;
    setAutoDownload(enabled: boolean): Promise<UpdateState>;
    later(): Promise<UpdateState>;
    install(): Promise<void>;
    listReleases(): Promise<UpdateReleaseInfo[]>;
    onState(cb: (state: UpdateState) => void): () => void;
  };
  maintenance: {
    scanReset(): Promise<ResetScope[]>;
    purgeReset(scopes: string[]): Promise<ResetReport>;
    chooseDataDirectory(): Promise<DataDirectorySelection | null>;
    relocateDataDirectory(authorization: string): Promise<DataRelocationResult>;
    onRelocationProgress(cb: (stage: DataRelocationStage) => void): () => void;
    scanUninstall(): Promise<UninstallTarget[]>;
    purgeUninstall(includeModels: boolean): Promise<{ scheduled: true; size_bytes: number }>;
  };
  watch: {
    pick(): Promise<WatchSelection | null>;
    scan(token: string): Promise<WatchEntry[]>;
    enqueue(request: WatchUpload): Promise<void>;
    stop(token: string): Promise<void>;
  };
  /** The `voicestudio` terminal command (macOS and Linux direct downloads). */
  terminal: {
    status(): Promise<TerminalCommandStatus>;
    /** Explicit user action: add ~/.local/bin to the user's shell profiles. */
    addToPath(): Promise<TerminalCommandStatus>;
  };
  app: {
    /** From the root package.json via __APP_VERSION__ / extraMetadata. */
    version: string;
    platform: NodeJS.Platform;
    isDev: boolean;
    onNavigate(callback: (path: string) => void): () => void;
    /** Native fullscreen state (macOS hides the traffic lights there); the callback fires on every change. */
    isFullScreen(): Promise<boolean>;
    onFullScreen(callback: (fullscreen: boolean) => void): () => void;
    /** Whether closing the window hides it to the system tray instead of quitting (off by default). */
    getCloseToTray(): Promise<boolean>;
    setCloseToTray(enabled: boolean): Promise<boolean>;
    onPersistenceFlush(callback: () => void | Promise<void>): () => void;
    /** Translated text for the question asked when quitting would stop running work. */
    setQuitGuardLabels?(labels: {
      title: string;
      message: string;
      detail: string;
      quit: string;
      keep: string;
    }): Promise<void>;
  };
  backend: {
    getStatus(): Promise<BackendStatus>;
    acknowledgeCrash(): Promise<NativeCrashRecord | undefined>;
    /** Subscribe to status changes. Returns an unsubscribe function. */
    onStatus(cb: (status: BackendStatus) => void): () => void;
    /** Kill (if managed) and relaunch the backend. */
    restart(): Promise<void>;
    /** Store CPU as the compute device and restart a crashed local engine. */
    restartOnCpu?(): Promise<void>;
    setupRuntime(): Promise<void>;
    cleanSetupRuntime(): Promise<void>;
    setupRuntimeOnCpu(): Promise<void>;
    /** Forget a CPU build saved by an earlier setup and detect the build again (#4730). */
    useDetectedBuild?(): Promise<void>;
    setRuntimeRegion(region: RuntimeRegion): Promise<RuntimeRegion>;
    chooseRuntimeLocation(title: string): Promise<RuntimeLocation | null>;
    useDefaultRuntimeLocation(): Promise<RuntimeLocation>;
    getPythonRuntime(): Promise<{
      selection: { pythonPath: string } | null;
      overrideActive: boolean;
    }>;
    choosePythonRuntime(title?: string): Promise<{
      ok: boolean;
      canceled?: boolean;
      pythonPath?: string;
      version?: string;
      missingModules?: string[];
      detail?: string;
      token?: string;
      repairPlan?: PythonRepairPlan;
    }>;
    confirmPythonRuntime(token: string): Promise<{
      ok: boolean;
      pythonPath: string;
      version?: string;
      missingModules?: string[];
      detail?: string;
      repairPlan?: PythonRepairPlan;
    }>;
    planPythonRepair(selectionToken: string): Promise<{
      ok: boolean;
      pythonPath: string;
      version?: string;
      missingModules?: string[];
      detail?: string;
      repairToken?: string;
      repairPlan?: PythonRepairPlan;
    }>;
    installPythonRepair(request: {
      token: string;
      pythonPath: string;
      packages: string[];
      /** Translated native confirmation labels; the plan itself comes from main. */
      dialog?: { title: string; message: string; install: string; cancel: string };
    }): Promise<{
      ok: boolean;
      pythonPath: string;
      version?: string;
      missingModules?: string[];
      detail?: string;
      installed: boolean;
      canceled?: boolean;
      token?: string;
      repairToken?: string;
      repairPlan?: PythonRepairPlan;
      outputTail?: string;
    }>;
    onPythonRepairProgress(
      callback: (event: { text: string; stream: 'stdout' | 'stderr' }) => void,
    ): () => void;
    useManagedPython(): Promise<{ ok: boolean }>;
    discoverPythonRuntimes(): Promise<PythonDiscoveryResult>;
    useDiscoveredPythonRuntime(pythonPath: string): Promise<{
      ok: boolean;
      pythonPath: string;
      version?: string;
      missingModules?: string[];
      detail?: string;
      token?: string;
      repairPlan?: PythonRepairPlan;
    }>;
    getConnection(): Promise<BackendConnection>;
    getHostSnapshot(): Promise<HostSnapshotLike>;
    getSetupDiagnostics(): Promise<string>;
    checkSetupConnection(): Promise<SetupConnectionCheck>;
    testRemote(input: { url: string; apiKey: string }): Promise<RemoteBackendProbe>;
    useRemote(input: { url: string; apiKey: string }): Promise<RemoteBackendProbe>;
    useLocal(): Promise<BackendConnection>;
    websocketUrl(path: '/ws/transcribe' | '/ws/events' | '/ws/tts'): Promise<string>;
  };
  capture: {
    phase(
      session: number,
      phase: 'starting' | 'recording' | 'transcribing' | 'done' | 'error',
    ): Promise<void>;
    getShortcut(): Promise<{
      accelerator: string;
      active: boolean;
      error?: string;
    }>;
    /** Read-only notification from an enabled native shortcut press, never a tray action. */
    onShortcutPressed(callback: (accelerator: string) => void): () => void;
    setShortcut(
      accelerator: string,
    ): Promise<{ accelerator: string; active: boolean; error?: string }>;
    syncPreferences(prefs: {
      enabled: boolean;
      mode: 'hold' | 'toggle';
    }): Promise<{ accelerator: string; active: boolean; error?: string }>;
    ready(): Promise<void>;
    accept(session: number): Promise<void>;
    deliver(session: number, sequence: number, text: string): Promise<'inserted' | 'copied'>;
    finish(session: number): Promise<void>;
    cancel(session: number | null): Promise<void>;
    stop(): Promise<void>;
    /** Recorder only: restore the full-size window when a compact overlay must show a result. */
    expand(): Promise<void>;
    /** Main window only: show the compact level-meter overlay for press-and-hold dictation. */
    setCompact(compact: boolean): Promise<void>;
    labels(labels: {
      show: string;
      start: string;
      stop: string;
      settings: string;
      exit: string;
    }): Promise<void>;
    onEvent(
      callback: (event: {
        session: number;
        action: 'start' | 'stop' | 'cancel';
        compact?: boolean;
      }) => void,
    ): () => void;
  };
  files: {
    authorizeMediaTool(kind: 'ffmpeg' | 'ffprobe'): Promise<AuthorizedPathSelection | null>;
    /** Authorize a chosen model cache directory, or the platform default when reset is true. */
    authorizeModelsDirectory(reset?: boolean): Promise<AuthorizedPathSelection | null>;
    chooseEngineModelDirectory(
      engineId: 'omnivoice' | 'mlx-audio',
    ): Promise<AuthorizedPathSelection | null>;
    extractScript(input: { name: string; data: Uint8Array }): Promise<string>;
    /** Native "Save as…" for a generated take: main fetches the URL and writes the file. */
    saveAudio(req: SaveAudioRequest): Promise<SaveAudioResult>;
    saveData(req: SaveDataRequest): Promise<SaveAudioResult>;
    /** Reveal an absolute path in Finder / Explorer / file manager. */
    revealPath(path: string): Promise<void>;
    /** Open an absolute path or URL with the OS default handler. */
    openExternal(url: string): Promise<void>;
  };
  window: {
    minimize(): void;
    toggleMaximize(): void;
    close(): void;
    onMaximizedChange(cb: (maximized: boolean) => void): () => void;
    isMaximized(): Promise<boolean>;
  };
}

declare global {
  interface Window {
    voicestudio: VoiceStudioBridge;
  }
}

export {};
