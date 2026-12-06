import { useEffect } from 'react';
import { panel, split, type DockNode } from '@/components/dock/dock-tree';

/**
 * The Dubbing panels' starting arrangement follows the video's shape: a wide
 * picture spans the width above the script, a tall or square one stands in a
 * column beside it. A layout the user arranged is theirs and is never replaced.
 */
export type DubDockPreset = 'landscape' | 'portrait';

/** Wider than this (width over height) reads as landscape; 4:3 is 1.33. */
export const LANDSCAPE_FROM = 1.2;

export const presetForAspect = (aspect: number | undefined): DubDockPreset =>
  aspect !== undefined && Number.isFinite(aspect) && aspect > 0 && aspect < LANDSCAPE_FROM
    ? 'portrait'
    : 'landscape';

/** Setup on the left; the picture and script arranged for the preset; the timeline, if any, along the bottom. */
export function dubPresetLayout(preset: DubDockPreset, ids: readonly string[]): DockNode {
  const timeline = ids.includes('timeline');
  const work =
    preset === 'portrait'
      ? timeline
        ? split(
            'column',
            [split('row', [panel('preview'), panel('transcript')], [0.4, 0.6]), panel('timeline')],
            [0.82, 0.18],
          )
        : split('row', [panel('preview'), panel('transcript')], [0.4, 0.6])
      : timeline
        ? split(
            'column',
            [panel('preview'), panel('transcript'), panel('timeline')],
            [0.46, 0.38, 0.16],
          )
        : split('column', [panel('preview'), panel('transcript')], [0.5, 0.5]);
  return split('row', [panel('setup'), work], [0.25, 0.75]);
}

/**
 * Watches videos loading in the docked Preview panel and reports the preset
 * their shape calls for. `loadedmetadata` does not bubble, so it is caught on
 * the way down; a video that loaded before this mounted is read at once.
 */
export function useDubDockPreset(onPreset: (preset: DubDockPreset) => void) {
  useEffect(() => {
    const read = (video: HTMLVideoElement) => {
      if (!video.closest('[data-dock-panel="preview"]')) return;
      if (!video.videoWidth || !video.videoHeight) return;
      onPreset(presetForAspect(video.videoWidth / video.videoHeight));
    };
    const loaded = (event: Event) => {
      if (event.target instanceof HTMLVideoElement) read(event.target);
    };
    document.querySelectorAll<HTMLVideoElement>('[data-dock-panel="preview"] video').forEach(read);
    document.addEventListener('loadedmetadata', loaded, true);
    return () => document.removeEventListener('loadedmetadata', loaded, true);
  }, [onPreset]);
}
