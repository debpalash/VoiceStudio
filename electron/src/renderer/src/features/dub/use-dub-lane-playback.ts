import { useEffect, useRef, useState, type RefObject } from 'react';
import { followPlayer, LANES, type LaneId } from './dub-lanes';
import { boostMedia, silencePreview } from './preview-silencer';

type Flags = Record<LaneId, boolean>;

const MEDIA_EVENTS = [
  'play',
  'playing',
  'pause',
  'ended',
  'ratechange',
  'volumechange',
  'timeupdate',
] as const;

/**
 * Lane players follow the preview player. With `replace`, the preview is
 * silenced and the lanes are what is heard. Otherwise, and when the preview
 * cannot be silenced, it keeps playing
 * and only lanes it does not already contain (`extra`) play over it. Nothing
 * here touches the project, its exported audio, or the preview's mute state.
 */
export function useDubLanePlayback({
  master,
  players,
  replace,
  ready,
  audible,
  extra,
  backgroundGain,
  revision,
}: {
  master: RefObject<HTMLMediaElement | null>;
  players: RefObject<Partial<Record<LaneId, HTMLAudioElement | null>>>;
  replace: boolean;
  ready: Flags;
  audible: Flags;
  extra: Flags;
  backgroundGain: number;
  /** Changes whenever the preview player or its media is replaced. */
  revision: string;
}) {
  const [held, setHeld] = useState<boolean | null>(null);
  const input = useRef({ replace, ready, audible, extra, backgroundGain, held });
  input.current = { replace, ready, audible, extra, backgroundGain, held };
  const sync = useRef<(seek?: boolean) => void>(() => {});

  useEffect(() => {
    const media = master.current;
    if (!media) return;
    const lanes = players.current;
    sync.current = (seek = false) => {
      const now = input.current;
      for (const lane of LANES) {
        const player = lanes[lane];
        if (player)
          followPlayer(media, player, {
            playable:
              now.ready[lane] &&
              (now.replace && now.held !== false ? now.held === true : now.extra[lane]),
            audible: now.audible[lane],
            gain: lane === 'background' ? now.backgroundGain : 1,
            seek,
          });
      }
    };
    const follow = () => sync.current();
    const jump = () => sync.current(true);
    const wait = () => {
      for (const lane of LANES) lanes[lane]?.pause();
    };
    for (const event of MEDIA_EVENTS) media.addEventListener(event, follow);
    media.addEventListener('seeking', jump);
    media.addEventListener('seeked', jump);
    media.addEventListener('waiting', wait);
    jump();
    return () => {
      for (const event of MEDIA_EVENTS) media.removeEventListener(event, follow);
      media.removeEventListener('seeking', jump);
      media.removeEventListener('seeked', jump);
      media.removeEventListener('waiting', wait);
      wait();
      sync.current = () => {};
    };
  }, [master, players, revision]);

  useEffect(() => {
    const media = master.current;
    if (!media || !replace) return;
    let release: (() => void) | null = null;
    let cancelled = false;
    void silencePreview(media).then((restore) => {
      if (cancelled) {
        restore?.();
        return;
      }
      release = restore;
      setHeld(Boolean(restore));
    });
    return () => {
      cancelled = true;
      release?.();
      setHeld(null);
    };
  }, [master, replace, revision]);

  useEffect(() => {
    sync.current();
    // The part of the level an element's own volume cannot reach (over 100%).
    const background = players.current.background;
    if (background) boostMedia(background, backgroundGain);
  });

  // `failed`: the preview cannot be silenced here, so it stays the sound.
  return { sync, failed: replace && held === false };
}
