import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';

export async function forceAndWaitForExit(child, app, kill, signal) {
  const stopped = Promise.all([
    once(child, 'exit', { signal }),
    once(app, 'close', { signal }),
  ]);
  let killError;
  try { kill(); } catch (error) { killError = error; }
  // taskkill can lose a race to an exiting renderer and return nonzero even
  // though it stopped the tree. The observed exits decide; a live process still
  // times out, preserving the command failure for diagnosis.
  try { await stopped; } catch (error) { throw killError ?? error; }
}

/**
 * Lets go of an app that has closed. A helper process it left behind keeps the app's
 * output open, and the test runner then waits for it forever after its last test.
 */
export function releaseClosedApp(child) {
  if (process.platform !== 'win32') {
    // Playwright starts the app as the leader of its own process group.
    try { process.kill(-child.pid, 'SIGKILL'); } catch { /* Nothing was left. */ }
  }
  for (const stream of child.stdio ?? []) stream?.destroy();
  child.unref();
}

/** Closes the app, then lets go of it even when closing never finishes. */
export async function closeAndRelease(app, child, limitMs = 30_000) {
  const timer = new AbortController();
  // Closing waits for the app's output to end, which a helper left behind prevents.
  await Promise.race([
    app.close().catch(() => {}),
    delay(limitMs, undefined, { signal: timer.signal }).catch(() => {}),
  ]);
  timer.abort();
  releaseClosedApp(child);
}
