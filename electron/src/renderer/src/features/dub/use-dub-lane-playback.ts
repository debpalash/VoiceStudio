import { useEffect, useRef, type RefObject } from 'react';
import { followPlayer, LANES, type LaneId } from './dub-lanes';

type Flags = Record<LaneId, boolean>;

const MEDIA_EVENTS = ['play', 'playing', 'pause', 'ended', 'ratechange', 'timeupdate'] as const;

/**
 * Lane players follow the preview player. While any lane can play, the preview
 * is muted so nothing is heard twice; its own mute state comes back afterwards.
 * Nothing here touches the project or its exported audio.
 */
export function useDubLanePlayback({
  master,
  players,
  playable,
  audible,
  revision,
}: {
  master: RefObject<HTMLMediaElement | null>;
  players: RefObject<Partial<Record<LaneId, HTMLAudioElement | null>>>;
  playable: Flags;
  audible: Flags;
  /** Changes whenever the preview player is replaced. */
  revision: string;
}) {
  const flags = useRef({ playable, audible });
  flags.current = { playable, audible };
  const takeover = LANES.some((lane) => playable[lane]);
  const sync = useRef<(seek?: boolean) => void>(() => {});

  useEffect(() => {
    const media = master.current;
    if (!media) return;
    const lanes = players.current;
    sync.current = (seek = false) => {
      for (const lane of LANES) {
        const player = lanes[lane];
        if (player)
          followPlayer(media, player, {
            playable: flags.current.playable[lane],
            audible: flags.current.audible[lane],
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
    media.addEventListener('volumechange', follow);
    media.addEventListener('seeking', jump);
    media.addEventListener('seeked', jump);
    media.addEventListener('waiting', wait);
    jump();
    return () => {
      for (const event of MEDIA_EVENTS) media.removeEventListener(event, follow);
      media.removeEventListener('volumechange', follow);
      media.removeEventListener('seeking', jump);
      media.removeEventListener('seeked', jump);
      media.removeEventListener('waiting', wait);
      wait();
      sync.current = () => {};
    };
  }, [master, players, revision]);

  useEffect(() => {
    const media = master.current;
    if (!media || !takeover) return;
    const wasMuted = media.muted;
    const hold = () => {
      if (!media.muted) media.muted = true;
    };
    hold();
    media.addEventListener('volumechange', hold);
    return () => {
      media.removeEventListener('volumechange', hold);
      media.muted = wasMuted;
    };
  }, [master, takeover, revision]);

  useEffect(() => {
    sync.current();
  });

  return sync;
}
