/**
 * Ask before a user's quit stops work the local engine is still doing.
 *
 * Quitting tears the engine down, so a render, dub, batch or model download
 * in progress stopped without a word. Restart-to-update already asks first;
 * an ordinary quit now does too. Quits the user did not start here (an OS
 * shutdown, an installer, a relaunch) never reach this guard.
 */

/** Dialog text, translated by the renderer; English until it reports. */
export interface QuitGuardLabels {
  title: string;
  message: string;
  detail: string;
  quit: string;
  keep: string;
}

export const DEFAULT_QUIT_GUARD_LABELS: QuitGuardLabels = {
  title: 'VoiceStudio',
  message: 'VoiceStudio is still working.',
  detail:
    'Quitting now stops the running tasks. When you open VoiceStudio again, unfinished batches continue and interrupted renders can be resumed.',
  quit: 'Quit anyway',
  keep: 'Keep working',
};

/** Accepts only a complete set of short strings from the renderer. */
export function parseQuitGuardLabels(raw: unknown): QuitGuardLabels | null {
  if (!raw || typeof raw !== 'object') return null;
  const out: Partial<QuitGuardLabels> = {};
  for (const key of Object.keys(DEFAULT_QUIT_GUARD_LABELS) as (keyof QuitGuardLabels)[]) {
    const value = (raw as Record<string, unknown>)[key];
    if (typeof value !== 'string' || !value.trim() || value.length > 500) return null;
    out[key] = value;
  }
  return out as QuitGuardLabels;
}

/**
 * What a quit would stop: the engine's long-running work, plus "requests" while
 * a generation, clone, design or transcription is still being answered (those
 * run inside their request, with no job to register).
 */
export function busyForQuit(activity: { busy: string[]; work_requests?: number }): string[] {
  return activity.work_requests ? [...activity.busy, 'requests'] : activity.busy;
}

export interface QuitGuardDeps {
  /** Names of running work, `[]` when idle, or null when the engine could not say. */
  readBusy(): Promise<string[] | null>;
  /** Shows the question; true means quit. */
  confirm(): Promise<boolean>;
}

/**
 * Resolves true when the quit may go ahead. Concurrent requests (a second
 * Cmd+Q while the question is open) share one question.
 */
export function createQuitGuard(deps: QuitGuardDeps): () => Promise<boolean> {
  let pending: Promise<boolean> | null = null;
  return () => {
    pending ??= (async () => {
      try {
        const busy = await deps.readBusy();
        // An engine that cannot answer is not trapping the user in the app.
        if (!busy?.length) return true;
        return await deps.confirm();
      } finally {
        pending = null;
      }
    })();
    return pending;
  };
}
