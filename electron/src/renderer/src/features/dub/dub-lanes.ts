/** State and playback rules for the dub timeline's track lanes (#4850). Listening only. */
export const LANES = ['original', 'dubbed', 'background'] as const;
export type LaneId = (typeof LANES)[number];
/** `timing`: the audio exists but runs on a different timeline than the preview. */
export type LaneStatus = 'loading' | 'ready' | 'missing' | 'timing';

export type LaneMix = { muted: readonly LaneId[]; solo: readonly LaneId[] };
export const EMPTY_MIX: LaneMix = { muted: [], solo: [] };

export function toggleLane(mix: LaneMix, kind: keyof LaneMix, lane: LaneId): LaneMix {
  const set = mix[kind];
  return {
    ...mix,
    [kind]: set.includes(lane) ? set.filter((item) => item !== lane) : [...set, lane],
  };
}

/** Mute wins over solo; a solo on a lane with nothing to play silences nothing. */
export function laneAudible(
  mix: LaneMix,
  lane: LaneId,
  status: Record<LaneId, LaneStatus>,
): boolean {
  if (status[lane] !== 'ready' || mix.muted.includes(lane)) return false;
  const soloed = mix.solo.filter((item) => status[item] === 'ready');
  return !soloed.length || soloed.includes(lane);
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
  { playable, audible, seek = false }: { playable: boolean; audible: boolean; seek?: boolean },
): void {
  lane.muted = !audible;
  if (lane.volume !== master.volume) lane.volume = master.volume;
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
