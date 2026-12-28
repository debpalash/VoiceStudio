export interface SetupProgress {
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
  /** uv only announces sizeable artifacts, so byte totals are approximate. */
  estimatedBytes?: boolean;
  /** Host serving `activePackage`, from the wheel URLs pinned in uv.lock (#3411). */
  downloadHost?: string;
  /** Pending downloads received no bytes for `stalledSeconds` (#3411). */
  stalled?: boolean;
  stalledSeconds?: number;
}

/**
 * Silence on a slow-but-moving link never reaches this: uv streams every
 * in-flight wheel into its cache, so growth there counts as progress even
 * while a multi-gigabyte wheel prints nothing for minutes.
 */
export const DOWNLOAD_STALL_MS = 45_000;
/**
 * No new bytes from any download for this long: uv is stopped and started
 * again. uv first retries a single silent connection itself (#3950).
 */
export const DOWNLOAD_ABORT_MS = 120_000;

/** True once a pending download has been silent long enough that uv should be restarted. */
export function downloadStallExceeded(
  snapshot: { stalled?: boolean; stalledSeconds?: number },
  limitMs = DOWNLOAD_ABORT_MS,
): boolean {
  return Boolean(snapshot.stalled) && (snapshot.stalledSeconds ?? 0) * 1000 >= limitMs;
}

const ANSI_ESCAPE = /\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))/g;
const SIZE = '(\\d+(?:\\.\\d+)?)\\s*(B|KB|KiB|MB|MiB|GB|GiB)';

export function cleanProcessLine(line: string): string {
  return line.replace(ANSI_ESCAPE, '').trim();
}

export function parseByteSize(value: string, unit: string): number {
  const powers: Record<string, number> = {
    B: 1,
    KB: 1000,
    KiB: 1024,
    MB: 1000 ** 2,
    MiB: 1024 ** 2,
    GB: 1000 ** 3,
    GiB: 1024 ** 3,
  };
  return Number(value) * (powers[unit] ?? 1);
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * PEP 503 name normalization. uv may spell one distribution as
 * `pydantic_core` on one line and `pydantic-core` on the next; both must
 * land on the same planned entry.
 */
export function normalizePackageName(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[-_.]+/g, '-');
}

/** Unpacked size of the large torch wheels relative to their download size. */
const WHEEL_EXPANSION = 1.75;
const MAX_ESTIMATED_SHARE = 0.99;
/** The interpreter's own download, as uv names it (`cpython-3.11…`). */
const PYTHON_RUNTIME = /^cpython-\d/;

/** Converts uv's human output into stable, renderer-safe progress data. */
export class SetupProgressTracker {
  /** Keyed by normalized package name; `labels` keeps the announced spelling. */
  private readonly planned = new Map<string, number>();
  private readonly labels = new Map<string, string>();
  private readonly received = new Map<string, number>();
  private readonly completed = new Set<string>();
  private readonly samples: Array<{ at: number; bytes: number }> = [];
  private progress: SetupProgress = { completedDownloads: 0 };
  private hosts = new Map<string, string>();
  /** Where the shell's own download of a package comes from, while it runs. */
  private transferHosts = new Map<string, string>();
  /** Last time any download made progress: an announcement, a completion, or in-flight bytes. */
  private advancedAt: number | undefined;
  private inFlightBytes = 0;
  /** Packages the current uv child has announced; a plan kept from a failed child re-arms on its first announcement. */
  private announcedByChild = new Set<string>();

  reset(): void {
    this.planned.clear();
    this.transferHosts.clear();
    this.labels.clear();
    this.received.clear();
    this.completed.clear();
    this.samples.length = 0;
    this.progress = { completedDownloads: 0 };
    this.advancedAt = undefined;
    this.inFlightBytes = 0;
    this.announcedByChild.clear();
  }

  /** Package (any spelling) to the host its locked wheel downloads from. */
  setDownloadHosts(hosts: ReadonlyMap<string, string>): void {
    // A new plan; a download still running names its own server again at once.
    this.transferHosts.clear();
    this.hosts = new Map([...hosts].map(([name, host]) => [normalizePackageName(name), host]));
  }

  /**
   * Bytes uv has streamed into its cache for downloads that have not finished.
   * Growth keeps a silent download from looking stalled. Piped uv prints no
   * received/total line, so those bytes are also the running total until
   * "Downloaded" (#4836). A drop is a finished wheel leaving the temp area.
   */
  observeInFlight(bytes: number, now = Date.now()): void {
    if (bytes > this.inFlightBytes) this.advancedAt = now;
    if (bytes === this.inFlightBytes) return;
    this.inFlightBytes = bytes;
    if (this.planned.size > 0) this.recompute(now);
  }

  ingest(rawLine: string, now = Date.now()): SetupProgress | null {
    const line = cleanProcessLine(rawLine);
    if (!line) return null;
    this.progress.activityUpdatedAt = now;
    let changed = false;

    const count = line.match(/^(Resolved|Prepared|Installed)\s+(\d+)\s+packages?\b/i);
    if (count) {
      const field = `${count[1].toLowerCase()}Packages` as
        | 'resolvedPackages'
        | 'preparedPackages'
        | 'installedPackages';
      this.progress[field] = Number(count[2]);
      if (field === 'preparedPackages' || field === 'installedPackages') {
        this.progress.downloadsComplete = true;
        this.progress.activePackage = undefined;
      }
      changed = true;
    }

    const starting = line.match(new RegExp(`^Downloading\\s+(.+?)\\s+\\(${SIZE}\\)`, 'i'));
    if (starting) {
      const name = normalizePackageName(starting[1]);
      if (!this.announcedByChild.has(name) || this.completed.has(name)) this.advancedAt = now;
      this.announcedByChild.add(name);
      if (!this.labels.has(name)) this.labels.set(name, starting[1].trim());
      this.planned.set(name, parseByteSize(starting[2], starting[3]));
      this.completed.delete(name);
      this.progress.downloadsComplete = false;
      this.refreshDownloadState();
      changed = true;
    }

    const finished = line.match(/^Downloaded\s+(.+?)\s*$/i);
    if (finished) {
      const name = normalizePackageName(finished[1]);
      const alreadyDone = this.completed.has(name);
      if (!alreadyDone) this.advancedAt = now;
      this.completed.add(name);
      const size = this.planned.get(name);
      if (size !== undefined) {
        // The last cache sample may still hold this wheel; count it once.
        if (!alreadyDone)
          this.inFlightBytes = Math.max(0, this.inFlightBytes - size * WHEEL_EXPANSION);
        this.received.set(name, size);
      }
      this.refreshDownloadState();
      changed = true;
    }

    // Interactive uv progress uses "received/total" and carriage returns.
    const bytePair = line.match(new RegExp(`${SIZE}\\s*/\\s*${SIZE}`, 'i'));
    if (bytePair) {
      const received = parseByteSize(bytePair[1], bytePair[2]);
      const total = parseByteSize(bytePair[3], bytePair[4]);
      const name = this.packageOnLine(line);
      if (name) {
        if (received > (this.received.get(name) ?? 0)) this.advancedAt = now;
        this.planned.set(name, total);
        this.received.set(name, Math.min(received, total));
        this.progress.activePackage = this.labels.get(name) ?? name;
        changed = true;
      }
    }

    if (!changed) return null;
    return this.recompute(now);
  }

  /**
   * Byte progress of a download the shell runs itself (the multi-connection
   * wheel prefetch, #3411). `total <= 0` withdraws the package: its download
   * failed over to uv, which announces it again.
   */
  observeTransfer(
    name: string,
    received: number,
    total: number,
    now = Date.now(),
    host?: string,
  ): SetupProgress {
    const key = normalizePackageName(name);
    if (host) this.transferHosts.set(key, host);
    this.progress.activityUpdatedAt = now;
    if (total <= 0) {
      this.transferHosts.delete(key);
      this.planned.delete(key);
      this.received.delete(key);
      this.completed.delete(key);
    } else {
      if (!this.labels.has(key)) this.labels.set(key, name.trim());
      if (received > (this.received.get(key) ?? 0) || !this.planned.has(key)) this.advancedAt = now;
      this.planned.set(key, total);
      this.received.set(key, Math.min(received, total));
      if (received >= total) this.completed.add(key);
      else this.completed.delete(key);
    }
    this.refreshDownloadState();
    return this.recompute(now);
  }

  private recompute(now: number): SetupProgress {
    this.progress.completedDownloads = this.completed.size;
    const totalBytes = [...this.planned.values()].reduce((sum, value) => sum + value, 0);
    const downloadedBytes = this.visibleDownloadedBytes(totalBytes);
    if (totalBytes > 0) {
      this.progress.totalBytes = totalBytes;
      this.progress.downloadedBytes = downloadedBytes;
      this.progress.estimatedBytes = true;
      this.updateRate(now, downloadedBytes, totalBytes);
    }
    return this.snapshot(now);
  }

  /**
   * Piped uv counts a wheel only when it finishes. Until then its bytes sit
   * in the cache temp dirs. A received/total line is that same transfer, so
   * the larger view wins instead of adding the two together. Finished wheels
   * have already left the temp dirs, so their parsed bytes stay in the sum.
   * uv unpacks while it downloads, so the temp dirs are scaled back to wheel
   * size, and an estimate never claims a pending download is complete.
   */
  private visibleDownloadedBytes(totalBytes: number): number {
    const parsed = [...this.received.values()].reduce((sum, value) => sum + value, 0);
    if (this.inFlightBytes <= 0 || totalBytes <= 0) return parsed;
    let completed = 0;
    for (const name of this.completed) completed += this.received.get(name) ?? 0;
    const estimate = Math.min(
      completed + this.inFlightBytes / WHEEL_EXPANSION,
      totalBytes * MAX_ESTIMATED_SHARE,
    );
    return Math.max(parsed, estimate);
  }

  /**
   * The announced package a progress line belongs to. Names must match as a
   * whole token: `torch` is a prefix of `torchvision`, `nvidia-cublas` of
   * `nvidia-cublas-cu12`, `ruamel` of `ruamel.yaml`. A substring match would
   * credit one package's bytes to another, and an unannounced package to
   * whichever planned name it happens to contain.
   */
  private packageOnLine(line: string): string | undefined {
    let best: string | undefined;
    for (const candidate of this.planned.keys()) {
      const spelling = candidate.split('-').map(escapeRegExp).join('[-_.]+');
      const token = new RegExp(`(?:^|\\s)${spelling}(?=[\\s=@(]|$)`, 'i');
      if (token.test(line) && (!best || candidate.length > best.length)) best = candidate;
    }
    return best;
  }

  private refreshDownloadState(): void {
    const pending = [...this.planned.entries()]
      .filter(([name]) => !this.completed.has(name))
      .sort((left, right) => right[1] - left[1]);
    if (pending[0]) this.progress.activePackage = this.labels.get(pending[0][0]) ?? pending[0][0];
    else delete this.progress.activePackage;
    // Python arrives before every package, so on its own it completes nothing.
    const packages = [...this.planned.keys()].some((name) => !PYTHON_RUNTIME.test(name));
    if (pending.length > 0) this.progress.downloadsComplete = false;
    else if (packages) this.progress.downloadsComplete = true;
    else delete this.progress.downloadsComplete;
  }

  /**
   * A new uv child starts unarmed: a plan left by the previous child must not count
   * as stalled while the new one does other work. Its own download activity re-arms it.
   */
  restartStallClock(): void {
    this.advancedAt = undefined;
    this.announcedByChild.clear();
  }

  snapshot(now = Date.now()): SetupProgress {
    const snapshot: SetupProgress = { ...this.progress };
    if (snapshot.transferUpdatedAt === undefined || now - snapshot.transferUpdatedAt >= 15_000) {
      delete snapshot.bytesPerSecond;
      delete snapshot.etaSeconds;
    }
    const active = snapshot.activePackage && normalizePackageName(snapshot.activePackage);
    const host = active ? (this.transferHosts.get(active) ?? this.hosts.get(active)) : undefined;
    if (host) snapshot.downloadHost = host;
    const pending = this.planned.size > 0 && snapshot.downloadsComplete === false;
    const idleMs = this.advancedAt === undefined ? 0 : now - this.advancedAt;
    if (pending && idleMs >= DOWNLOAD_STALL_MS) {
      snapshot.stalled = true;
      snapshot.stalledSeconds = Math.floor(idleMs / 1000);
    }
    return snapshot;
  }

  private updateRate(now: number, bytes: number, totalBytes: number): void {
    const previous = this.samples.at(-1);
    if (!previous || bytes !== previous.bytes) {
      this.samples.push({ at: now, bytes });
      // A temp dir shrinking is a finished wheel moving into the cache, not
      // new data. Refreshing the live window here would keep a stale rate.
      if (!previous || bytes > previous.bytes) this.progress.transferUpdatedAt = now;
    }
    while (this.samples.length > 2 && now - this.samples[0].at > 15_000) this.samples.shift();
    const first = this.samples[0];
    const last = this.samples.at(-1);
    if (!first || !last || last.at <= first.at || last.bytes <= first.bytes) return;
    const bytesPerSecond = ((last.bytes - first.bytes) * 1000) / (last.at - first.at);
    this.progress.bytesPerSecond = bytesPerSecond;
    this.progress.etaSeconds = Math.max(0, Math.ceil((totalBytes - bytes) / bytesPerSecond));
  }
}
