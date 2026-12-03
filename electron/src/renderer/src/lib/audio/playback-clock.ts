import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';

interface SeekRequest {
  id: number;
  time: number;
  play?: boolean;
  end?: number;
  track?: string;
  mediaSource?: string;
  cue?: boolean;
}

interface PlaybackClock {
  time: number;
  duration: number;
  seek?: SeekRequest;
  appliedSeek?: Pick<SeekRequest, 'id' | 'track'>;
}

const clocks = new Store<Record<string, PlaybackClock>>({});
let seekId = 0;

export function getPlaybackSeekId(source: string, track?: string): number {
  const clock = clocks.state[source];
  const matchingId = (request?: Pick<SeekRequest, 'id' | 'track'>) =>
    request && (!track || !request.track || track === request.track) ? request.id : 0;
  return matchingId(clock?.seek) || matchingId(clock?.appliedSeek);
}

export function getAppliedPlaybackSeekId(source: string): number {
  return clocks.state[source]?.appliedSeek?.id ?? 0;
}

const emptyClock: PlaybackClock = { time: 0, duration: 0 };

export function publishPlaybackClock(source: string, time: number, duration: number): void {
  const current = clocks.state[source];
  const nextTime = Number.isFinite(time) && time >= 0 ? time : 0;
  const nextDuration = Number.isFinite(duration) && duration > 0 ? duration : 0;
  if (current?.time === nextTime && current.duration === nextDuration) return;
  clocks.setState((state) => ({
    ...state,
    [source]: { ...current, time: nextTime, duration: nextDuration },
  }));
}

export function requestPlaybackSeek(
  source: string,
  time: number,
  { track, mediaSource, cue, deferClamping = false }: {
    track?: string;
    mediaSource?: string;
    cue?: boolean;
    deferClamping?: boolean;
  } = {},
): void {
  if (!Number.isFinite(time)) return;
  const current = clocks.state[source] || emptyClock;
  const target = Math.max(0, deferClamping ? time : Math.min(time, current.duration || time));
  const seek = { id: ++seekId, time: target, track, mediaSource, cue };
  clocks.setState((state) => ({
    ...state,
    [source]: {
      ...current,
      time: deferClamping ? current.time : target,
      seek,
    },
  }));
}

export function requestPlaybackRange(
  source: string,
  start: number,
  end: number,
  track?: string,
  mediaSource?: string,
): void {
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return;
  const current = clocks.state[source] || emptyClock;
  const target = Math.max(0, start);
  if (end <= target) return;
  const seek = { id: ++seekId, time: target, play: true, end, track, mediaSource, cue: true };
  clocks.setState((state) => ({
    ...state,
    [source]: {
      ...current,
      seek,
    },
  }));
}

export function completePlaybackSeek(source: string, id: number, applied: boolean): void {
  const clock = clocks.state[source];
  const seek = clock?.seek;
  if (seek?.id !== id) return;
  clocks.setState((state) => ({
    ...state,
    [source]: {
      ...clock,
      seek: undefined,
      appliedSeek: applied ? { id, track: seek.track } : clock.appliedSeek,
    },
  }));
}

export function resetPlaybackClock(source: string): void {
  if (!clocks.state[source]) return;
  clocks.setState((state) => {
    const next = { ...state };
    delete next[source];
    return next;
  });
}

export function usePlaybackClock(source: string): PlaybackClock {
  return useStore(clocks, (state) => state[source] || emptyClock);
}

/** One derived value from a source's clock; re-renders only when that value changes. */
export function usePlaybackValue<T>(source: string, select: (clock: PlaybackClock) => T): T {
  return useStore(clocks, (state) => select(state[source] || emptyClock));
}

export function getPlaybackSeek(source: string): SeekRequest | undefined {
  return clocks.state[source]?.seek;
}

export function usePlaybackSeek(source: string): SeekRequest | undefined {
  return useStore(clocks, (state) => state[source]?.seek);
}
