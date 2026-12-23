/**
 * Tell the next engine launch that this one was ended on purpose.
 *
 * The engine keeps its own crash markers and retires them in its shutdown
 * hooks, which never run when its process is simply ended: Windows signing
 * out or restarting, or a quit whose `/system/shutdown-intent` call is too
 * slow. A synchronous file write survives both; `backend/core/run_end.py`
 * reads it. An engine that died by itself is never listed.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { renameSyncWithRetry } from './rename-retry';

export const RUN_ID_ENV = 'OMNIVOICE_RUN_ID';
export const ENDED_RUNS_ENV = 'OMNIVOICE_ENDED_RUNS';
const KEPT_RUNS = 4;

export interface BackendRun {
  id: string;
  child: { exitCode: number | null; signalCode: NodeJS.Signals | null };
}

export function recordEndedRun(
  file: string,
  run: BackendRun | null,
  current: unknown,
  stage: string,
): void {
  // Only the live engine this app launched. One that already exited, or that
  // stopped answering, stays on record as a failure.
  if (!run || run.child !== current || stage === 'unresponsive') return;
  if (run.child.exitCode !== null || run.child.signalCode !== null) return;
  try {
    let ended: unknown = [];
    try {
      ended = JSON.parse(readFileSync(file, 'utf8'));
    } catch {
      /* absent or unreadable: start a new list */
    }
    const ids = (Array.isArray(ended) ? ended : []).filter((id) => id !== run.id);
    const temporary = `${file}.tmp`;
    writeFileSync(temporary, JSON.stringify([...ids, run.id].slice(-KEPT_RUNS)), { mode: 0o600 });
    renameSyncWithRetry(temporary, file);
  } catch {
    // Best effort: ending the app must never fail on bookkeeping.
  }
}
