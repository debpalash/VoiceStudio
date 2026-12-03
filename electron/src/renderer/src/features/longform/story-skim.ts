import { useCallback, useEffect, useRef, useState } from 'react';

const SKIM_KEY = 'voicestudio.stories.skimming';
/** How long each skim position sounds: a short grain, like scrubbing tape. */
export const SKIM_GRAIN_MS = 140;

/** Whether skimming is on (as in Final Cut, it starts on). */
export function useSkimming() {
  const [on, setOn] = useState(() => {
    try {
      return localStorage.getItem(SKIM_KEY) !== 'off';
    } catch {
      return true;
    }
  });
  const toggle = useCallback(() => {
    setOn((value) => {
      try {
        localStorage.setItem(SKIM_KEY, value ? 'off' : 'on');
      } catch {
        // Storage unavailable: the choice holds for this session.
      }
      return !value;
    });
  }, []);
  return [on, toggle] as const;
}

/**
 * Hover audio for the timeline: a second, hidden element plays a short grain of
 * the render at each skim position, so skimming never moves or interrupts the
 * main player.
 */
export function useSkimAudio(src: string | null) {
  const audio = useRef<HTMLAudioElement | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      const element = audio.current;
      audio.current = null;
      if (!element) return;
      element.pause();
      element.removeAttribute('src');
      element.load();
    },
    [src],
  );
  const skim = useCallback(
    (seconds: number) => {
      if (!src || typeof Audio === 'undefined') return;
      let element = audio.current;
      if (!element) {
        element = new Audio(src);
        element.preload = 'auto';
        audio.current = element;
      }
      if (Math.abs(element.currentTime - seconds) > 0.04) element.currentTime = seconds;
      if (element.paused) void element.play()?.catch(() => {});
      clearTimeout(timer.current);
      const playing = element;
      timer.current = setTimeout(() => playing.pause(), SKIM_GRAIN_MS);
    },
    [src],
  );
  const stop = useCallback(() => {
    clearTimeout(timer.current);
    audio.current?.pause();
  }, []);
  return { skim, stop };
}
