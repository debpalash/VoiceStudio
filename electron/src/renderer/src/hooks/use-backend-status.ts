import { useSyncExternalStore } from 'react';
import { onlineManager } from '@tanstack/react-query';
import { isBackendReachable } from '@shared/utils/backendStage';
import { noteBackendStage } from '@/lib/status-polling';
import { DEFAULT_BACKEND_PORT } from '@shared/app-config';

// Derived from the global `Window.voicestudio` declaration (src/preload/index.d.ts,
// included by tsconfig.web.json) rather than imported by path: with
// allowImportingTsExtensions a `.d.ts` import resolves to the preload's `.ts`
// source, which the renderer project must not compile.
export type VoiceStudioBridge = Window['voicestudio'];
export type BackendStatus = Awaited<ReturnType<VoiceStudioBridge['backend']['getStatus']>>;
export type BackendStage = BackendStatus['stage'];

// The `ready`/`unresponsive` policy lives in shared/utils/backendStage so the
// main process, the shared client and the renderer cannot drift apart on what
// a stage means for an in-flight request. Re-exported here because nearly every
// readiness consumer already reads this module.
export { isBackendReachable, isBackendBusy } from '@shared/utils/backendStage';

/** Used when the bridge is absent (vitest, a plain browser tab): behave as if the backend is up. */
export const FALLBACK_BACKEND_STATUS: BackendStatus = {
  stage: 'ready',
  baseUrl: '',
  port: DEFAULT_BACKEND_PORT,
  managed: false,
  remote: false,
  elapsedMs: 0,
  logTail: [],
};

function bridge(): VoiceStudioBridge['backend'] | null {
  if (typeof window === 'undefined') return null;
  const api = (window as { voicestudio?: VoiceStudioBridge }).voicestudio;
  return api?.backend ?? null;
}

const nativeBackend = bridge();
let current: BackendStatus = nativeBackend
  ? { ...FALLBACK_BACKEND_STATUS, stage: 'attaching' }
  : FALLBACK_BACKEND_STATUS;
let browserOnline = typeof navigator === 'undefined' || navigator.onLine !== false;

/** Local requests need a live backend; remote requests also need a connection. */
function backendRequestsAvailable(): boolean {
  return isBackendReachable(current.stage) && (!current.remote || browserOnline);
}

// Hold desktop requests until the supervisor is ready. Internet events must
// never pause local saves or bypass startup/crash handling; remote connections
// retain browser connectivity gating as well as supervisor readiness.
if (nativeBackend) {
  onlineManager.setEventListener((setOnline) => {
    const online = () => {
      browserOnline = true;
      setOnline(backendRequestsAvailable());
    };
    const offline = () => {
      browserOnline = false;
      setOnline(backendRequestsAvailable());
    };
    window.addEventListener('online', online);
    window.addEventListener('offline', offline);
    return () => {
      window.removeEventListener('online', online);
      window.removeEventListener('offline', offline);
    };
  });
  onlineManager.setOnline(false);
}
let revision = 0;
const listeners = new Set<() => void>();
let bridgeUnsubscribe: (() => void) | null = null;

// An install can log hundreds of lines a second, and each one arrives as a full
// status. Redrawing for every line left the screen up to half a minute behind.
const LOG_REDRAW_MS = 100;
let lastNotified = Number.NEGATIVE_INFINITY;
let pendingNotify: ReturnType<typeof setTimeout> | null = null;

function notifyListeners(): void {
  if (pendingNotify !== null) clearTimeout(pendingNotify);
  pendingNotify = null;
  lastNotified = performance.now();
  for (const listener of listeners) listener();
}

/**
 * Whether only the log moved on, with the clock and progress counters that follow
 * it. A line can repeat the last one, so its text cannot decide.
 */
function addsOnlyLogLines(before: BackendStatus, after: BackendStatus): boolean {
  const rest = ({
    logTail: _log,
    elapsedMs: _elapsed,
    setupProgress: _progress,
    ...others
  }: BackendStatus) => JSON.stringify(others);
  return (
    after.logTail.length > 0 &&
    // A log that shrank or a clock that moved back belongs to a new run.
    after.logTail.length >= before.logTail.length &&
    after.elapsedMs >= before.elapsedMs &&
    rest(before) === rest(after)
  );
}

function publish(status: BackendStatus): void {
  const logOnly = addsOnlyLogLines(current, status);
  revision++;
  current = status;
  noteBackendStage(status.stage);
  if (nativeBackend) onlineManager.setOnline(backendRequestsAvailable());
  // Any other change shows at once; log lines share a redraw, which always reads
  // the newest status.
  const wait = lastNotified + LOG_REDRAW_MS - performance.now();
  if (!logOnly || wait <= 0) notifyListeners();
  else pendingNotify ??= setTimeout(notifyListeners, wait);
}

export function getBackendStatusSnapshot(): BackendStatus {
  return current;
}

export function subscribeBackendStatus(listener: () => void): () => void {
  listeners.add(listener);
  const api = bridge();
  if (api && !bridgeUnsubscribe) {
    bridgeUnsubscribe = api.onStatus(publish);
    // Seed with the current state: the stage may have changed before the
    // first subscriber mounted, and a late-mounted hook must not sit on the
    // fallback until the next transition.
    const snapshotRevision = revision;
    api
      .getStatus()
      .then((status) => {
        if (bridgeUnsubscribe && revision === snapshotRevision) publish(status);
      })
      .catch(() => {});
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && bridgeUnsubscribe) {
      bridgeUnsubscribe();
      bridgeUnsubscribe = null;
      if (pendingNotify !== null) clearTimeout(pendingNotify);
      pendingNotify = null;
      revision++;
    }
  };
}

function getServerSnapshot(): BackendStatus {
  return FALLBACK_BACKEND_STATUS;
}

export function useBackendStatus(): BackendStatus {
  return useSyncExternalStore(subscribeBackendStatus, getBackendStatusSnapshot, getServerSnapshot);
}
