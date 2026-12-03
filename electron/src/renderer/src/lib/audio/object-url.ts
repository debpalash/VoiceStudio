/**
 * Object-URL helpers that tolerate environments without them (jsdom).
 *
 * Playback can outlive the component that made a URL: a clip still playing
 * when its page closes moves to the app-wide player. So a URL can be held while
 * it plays, and revoking a held URL waits until the last hold is released.
 * Every renderer revoke goes through `revokeObjectUrl` for this reason
 * (object-url.test.ts keeps it that way).
 */

const holds = new Map<string, number>();
const revokeWhenReleased = new Set<string>();

export function createObjectUrl(blob: Blob): string | null {
  try {
    return typeof URL.createObjectURL === 'function' ? URL.createObjectURL(blob) : null;
  } catch {
    return null;
  }
}

function revokeNow(url: string): void {
  try {
    URL.revokeObjectURL(url);
  } catch {
    // Already revoked or unsupported — nothing to release.
  }
}

/** Revoke a URL now, or once nothing holds it any more. */
export function revokeObjectUrl(url: string | null | undefined): void {
  if (!url) return;
  if (holds.has(url)) revokeWhenReleased.add(url);
  else revokeNow(url);
}

/**
 * Keep `url` usable until the returned release is called, even if its owner
 * revokes it meanwhile. Only `blob:` URLs need it; others get a no-op release.
 * The release is idempotent.
 */
export function holdObjectUrl(url: string | null | undefined): () => void {
  if (!url?.startsWith('blob:')) return () => {};
  holds.set(url, (holds.get(url) ?? 0) + 1);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const remaining = (holds.get(url) ?? 1) - 1;
    if (remaining > 0) {
      holds.set(url, remaining);
      return;
    }
    holds.delete(url);
    if (revokeWhenReleased.delete(url)) revokeNow(url);
  };
}
