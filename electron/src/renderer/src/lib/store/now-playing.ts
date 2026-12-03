import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { holdObjectUrl } from '@/lib/audio/object-url';
import type { PlaybackKind } from '@/lib/audio/playback-kind';

/** A clip played in the app-wide bottom player (recent takes, project takes and renders). */
export interface NowPlaying {
  src: string;
  /** Playback slot name; the play buttons compare against it to show their state. */
  source: string;
  title: string;
  /** What produced the clip; the dock derives its label from this. */
  kind: PlaybackKind;
  /** Known length in seconds, shown until the audio's own metadata loads. */
  duration?: number | null;
  /** Seconds to start from, when playback continues from a page that closed. */
  startAt?: number;
  /** Bumped on every play so replaying the same clip restarts it. */
  nonce: number;
}

export const nowPlayingStore = new Store<NowPlaying | null>(null);

export function useNowPlaying(): NowPlaying | null {
  return useStore(nowPlayingStore);
}

// The dock's clip URL stays usable while it is the dock's, even after the
// page that made it revokes it.
let releaseHeld = () => {};

export function playInDock(clip: Omit<NowPlaying, 'nonce'>): void {
  const release = holdObjectUrl(clip.src);
  releaseHeld();
  releaseHeld = release;
  nowPlayingStore.setState((previous) => ({ ...clip, nonce: (previous?.nonce ?? 0) + 1 }));
}

/** Playback slot the dock's own player claims for a clip, distinct from inline players of it. */
export function dockSource(source: string): string {
  return 'dock:' + source;
}

/** True when `active` is this clip playing, in the dock or in an inline player. */
export function isClipPlaying(active: string | null, source: string): boolean {
  return active === source || active === dockSource(source);
}

export function closeDock(): void {
  nowPlayingStore.setState(() => null);
  releaseHeld();
  releaseHeld = () => {};
}
