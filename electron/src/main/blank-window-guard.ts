import type { BrowserWindow } from 'electron';
import { matchLocale } from '../renderer/src/i18n/locale-match';
import { isTrustedRenderer } from './trusted-renderer';

const FIRST_CHECK_MS = 12_000;
const RETRY_BASE_MS = 6_000;
const HEARTBEAT_MS = 30_000;
const PROBE_TIMEOUT_MS = 4_000;
const MAX_RELOADS = 3;
export const BLANK_CACHE_REPAIR_URL = 'app://voicestudio/__renderer-cache-repair';

type FallbackCopy = { title: string; retry: string };

declare const __BLANK_WINDOW_LOCALES__: Record<string, FallbackCopy>;
const FALLBACK_COPY = __BLANK_WINDOW_LOCALES__;

export function fallbackLocale(locale: string): string {
  return matchLocale(locale, Object.keys(FALLBACK_COPY)) ?? 'en';
}

export function localizedFallbackCopy(locale: string): FallbackCopy {
  return FALLBACK_COPY[fallbackLocale(locale)] || FALLBACK_COPY.en;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

// A data: page cannot load the bundled Inter webfont, and a user-installed font
// named "Inter" can be a broken/symbol-encoded face (#4478), so use system UI
// fonts only.
export function blankFallbackUrl(locale: string): string {
  const copy = localizedFallbackCopy(locale);
  const html = `<!doctype html><html lang="${escapeHtml(fallbackLocale(locale))}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>VoiceStudio</title><style>html{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#150f19;color:#f7eef7;font:15px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif}.card{width:min(28rem,calc(100vw - 3rem));padding:2.5rem;text-align:center;border:1px solid #ffffff18;border-radius:1.5rem;background:#ffffff08;box-shadow:0 24px 80px #0008}.mark{display:grid;place-items:center;width:3.5rem;height:3.5rem;margin:0 auto 1.25rem;border-radius:1rem;background:#d20a681c;color:#ff5aa5;font-size:1.75rem}h1{margin:0 0 1.5rem;font-size:1.25rem}button{border:1px solid #ffffff1f;border-radius:.75rem;background:#c70a60;color:white;padding:.7rem 1.15rem;font:inherit;font-weight:650;cursor:pointer}button:hover{background:#df1672}</style></head><body><main class="card" dir="auto"><div class="mark" aria-hidden="true">⌁</div><h1>${escapeHtml(copy.title)}</h1><button type="button" onclick="location.replace('${BLANK_CACHE_REPAIR_URL}')">${escapeHtml(copy.retry)}</button></main></body></html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

async function hasRenderedRoot(win: BrowserWindow): Promise<boolean> {
  if (win.isDestroyed() || win.webContents.isDestroyed()) return true;
  let timeout: NodeJS.Timeout | undefined;
  try {
    return await Promise.race([
      win.webContents.executeJavaScript(
        "Boolean(document.getElementById('root')?.childElementCount)",
        true,
      ),
      new Promise<false>((resolve) => {
        timeout = setTimeout(() => resolve(false), PROBE_TIMEOUT_MS);
      }),
    ]);
  } catch {
    return false;
  } finally {
    if (timeout) clearTimeout(timeout);
  }
}

export function installBlankWindowGuard(
  win: BrowserWindow,
  appUrl: string,
  locale: string,
  devOrigin?: string,
  repairCacheAndRelaunch?: () => Promise<void>,
): () => void {
  // Keep the EventEmitter reference while the window is alive. Electron's
  // `win.webContents` getter itself throws after the native window is gone.
  const contents = win.webContents;
  let timer: NodeJS.Timeout | undefined;
  let reloads = 0;
  let stopped = false;
  let showingFallback = false;
  let repairRunning = false;
  // Bumped whenever a main-frame navigation starts or commits, so a DOM probe
  // that began on an older page can never trigger recovery for a newer one.
  let generation = 0;

  const recoveryUrl = () => {
    try {
      const current = contents.getURL();
      if (!isTrustedRenderer(current, devOrigin)) return appUrl;
      // The router stores the workspace in the hash. Keep that route while
      // loading the known app document, so recovery does not send a working
      // Stories/Audiobook session back to Home.
      const target = new URL(appUrl);
      target.hash = new URL(current).hash;
      return target.href;
    } catch {
      return appUrl;
    }
  };

  const schedule = (delay: number) => {
    if (stopped || win.isDestroyed()) return;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = undefined;
      void inspect();
    }, delay);
  };
  const inspect = async () => {
    if (stopped || showingFallback || win.isDestroyed()) return;
    const probed = generation;
    const rendered = await hasRenderedRoot(win);
    if (stopped || win.isDestroyed() || contents.isDestroyed()) return;
    if (probed !== generation) {
      // Stale result from a superseded page. A committed navigation reschedules
      // itself; re-arm only if nothing is pending (e.g. the navigation failed).
      if (!timer && !showingFallback) schedule(RETRY_BASE_MS);
      return;
    }
    if (rendered) {
      reloads = 0;
      schedule(HEARTBEAT_MS);
      return;
    }
    reloads += 1;
    if (reloads <= MAX_RELOADS) {
      console.warn(`[window] empty renderer; reload ${reloads}/${MAX_RELOADS}`);
      void win.loadURL(recoveryUrl()).catch(() => {});
      schedule(RETRY_BASE_MS * reloads);
      return;
    }
    showingFallback = true;
    console.error('[window] renderer remained empty; showing built-in recovery');
    void win.loadURL(blankFallbackUrl(locale)).catch(() => {});
  };
  const navigationStarted = (
    details: Electron.Event<Electron.WebContentsDidStartNavigationEventParams>,
  ) => {
    if (details.isMainFrame && !details.isSameDocument) generation += 1;
  };
  const loaded = (_event: Electron.Event, url: string) => {
    generation += 1;
    if (!isTrustedRenderer(url, devOrigin)) return;
    const manualRecovery = showingFallback;
    showingFallback = false;
    if (manualRecovery) reloads = 0;
    schedule(reloads ? RETRY_BASE_MS * reloads : FIRST_CHECK_MS);
  };
  const closed = () => stop();
  const repairRequested = (event: Electron.Event, url: string) => {
    if (url !== BLANK_CACHE_REPAIR_URL) return;
    event.preventDefault();
    if (!showingFallback || repairRunning || !repairCacheAndRelaunch) return;
    repairRunning = true;
    void repairCacheAndRelaunch().catch((error) => {
      repairRunning = false;
      console.error('[window] renderer cache repair failed', error);
    });
  };
  const stop = () => {
    if (stopped) return;
    stopped = true;
    if (timer) clearTimeout(timer);
    if (!contents.isDestroyed()) {
      contents.off('did-start-navigation', navigationStarted);
      contents.off('did-navigate', loaded);
      contents.off('will-navigate', repairRequested);
    }
    win.off('closed', closed);
  };

  contents.on('did-start-navigation', navigationStarted);
  contents.on('did-navigate', loaded);
  contents.on('will-navigate', repairRequested);
  win.on('closed', closed);
  schedule(FIRST_CHECK_MS);
  return stop;
}
