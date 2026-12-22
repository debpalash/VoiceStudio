/** State and playback rules for the dub timeline's track lanes (#4850). Listening only. */
/** The column left of the time axis that holds each lane's name and buttons. */
export const LANE_GUTTER = '9rem';

export const LANES = ['original', 'dubbed', 'background'] as const;
export type LaneId = (typeof LANES)[number];
/** `timing`: the audio exists but runs on a different timeline than the preview. */
export type LaneStatus = 'loading' | 'ready' | 'missing' | 'timing';

export type LaneMix = { muted: readonly LaneId[]; solo: readonly LaneId[] };
/** What the preview sounded like before Tracks: the other voice starts muted. */
export function defaultMix(previewIsDub: boolean, previewHasBackground: boolean): LaneMix {
  const muted: LaneId[] = [previewIsDub ? 'original' : 'dubbed'];
  if (previewIsDub && !previewHasBackground) muted.push('background');
  return { muted, solo: [] };
}

export function toggleLane(mix: LaneMix, kind: keyof LaneMix, lane: LaneId): LaneMix {
  const set = mix[kind];
  return {
    ...mix,
    [kind]: set.includes(lane) ? set.filter((item) => item !== lane) : [...set, lane],
  };
}

/** Mute wins over solo; a solo on a lane with nothing to play silences nothing. */
export function laneWanted(
  mix: LaneMix,
  lane: LaneId,
  status: Record<LaneId, LaneStatus>,
): boolean {
  if (mix.muted.includes(lane)) return false;
  const soloed = mix.solo.filter((item) => status[item] === 'ready');
  return !soloed.length || soloed.includes(lane);
}

export function laneAudible(
  mix: LaneMix,
  lane: LaneId,
  status: Record<LaneId, LaneStatus>,
): boolean {
  return status[lane] === 'ready' && laneWanted(mix, lane, status);
}

/**
 * Whether the lanes can stand in for the preview's sound: nothing still
 * loading, something to play, and no wanted lane unavailable.
 */
export function lanesReplacePreview(
  mix: LaneMix,
  status: Record<LaneId, LaneStatus>,
): 'loading' | 'replace' | 'keep' {
  if (LANES.some((lane) => status[lane] === 'loading')) return 'loading';
  const any = LANES.some((lane) => status[lane] === 'ready');
  const lost = LANES.some((lane) => status[lane] !== 'ready' && laneWanted(mix, lane, status));
  return any && !lost ? 'replace' : 'keep';
}

/** A retimed dub (stretched video) is longer or shorter than the source. */
export function retimed(dubDuration: number, sourceDuration: number): boolean {
  return dubDuration > 0 && sourceDuration > 0 && Math.abs(dubDuration - sourceDuration) > 0.5;
}

/** How far a lane may wander from the picture before it is pulled back. */
export const MAX_DRIFT_SECONDS = 0.15;

/** Make one lane's player do what the preview (the clock) is doing. */
export function followPlayer(
  master: HTMLMediaElement,
  lane: HTMLMediaElement,
  {
    playable,
    audible,
    gain = 1,
    seek = false,
  }: { playable: boolean; audible: boolean; gain?: number; seek?: boolean },
): void {
  // The preview's own mute and volume are the user's, and rule every lane.
  lane.muted = master.muted || !audible;
  const volume = master.volume * Math.min(1, Math.max(0, gain));
  if (lane.volume !== volume) lane.volume = volume;
  if (lane.playbackRate !== master.playbackRate) lane.playbackRate = master.playbackRate;
  if (!playable) {
    if (!lane.paused) lane.pause();
    return;
  }
  const end = Number.isFinite(lane.duration) ? lane.duration : Infinity;
  const target = Math.min(master.currentTime, end);
  if (seek || Math.abs(lane.currentTime - target) > MAX_DRIFT_SECONDS) lane.currentTime = target;
  if (master.paused || master.ended || master.seeking || master.currentTime >= end) {
    if (!lane.paused) lane.pause();
  } else if (lane.paused) {
    void lane.play()?.catch(() => {});
  }
}

export type LaneClip = { id: string; index: number; start: number; end: number };

/** Narrower than this, a clip is only painted: no element of its own. */
export const MIN_CLIP_PIXELS = 6;

/** The clips that get an element: wide enough and on screen, plus those in use. */
export function renderedClips(
  clips: readonly LaneClip[],
  view: { from: number; to: number; secondsPerPixel: number },
  keep: ReadonlyArray<string | null | undefined>,
): LaneClip[] {
  return clips.filter(
    (clip) =>
      keep.includes(clip.id) ||
      (clip.end >= view.from &&
        clip.start <= view.to &&
        clip.end - clip.start >= MIN_CLIP_PIXELS * view.secondsPerPixel),
  );
}
