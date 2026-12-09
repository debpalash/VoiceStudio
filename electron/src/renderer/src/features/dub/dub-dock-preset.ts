import { useEffect } from 'react';
import { panel, split, type DockNode } from '@/components/dock/dock-tree';

/**
 * The Dubbing panels' starting arrangement follows the video's shape: a wide
 * picture spans the width above the script, a tall or square one stands in a
 * column beside it. A layout the user arranged is theirs and is never replaced.
 */
export type DubDockPreset = 'landscape' | 'portrait' | 'script' | 'picture';
/** What the Layout menu offers: follow the video, or one arrangement always. */
export type DubLayoutChoice = 'auto' | DubDockPreset;
export const DUB_LAYOUT_CHOICES: readonly DubLayoutChoice[] = [
  'auto',
  'landscape',
  'portrait',
  'script',
  'picture',
];

const CHOICE_KEY = 'voicestudio.dub-dock.preset';
export function readLayoutChoice(): DubLayoutChoice {
  try {
    const stored = localStorage.getItem(CHOICE_KEY);
    return DUB_LAYOUT_CHOICES.includes(stored as DubLayoutChoice)
      ? (stored as DubLayoutChoice)
      : 'auto';
  } catch {
    return 'auto';
  }
}
export function saveLayoutChoice(choice: DubLayoutChoice) {
  try {
    if (choice === 'auto') localStorage.removeItem(CHOICE_KEY);
    else localStorage.setItem(CHOICE_KEY, choice);
  } catch {
    // The choice still applies until the page closes.
  }
}

/** Wider than this (width over height) reads as landscape; 4:3 is 1.33. */
export const LANDSCAPE_FROM = 1.2;

export const presetForAspect = (aspect: number | undefined): DubDockPreset =>
  aspect !== undefined && Number.isFinite(aspect) && aspect > 0 && aspect < LANDSCAPE_FROM
    ? 'portrait'
    : 'landscape';

/**
 * The cast with setup under it on the left. A wide picture spans the middle
 * above the script, with Review down the right; a tall one stands beside the
 * script, with Review under it. Panels a workspace lacks are left out.
 */
export function dubPresetLayout(preset: DubDockPreset, ids: readonly string[]): DockNode {
  const has = (id: string) => ids.includes(id);
  const stack = (dir: 'row' | 'column', items: [string | DockNode, number][]): DockNode => {
    const kept = items.filter(([item]) => typeof item !== 'string' || has(item));
    const nodes = kept.map(([item]) => (typeof item === 'string' ? panel(item) : item));
    return nodes.length === 1
      ? nodes[0]
      : split(
          dir,
          nodes,
          kept.map(([, size]) => size),
        );
  };
  const side = stack('column', [
    ['cast', 0.4],
    ['setup', 0.6],
  ]);
  // The script gets the middle; the picture and Review share the right.
  if (preset === 'script')
    return stack('row', [
      [side, 0.22],
      ['transcript', 0.53],
      [
        stack('column', [
          ['preview', 0.45],
          ['review', 0.55],
        ]),
        0.25,
      ],
    ]);
  // The picture gets most of the window; script and Review run along the bottom.
  if (preset === 'picture')
    return stack('column', [
      [
        stack('row', [
          [side, 0.22],
          ['preview', 0.78],
        ]),
        0.62,
      ],
      [
        stack('row', [
          ['transcript', 0.7],
          ['review', 0.3],
        ]),
        0.38,
      ],
    ]);
  if (preset === 'portrait')
    return stack('row', [
      [side, 0.26],
      ['preview', 0.3],
      [
        stack('column', [
          ['transcript', 0.66],
          ['review', 0.34],
        ]),
        0.44,
      ],
    ]);
  return stack('row', [
    [side, 0.24],
    [
      stack('column', [
        ['preview', 0.5],
        ['transcript', 0.5],
      ]),
      0.54,
    ],
    ['review', 0.22],
  ]);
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
