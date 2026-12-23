import { logStartup } from './startup-log';
import {
  decideTerminalStop,
  decideWindowClose,
  needsRestore,
  readCloseToTray,
  saveCloseToTray,
  WindowUse,
} from './close-behavior';
import { createTrayIcon } from './tray-icon';
import { MAC_TRAFFIC_LIGHTS } from '../shared/utils/windowChrome';
import { installWatchFolders } from './watch-folders';
import { installNativeCapture } from './native-capture';
import { isTrustedRenderer } from './trusted-renderer';
import { dirname, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Menu,
  nativeImage,
  powerSaveBlocker,
  powerMonitor,
  session,
  shell,
  Tray,
} from 'electron';
import { createSleepGuard } from './sleep-guard';
import { electronApp, is, optimizer } from '@electron-toolkit/utils';
import { BackendSupervisor, backendRoot, setBackendOnlyEnv } from './backend';
import { DiagnosticReports } from './diagnostics';
import {
  DiagnosticStatusObserver,
  installDiagnosticProcessCapture,
  captureProcessGone,
} from './diagnostics-capture';
import { registerDiagnosticIpc } from './diagnostics-ipc';
import { runDiagnosticOperation } from './diagnostic-operation';
import { applySavedTorchVariant } from './torch-choice';
import { assertTrustedMainFrame, registerIpc, wireWindowMaximizeEvents } from './ipc';
import { APP_ORIGIN, installAppProtocol, registerAppScheme } from './protocol';
import { electronProxyPort, startDevBackendProxy } from './dev-backend-proxy';
import { DesktopUpdater, registerUpdateIpc } from './updater';
import {
  busyForQuit,
  createQuitGuard,
  DEFAULT_QUIT_GUARD_LABELS,
  parseQuitGuardLabels,
  type QuitGuardLabels,
} from './quit-guard';
import { scheduleUpdateChecks } from './update-schedule';
import { registerRepairAgents } from './repair-agents';
import { installRendererPermissions } from './media-permissions';
import {
  configureSystemAudio,
  readSystemAudioEnabled,
  setSystemAudioEnabled,
  systemAudioSupport,
} from './system-audio';
import { installBlankWindowGuard } from './blank-window-guard';
import { shouldOpenDevTools } from './devtools-policy';
import {
  installMainProcessErrorHandlers,
  MainErrorJournal,
  observeMainProcessTask,
} from './main-error-journal';
import {
  activateLiveWindow,
  isLiveWindow,
  sendToLiveWindow,
  showOnFirstPaint,
} from './window-safety';
import { startAccount } from './account';
import { installAppIdentity, installMacApplicationMenu } from './app-identity';
import { APP_ID, PRODUCT_NAME } from '../../../config/app-config.mjs';
import { restoreSecurityScopedDirectories } from './security-scoped-files';
import { mkdirSync } from 'node:fs';
import { homedir, userInfo } from 'node:os';
import { terminalMeetingDirectory } from './distribution';
import {
  addTerminalCommandToPath,
  setUpTerminalCommand,
  terminalCommandStatus,
  type TerminalCommandOptions,
} from './terminal-command';
import {
  clearDiscovery,
  IdleShutdown,
  idleShutdownMs,
  parseLaunchIntent,
  relaunchArguments,
  writeDiscovery,
  type BackendActivity,
  type LaunchIntent,
} from './headless';
import { devInstanceFile, recordDevInstance, waitForPreviousDevInstance } from './dev-lock-handoff';

// Packaged GUI launches can inherit a short-lived terminal pipe. When that
// launcher exits, diagnostic console writes emit EPIPE asynchronously and can
// otherwise take down the healthy Electron main process. In-app log rings keep
// the same backend events, so a closed stdout/stderr sink is safe to ignore.
process.stdout?.on('error', () => {});
process.stderr?.on('error', () => {});

const here = dirname(fileURLToPath(import.meta.url));
const PRELOAD_PATH = join(here, '../preload/index.mjs');
const RENDERER_DIR = join(here, '../renderer');

// Neutral startup surface; transparent caption controls follow the CSS title bar.
const BACKGROUND = '#0a0a0a';
const OVERLAY = { color: '#00000000', symbolColor: '#737373', height: 52 };

logStartup('main module loaded');
installAppIdentity(app);
registerAppScheme();

const mainErrors = new MainErrorJournal(
  join(app.getPath('userData'), 'main-process-errors.json'),
  __APP_VERSION__,
);
installMainProcessErrorHandlers(mainErrors);

let mainWindow: BrowserWindow | null = null;
let closeWatch: (() => void) | null = null;
let supervisor: BackendSupervisor | null = null;
let quitting = false;
// Set when the OS ends the session (Windows log off or shutdown).
let sessionEnding = false;
// Settings → General → keep running in the system tray when the window is closed.
let closeToTray = readCloseToTray(app.getPath('userData'));
let tray: Tray | null = null;
// Hidden-to-tray state and pending closes; see WindowUse.
const windowUse = new WindowUse();
let closeCapture: (() => void) | null = null;
let closeDevProxy: (() => Promise<void>) | null = null;
let closeUpdates: (() => void) | null = null;
let closeRepairAgents: (() => void) | null = null;
let closeAccount: (() => void) | null = null;
let closeDirectoryScopes: (() => void) | null = null;
let quitPreparation: Promise<void> | null = null;
let diagnostics: DiagnosticReports | null = null;
// False for quits that must not install a downloaded update: a relaunch, or
// the uninstall exit. Read when the updater is torn down.
let installUpdateOnQuit = true;
// An update the user chose to install now: they were already asked about running work.
let updateInstalling: () => boolean = () => false;
let quitGuardLabels: QuitGuardLabels = DEFAULT_QUIT_GUARD_LABELS;

// A terminal command starts the app without a window (`--voicestudio-background`); the
// window then opens on demand in this same process (see ./headless.ts).
const launchIntent = parseLaunchIntent(process.argv);
const headlessOwner = launchIntent.headless && !launchIntent.checkUpdates;
let idleShutdown: IdleShutdown | null = null;
let relaunchIntent: LaunchIntent | null = null;
let checkForUpdates: (() => void) | null = null;
let publishedDiscovery = '';
// The Mac App Store build publishes into the group container its sandboxed
// terminal command can read; other builds use userData.
const DISCOVERY_DIR = terminalMeetingDirectory(app.getPath('userData'), userInfo().homedir);
// Records that first-launch terminal setup ran (see setUpTerminalCommand).
const TERMINAL_COMMAND_STATE = 'terminal-command.json';

const PERSISTENCE_FLUSH_REQUEST = 'app:flush-persistence';
const PERSISTENCE_FLUSHED = 'app:persistence-flushed';

async function flushRendererPersistence(): Promise<void> {
  const owner = mainWindow;
  if (!owner || owner.isDestroyed() || owner.webContents.isDestroyed()) return;
  const token = randomUUID();
  await new Promise<void>((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      ipcMain.removeListener(PERSISTENCE_FLUSHED, acknowledge);
      resolve();
    };
    const acknowledge = (event: Electron.IpcMainEvent, received: unknown) => {
      if (event.sender === owner.webContents && received === token) finish();
    };
    const timeout = setTimeout(finish, 2500);
    ipcMain.on(PERSISTENCE_FLUSHED, acknowledge);
    try {
      owner.webContents.send(PERSISTENCE_FLUSH_REQUEST, token);
    } catch {
      finish();
    }
  });
}

/** Tell terminal commands where this app's backend listens. */
function publishDiscovery(): void {
  const backend = supervisor;
  if (!backend || quitPreparation) return;
  const record = {
    schema: 1 as const,
    stage: backend.status.stage,
    url: backend.baseUrl,
    pid: process.pid,
    version: __APP_VERSION__,
    headless: headlessOwner,
    window: windowUse.inUse(isLiveWindow(mainWindow)),
    remote: backend.connection.remote,
  };
  const serialized = JSON.stringify(record);
  if (serialized === publishedDiscovery) return;
  try {
    mkdirSync(DISCOVERY_DIR, { recursive: true });
    writeDiscovery(DISCOVERY_DIR, record);
    publishedDiscovery = serialized;
  } catch (error) {
    // Filesystem errors embed the userData path (and so the account name): log the code only.
    const code = (error as NodeJS.ErrnoException | null)?.code ?? 'unknown';
    console.warn(`[headless] Could not publish the backend address (${code})`);
  }
}

async function readBackendActivity(backend: BackendSupervisor): Promise<BackendActivity | null> {
  // A remote backend is not ours to keep alive; only the clock decides.
  if (backend.connection.remote) return { inflight: 0, busy: [], idle_seconds: Infinity };
  try {
    const response = await fetch(`${backend.baseUrl}/system/activity`, {
      headers: backend.requestHeaders(),
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) return null;
    const body = (await response.json()) as Partial<BackendActivity>;
    return typeof body.inflight === 'number' &&
      Array.isArray(body.busy) &&
      typeof body.idle_seconds === 'number'
      ? (body as BackendActivity)
      : null;
  } catch {
    return null;
  }
}

function terminalCommandOptions(): TerminalCommandOptions {
  return {
    platform: process.platform,
    home: homedir(),
    resources: process.resourcesPath,
    appImage: process.env.APPIMAGE,
    snap: process.env.SNAP,
    sandboxed: Boolean(process.mas),
    path: process.env.PATH,
    shell: process.env.SHELL,
  };
}

async function tearDownNativeResources(): Promise<void> {
  const diagnosticTeardown = diagnostics?.close() ?? Promise.resolve();
  idleShutdown?.stop();
  idleShutdown = null;
  publishedDiscovery = '';
  try {
    clearDiscovery(DISCOVERY_DIR, process.pid);
  } catch {
    /* a stale record is harmless: terminal commands verify the backend */
  }
  closeWatch?.();
  closeWatch = null;
  closeCapture?.();
  closeCapture = null;
  closeUpdates?.();
  closeUpdates = null;
  closeRepairAgents?.();
  closeRepairAgents = null;
  closeAccount?.();
  closeAccount = null;
  tray?.destroy();
  tray = null;
  const proxyTeardown = closeDevProxy?.() ?? Promise.resolve();
  closeDevProxy = null;
  await Promise.allSettled([
    supervisor?.shutdown() ?? Promise.resolve(),
    proxyTeardown,
    diagnosticTeardown,
  ]);
  closeDirectoryScopes?.();
  closeDirectoryScopes = null;
}

function beginOrderlyQuit(flushPersistence = true): Promise<void> {
  if (quitPreparation) return quitPreparation;
  // An installer asks the app to close and force-kills it shortly after: an
  // orderly quit is not a crash even if the renderer flush outlasts that.
  diagnostics?.endSession();
  supervisor?.endBackendRun();
  quitPreparation = (async () => {
    if (flushPersistence) await flushRendererPersistence();
    const teardown = tearDownNativeResources();
    const timeout = new Promise<void>((resolve) => setTimeout(resolve, 5000));
    await Promise.race([teardown, timeout]);
    quitting = true;
    if (relaunchIntent) {
      // A launch arrived while this instance was stopping: start it afresh.
      // An AppImage's mount disappears with this process, so relaunch the image.
      // Keep this process's profile and launcher switches (e.g. Snap's --no-sandbox).
      const args = relaunchArguments(relaunchIntent, process.argv);
      app.relaunch(process.env.APPIMAGE ? { execPath: process.env.APPIMAGE, args } : { args });
    }
    app.quit();
  })();
  return quitPreparation;
}

/** Running work a quit would stop (or idle sleep would freeze); null when the engine could not say. */
async function readRunningWork(): Promise<string[] | null> {
  const backend = supervisor;
  if (!backend || !['ready', 'unresponsive'].includes(backend.status.stage)) return [];
  const activity = await readBackendActivity(backend);
  return activity ? busyForQuit(activity) : null;
}

const SLEEP_GUARD_INTERVAL_MS = 30_000;
const sleepGuard = createSleepGuard({
  readBusy: readRunningWork,
  blocker: powerSaveBlocker,
  log: (message) => console.log(message),
});

const confirmQuitWithRunningWork = createQuitGuard({
  readBusy: readRunningWork,
  confirm: async () => {
    const labels = quitGuardLabels;
    const options: Electron.MessageBoxOptions = {
      type: 'warning',
      title: labels.title,
      message: labels.message,
      detail: labels.detail,
      buttons: [labels.keep, labels.quit],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
    };
    const owner = isLiveWindow(mainWindow) ? mainWindow : null;
    if (owner && !owner.isVisible()) owner.show();
    const { response } = owner
      ? await dialog.showMessageBox(owner, options)
      : await dialog.showMessageBox(options);
    return response === 1;
  },
});

/**
 * A quit the user asked for (Cmd+Q, the tray, closing the last window). It
 * asks first when the engine is running work; quits from an OS shutdown, an
 * update install the user already confirmed, or one already under way do not.
 */
function requestUserQuit(): void {
  if (quitPreparation || sessionEnding || updateInstalling()) {
    observeMainProcessTask(beginOrderlyQuit(), mainErrors, 'Orderly quit');
    return;
  }
  observeMainProcessTask(
    (async () => {
      if (await confirmQuitWithRunningWork()) await beginOrderlyQuit();
    })(),
    mainErrors,
    'Orderly quit',
  );
}

function brandIconPath(file: string): string {
  return app.isPackaged
    ? join(process.resourcesPath, 'brand', file)
    : join(backendRoot(), 'electron', 'build', 'icons', file);
}

ipcMain.handle('terminal:status', (event) => {
  assertTrustedMainFrame(event, mainWindow);
  return terminalCommandStatus(terminalCommandOptions());
});
ipcMain.handle('terminal:add-to-path', (event) => {
  assertTrustedMainFrame(event, mainWindow);
  return addTerminalCommandToPath(terminalCommandOptions());
});

ipcMain.handle('app:get-close-to-tray', (event) => {
  assertTrustedMainFrame(event, mainWindow);
  return closeToTray;
});
ipcMain.handle('app:set-close-to-tray', (event, enabled: unknown) => {
  assertTrustedMainFrame(event, mainWindow);
  if (typeof enabled !== 'boolean') throw new Error('Invalid close-to-tray setting');
  // Throws when the write fails, so the renderer never sees an unsaved value confirmed.
  saveCloseToTray(app.getPath('userData'), enabled);
  closeToTray = enabled;
  return closeToTray;
});

ipcMain.handle('app:set-quit-guard-labels', (event, raw: unknown) => {
  assertTrustedMainFrame(event, mainWindow);
  const labels = parseQuitGuardLabels(raw);
  if (!labels) throw new Error('Invalid quit dialog labels');
  quitGuardLabels = labels;
});

ipcMain.handle(
  'app:is-fullscreen',
  (event) => {
    const owner = BrowserWindow.fromWebContents(event.sender);
    assertTrustedMainFrame(event, owner);
    return owner?.isFullScreen() ?? false;
  },
);

function createWindow(): BrowserWindow {
  const appUrl =
    is.dev && process.env.ELECTRON_RENDERER_URL
      ? process.env.ELECTRON_RENDERER_URL
      : `${APP_ORIGIN}/index.html`;
  const win = new BrowserWindow({
    icon: brandIconPath(process.platform === 'win32' ? 'icon.ico' : 'icon.png'),
    width: 1280,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    show: false,
    backgroundColor: BACKGROUND,
    titleBarStyle: 'hidden',
    ...(process.platform === 'darwin'
      ? { trafficLightPosition: MAC_TRAFFIC_LIGHTS }
      : { titleBarOverlay: OVERLAY }),
    webPreferences: {
      preload: PRELOAD_PATH,
      contextIsolation: true,
      // ESM preload scripts (electron-vite emits .mjs) require an unsandboxed renderer.
      sandbox: false,
      nodeIntegration: false,
    },
  });

  win.on('enter-full-screen', () => win.webContents.send('app:fullscreen', true));
  win.on('leave-full-screen', () => win.webContents.send('app:fullscreen', false));
  showOnFirstPaint(win);
  win.on('show', () => {
    // Any show (tray, dock, second launch, shortcut) wins over a close still flushing.
    windowUse.show();
    publishDiscovery();
  });
  win.on('session-end', () => {
    // Windows is logging off, shutting down or restarting: never hide the
    // window instead. Windows may end the process as soon as this returns,
    // before the orderly quit runs, so retire the crash markers now.
    sessionEnding = true;
    diagnostics?.endSession();
    supervisor?.endBackendRun();
  });
  win.on('close', (event) => {
    const action = decideWindowClose({
      platform: process.platform,
      headlessOwner,
      quitting,
      quitRequested: sessionEnding || quitPreparation !== null,
      closeToTray,
      trayAvailable: tray !== null,
    });
    if (action === 'allow') return;
    event.preventDefault();
    if (action === 'quit') {
      requestUserQuit();
      return;
    }
    if (action === 'hide') {
      // Hide first, flush after: the renderer stays alive while hidden, and a
      // show that arrives mid-flush (tray click, second launch) is never undone.
      win.hide();
      windowUse.hide();
      publishDiscovery();
      observeMainProcessTask(flushRendererPersistence(), mainErrors, 'Window persistence flush');
      return;
    }
    // Destroy is for a terminal-started app (or macOS), which returns to headless
    // and lets its idle timer decide. A show during the flush cancels it.
    const stillClosing = windowUse.beginClose();
    observeMainProcessTask(
      flushRendererPersistence().finally(() => {
        if (win.isDestroyed() || !stillClosing()) return;
        win.destroy();
      }),
      mainErrors,
      'Window persistence flush',
    );
  });
  win.on('closed', () => {
    if (mainWindow === win) mainWindow = null;
    windowUse.show();
    if (headlessOwner) {
      if (process.platform === 'darwin') app.dock?.hide();
      idleShutdown?.touch();
      publishDiscovery();
      return;
    }
    if (process.platform !== 'darwin' && !quitting) app.quit();
  });
  wireWindowMaximizeEvents(win);
  installBlankWindowGuard(
    win,
    appUrl,
    app.getLocale(),
    process.env.ELECTRON_RENDERER_URL,
    async () => {
      await win.webContents.session.clearCache();
      installUpdateOnQuit = false;
      app.relaunch();
      // The independent fallback has no mounted persistence handler to flush.
      await beginOrderlyQuit(false);
    },
  );

  win.webContents.setWindowOpenHandler(({ url }) => {
    void openOutside(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event, url) => {
    if (isOwnUrl(url)) return;
    event.preventDefault();
    void openOutside(url);
  });

  if (is.dev && process.env.ELECTRON_RENDERER_URL) {
    // The blank-window guard owns bounded renderer recovery; consume the load
    // promise so a transient dev-server/package read failure is not uncaught.
    void win.loadURL(appUrl).catch(() => {});
    if (shouldOpenDevTools()) win.webContents.openDevTools({ mode: 'detach' });
  } else {
    void win.loadURL(appUrl).catch(() => {});
  }
  return win;
}

/** Open (or focus) the window in this process, e.g. for a launch from the menu. */
function showWindow(navigateTo?: string): void {
  if (quitPreparation) return;
  if (!isLiveWindow(mainWindow)) mainWindow = createWindow();
  if (process.platform === 'darwin') void app.dock?.show();
  windowUse.show();
  activateLiveWindow(mainWindow);
  idleShutdown?.touch();
  publishDiscovery();
  const win = mainWindow;
  if (navigateTo && win) {
    const navigate = () => sendToLiveWindow(win, 'app:navigate', navigateTo);
    if (win.webContents.isLoading()) win.webContents.once('did-finish-load', navigate);
    else navigate();
  }
}

/** Act on a later launch of the app, delivered by the single-instance lock. */
function handleLaunch(intent: LaunchIntent): void {
  if (quitPreparation) {
    if (!intent.stop) relaunchIntent = intent;
    return;
  }
  if (intent.stop) {
    // `voicestudio stop` never closes a window the user is working in; one
    // hidden to the tray is not in use, and still flushes its renderer first.
    const stop = decideTerminalStop({
      windowLive: isLiveWindow(mainWindow),
      hiddenToTray: windowUse.hiddenToTray,
    });
    if (stop.quit)
      observeMainProcessTask(beginOrderlyQuit(stop.flush), mainErrors, 'Terminal stop');
    return;
  }
  if (intent.checkUpdates) {
    showWindow('/settings/updates');
    checkForUpdates?.();
    return;
  }
  if (intent.headless) {
    // Another terminal command: already running, so this only counts as use.
    idleShutdown?.touch();
    return;
  }
  showWindow();
}

function isOwnUrl(url: string): boolean {
  const dev = process.env.ELECTRON_RENDERER_URL;
  return isTrustedRenderer(url, dev);
}

async function openOutside(url: string): Promise<void> {
  try {
    const parsed = new URL(url);
    if (
      parsed.protocol === 'http:' ||
      parsed.protocol === 'https:' ||
      parsed.protocol === 'mailto:'
    ) {
      await shell.openExternal(parsed.toString());
    }
  } catch {
    /* unparsable URLs are simply dropped */
  }
}

const singleInstance = process.env.VOICESTUDIO_ALLOW_MULTIPLE_INSTANCES !== '1';
// A dev restart starts the new Electron before the old one has let go of the lock.
const devInstance =
  singleInstance && !app.isPackaged ? devInstanceFile(app.getPath('userData')) : null;
if (devInstance) waitForPreviousDevInstance({ file: devInstance });
if (singleInstance && !app.requestSingleInstanceLock()) {
  logStartup('exiting: another VoiceStudio instance holds the single-instance lock');
  app.quit();
} else if (launchIntent.stop) {
  // `--stop` with nothing running: there is nothing to stop or start.
  logStartup('exiting: --stop with no running instance');
  app.exit(0);
} else {
  if (devInstance) recordDevInstance(devInstance);
  const reports = new DiagnosticReports({
    directory: join(app.getPath('userData'), 'diagnostics'),
    identity: {
      app_version: __APP_VERSION__,
      build_commit: __BUILD_COMMIT__,
      platform:
        ({ win32: 'windows', darwin: 'macos', linux: 'linux' } as Record<string, string>)[
          process.platform
        ] ?? 'unknown',
      arch: process.arch === 'ia32' ? 'x86' : process.arch,
    },
  });
  diagnostics = reports;
  setBackendOnlyEnv({ OMNIVOICE_DIAGNOSTICS_DIR: reports.directory });
  const diagnosticReady = reports.initialize();
  installDiagnosticProcessCapture(reports);
  registerDiagnosticIpc(
    reports,
    (event) => assertTrustedMainFrame(event, mainWindow),
    diagnosticReady,
  );
  const diagnosticStatus = new DiagnosticStatusObserver(reports);
  app.on('render-process-gone', (_event, contents, details) => {
    if (!isLiveWindow(mainWindow) || contents !== mainWindow.webContents) return;
    captureProcessGone(
      reports,
      true,
      details.reason,
      details.exitCode,
      quitting || Boolean(quitPreparation),
    );
  });
  app.on('child-process-gone', (_event, details) => {
    captureProcessGone(
      reports,
      false,
      details.reason,
      details.exitCode,
      quitting || Boolean(quitPreparation),
      details.type,
    );
  });
  let initialized: Promise<void> = Promise.resolve();
  app.on('second-instance', (_event, argv) => {
    const intent = parseLaunchIntent(argv);
    void initialized.then(() => handleLaunch(intent));
  });

  initialized = app
    .whenReady()
    .then(async () => {
      electronApp.setAppUserModelId(APP_ID);
      if (app.isPackaged) {
        try {
          setUpTerminalCommand(
            terminalCommandOptions(),
            join(app.getPath('userData'), TERMINAL_COMMAND_STATE),
          );
        } catch (error) {
          // Only the error code: filesystem messages carry the user's home path.
          console.warn(
            '[terminal-command] Could not set up the terminal command:',
            (error as NodeJS.ErrnoException)?.code ?? 'unknown error',
          );
        }
      }
      if (headlessOwner && process.platform === 'darwin') app.dock?.hide();
      if (process.platform === 'darwin') installMacApplicationMenu(app, Menu, __APP_VERSION__);
      configureSystemAudio(systemAudioSupport(process.platform, process.getSystemVersion()));
      setSystemAudioEnabled(readSystemAudioEnabled(app.getPath('userData')));
      installRendererPermissions(session.defaultSession, process.env.ELECTRON_RENDERER_URL);
      app.on('browser-window-created', (_event, window) => optimizer.watchWindowShortcuts(window));
      closeDirectoryScopes = restoreSecurityScopedDirectories();

      applySavedTorchVariant();
      setInterval(() => void sleepGuard.check(), SLEEP_GUARD_INTERVAL_MS).unref();
      const backend = new BackendSupervisor();
      supervisor = backend;
      console.log(`[supervisor] backend root: ${backendRoot()} (packaged=${app.isPackaged})`);
      backend.subscribe((s) => {
        diagnosticStatus.observe(s);
        const detail = s.message ? ` — ${s.message}` : '';
        console.log(`[supervisor] stage=${s.stage} managed=${s.managed} port=${s.port}${detail}`);
        publishDiscovery();
      });
      installAppProtocol(
        () => backend.baseUrl,
        RENDERER_DIR,
        () => backend.requestHeaders(),
      );
      registerIpc(
        backend,
        () => mainWindow,
        async () => {
          quitting = true;
          installUpdateOnQuit = false;
          await tearDownNativeResources();
          app.exit(0);
        },
        (work) => runDiagnosticOperation(reports, work),
      );
      // Before backend.start(): the backend inherits the token-bridge env.
      closeAccount = await startAccount({
        getMainWindow: () => mainWindow,
        isRemoteBackend: () => backend.connection.remote,
        notifyBackend: async (path) => {
          if (backend.connection.remote) return;
          await fetch(`${backend.baseUrl}${path}`, {
            method: 'POST',
            headers: backend.requestHeaders(),
            signal: AbortSignal.timeout(5000),
          });
        },
      });
      if (is.dev) {
        const proxy = await startDevBackendProxy(
          () => backend.baseUrl,
          () => backend.requestHeaders(),
          electronProxyPort(process.env.VOICESTUDIO_ELECTRON_PROXY_PORT),
          process.env.ELECTRON_RENDERER_URL
            ? [new URL(process.env.ELECTRON_RENDERER_URL).origin]
            : [],
        );
        closeDevProxy = proxy.close;
      }
      const repairAgentsReady = registerRepairAgents(
        backend,
        backendRoot(),
        () => mainWindow,
        () => mainErrors.recent(),
      ).then((close) => {
        if (quitting || quitPreparation) close();
        else closeRepairAgents = close;
      });
      observeMainProcessTask(repairAgentsReady, mainErrors, 'Repair agents');
      // The backend inherits VOICESTUDIO_LLM_AGENT* from this process's env, which
      // registerRepairAgents sets, so Python must not spawn before it settles. The
      // window, tray, updater and watch folders below still overlap with it.
      observeMainProcessTask(
        repairAgentsReady
          .catch(() => undefined)
          .then(() => runDiagnosticOperation(reports, () => backend.start())),
        mainErrors,
        'Backend startup',
      );
      const updater = new DesktopUpdater();
      updateInstalling = () => updater.installingUpdate;
      const closeUpdateIpc = registerUpdateIpc(
        updater,
        () => mainWindow,
        async () => {
          await flushRendererPersistence();
          await tearDownNativeResources();
          quitting = true;
        },
      );
      // 10 s after launch, then every 6 h; a failed check retries after 1 h,
      // doubling back to 6 h.
      const stopUpdateChecks = scheduleUpdateChecks(() => {
        const check = updater.checkInBackground();
        observeMainProcessTask(check, mainErrors, 'Background update check');
        return check;
      });
      checkForUpdates = () =>
        observeMainProcessTask(updater.check(false), mainErrors, 'Terminal update check');
      closeUpdates = () => {
        // A downloaded update installs as the app quits (electron-updater's
        // autoInstallOnAppQuit, on the "quit" event after this teardown).
        updater.prepareForQuit(installUpdateOnQuit);
        stopUpdateChecks();
        closeUpdateIpc();
      };
      if (!headlessOwner) mainWindow = createWindow();
      if (launchIntent.checkUpdates) handleLaunch(launchIntent);
      closeWatch = installWatchFolders(
        () => mainWindow,
        () => backend.baseUrl,
        () => backend.requestHeaders(),
      );
      const icon = nativeImage.createFromPath(brandIconPath('icon-macos.png'));
      if (process.platform === 'darwin') app.dock?.setIcon(icon);
      tray = new Tray(createTrayIcon(brandIconPath('32x32.png')));
      tray.setToolTip(PRODUCT_NAME);
      closeCapture = installNativeCapture(PRELOAD_PATH, tray, () => mainWindow);
      tray.on('click', () => showWindow());
      if (headlessOwner) {
        idleShutdown = new IdleShutdown({
          idleMs: idleShutdownMs(),
          hasWindow: () => isLiveWindow(mainWindow),
          stage: () => backend.status.stage,
          readActivity: () => readBackendActivity(backend),
          onIdle: () => {
            console.log('[headless] No terminal use for the idle period; stopping.');
            observeMainProcessTask(beginOrderlyQuit(false), mainErrors, 'Idle shutdown');
          },
        });
        idleShutdown.start();
      }

      // macOS and Linux announce a shutdown here instead of `session-end`.
      // Quit at once: the running-work question would hold the marker until
      // the system ends the process.
      if (process.platform !== 'win32') {
        powerMonitor.on('shutdown', () => {
          sessionEnding = true;
          diagnostics?.endSession();
          supervisor?.endBackendRun();
          app.quit();
        });
      }

      app.on('activate', () => {
        // A window hidden to the tray is live but not visible.
        if (needsRestore({ live: isLiveWindow(mainWindow), visible: !!mainWindow?.isVisible() }))
          showWindow();
      });
    })
    .catch((error) => {
      // Keep initialization failures out of Node's unhandled-rejection path,
      // while retaining durable evidence for the next launch and repair agent.
      mainErrors.record(error, 'unhandledRejection');
      console.error('[startup] Electron initialization failed', error);
      const savedTo = logStartup(
        `exiting: initialization failed: ${error instanceof Error ? error.stack : String(error)}`,
      );
      if (!headlessOwner) {
        try {
          dialog.showErrorBox(
            `${PRODUCT_NAME} could not start`,
            (() => {
              const detail = error instanceof Error ? error.message : String(error);
              return savedTo
                ? `Startup failed. Details were saved to ${savedTo}`
                : `Startup failed: ${detail.slice(0, 500)}`;
            })(),
          );
        } catch {
          /* no UI available */
        }
      }
      app.exit(1);
    });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin' && !headlessOwner) app.quit();
  });

  // The first pass gives renderer persistence a bounded chance to settle, then
  // tears native resources down. The second pass exits without re-entering.
  app.on('will-quit', () => sleepGuard.release());
  app.on('before-quit', (event) => {
    if (quitting) return;
    event.preventDefault();
    requestUserQuit();
  });
}
