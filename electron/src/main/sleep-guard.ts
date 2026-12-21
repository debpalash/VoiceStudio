/**
 * Keep the computer awake while the engine is working.
 *
 * Idle sleep froze long jobs part-way: a 45-minute transcription with speaker
 * identification ran only during the Mac's brief maintenance wakes and took
 * hours. While the engine reports running work (the same signal the quit
 * guard asks about), the app holds a `prevent-app-suspension` power blocker,
 * and releases it as soon as the work ends. The display may still sleep, and
 * closing a laptop lid still sleeps it: only idle system sleep is held off.
 */

export interface PowerBlocker {
  start(type: 'prevent-app-suspension'): number;
  stop(id: number): void;
}

export interface SleepGuardDeps {
  /** Names of running work, `[]` when idle, or null when the engine could not say. */
  readBusy(): Promise<string[] | null>;
  blocker: PowerBlocker;
  log?(message: string): void;
}

/**
 * An engine that stops answering mid-job is usually still working (its event
 * loop is busy), so an unknown answer keeps the current hold, but only for this
 * many consecutive checks: a wedged engine must not keep the computer awake forever.
 */
export const MAX_UNKNOWN_CHECKS = 20;

export interface SleepGuard {
  check(): Promise<void>;
  release(): void;
  readonly holding: boolean;
}

export function createSleepGuard(deps: SleepGuardDeps): SleepGuard {
  let id: number | null = null;
  let unknown = 0;
  let checking: Promise<void> | null = null;

  const release = () => {
    if (id === null) return;
    deps.blocker.stop(id);
    id = null;
    deps.log?.('[sleep-guard] work finished; idle sleep allowed again');
  };

  const run = async () => {
    const busy = await deps.readBusy().catch(() => null);
    if (busy === null) {
      unknown += 1;
      if (unknown >= MAX_UNKNOWN_CHECKS) release();
      return;
    }
    unknown = 0;
    if (busy.length && id === null) {
      id = deps.blocker.start('prevent-app-suspension');
      deps.log?.(`[sleep-guard] keeping the computer awake for: ${busy.join(', ')}`);
    } else if (!busy.length) {
      release();
    }
  };

  return {
    // Overlapping checks (a slow engine answer) share one read.
    check: () => {
      checking ??= run().finally(() => {
        checking = null;
      });
      return checking;
    },
    release,
    get holding() {
      return id !== null;
    },
  };
}
