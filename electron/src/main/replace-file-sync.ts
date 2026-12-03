import { randomUUID } from 'node:crypto';
import { closeSync, fsyncSync, openSync, rmSync, writeSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { renameSyncWithRetry, type RenameSyncRetryOptions } from './rename-retry';

/**
 * Tuning knobs so a test needs neither a real filesystem failure nor a real wait.
 */
export interface ReplaceFileSyncOptions {
  /** POSIX permission bits on the new file. Defaults to owner-only. */
  mode?: number;
  /** Retry tuning for the replacing rename; a test injects a locked or failed one here. */
  rename?: RenameSyncRetryOptions;
  /** Injected `writeSync`, so a test can simulate a short write. */
  write?: typeof writeSync;
}

/**
 * Replace `path` with `data` without ever leaving it partial.
 *
 * `writeFileSync(path, data)` truncates first, so a crash, a full disk, or a
 * failed write during the save leaves the previous settings file empty or cut in
 * half — and every reader in this app treats a parse failure as "unset". That
 * turns a transient disk error into silently lost preferences (close-to-tray
 * turning itself off, background update downloads switching back on).
 *
 * The bytes go to a hidden sibling first, are flushed, and only then replace the
 * destination by rename, so the file a reader sees is either the old document or
 * the complete new one. `replaceFile` does the same asynchronously; this is the
 * synchronous twin for callers that cannot await (settings writes on the main
 * process, matching `token-store.save`).
 */
export function replaceFileSync(
  path: string,
  data: string,
  options: ReplaceFileSyncOptions = {},
): void {
  const temporary = join(dirname(path), `.${basename(path)}.${randomUUID()}.partial`);
  const mode = options.mode ?? 0o600;
  const write = options.write ?? writeSync;
  try {
    const handle = openSync(temporary, 'wx', mode);
    try {
      // writeSync may write fewer bytes than asked (full disk, signals); a
      // single call would publish truncated JSON, so loop until all is written.
      const bytes = Buffer.from(data, 'utf8');
      for (let written = 0; written < bytes.length;) {
        const count = write(handle, bytes, written, bytes.length - written, null);
        if (count <= 0) throw new Error(`short write to ${temporary}`);
        written += count;
      }
      fsyncSync(handle);
    } finally {
      closeSync(handle);
    }
    renameSyncWithRetry(temporary, path, options.rename);
  } catch (error) {
    // The destination was never touched, so the previous document still stands.
    rmSync(temporary, { force: true });
    throw error;
  }
}
