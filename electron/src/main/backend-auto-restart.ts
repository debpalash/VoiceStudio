/**
 * Automatic restart of a local engine that crashed after it had started.
 *
 * Without it a crash mid-session left the app on the failure screen until the
 * user pressed Retry, even when the cause was transient (a GPU out-of-memory
 * kill, a driver reset). The schedule backs off and stops after a short run of
 * restarts, so a deterministic crash still reaches the failure screen instead
 * of looping.
 */

/** Wait before each automatic restart inside one crash window. */
export const AUTO_RESTART_DELAYS_MS = [1_000, 3_000, 6_000, 12_000, 30_000] as const;
/** Restarts older than this no longer count toward the crash-loop limit. */
export const AUTO_RESTART_WINDOW_MS = 10 * 60_000;

export class AutoRestartBudget {
  private attempts: number[] = [];

  /** The wait before the next automatic restart, or null once the limit is reached. */
  next(now: number): number | null {
    this.attempts = this.attempts.filter((at) => now - at < AUTO_RESTART_WINDOW_MS);
    const wait = AUTO_RESTART_DELAYS_MS[this.attempts.length];
    if (wait === undefined) return null;
    this.attempts.push(now);
    return wait;
  }
}
