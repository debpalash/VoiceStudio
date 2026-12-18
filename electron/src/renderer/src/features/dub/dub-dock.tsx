import type { ReactNode } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { Store } from '@tanstack/store';
import { DockLayout } from '@/components/dock/dock-layout';
import { createDockStore } from '@/components/dock/dock-store';
import {
  dubPresetLayout,
  readLayoutChoice,
  saveLayoutChoice,
  useDubDockPreset,
  type DubDockPreset,
  type DubLayoutChoice,
} from './dub-dock-preset';

/** Wide enough for panels side by side; narrower windows keep the stacked editor. */
export const DUB_DOCK_QUERY = '(min-width: 64rem)';

const REVIEW_KEY = 'voicestudio.dub-dock.review';
function readReview() {
  try {
    return localStorage.getItem(REVIEW_KEY) === 'true';
  } catch {
    return false;
  }
}
export const dubReviewVisible = new Store(readReview());
export function showDubReview(visible: boolean) {
  dubReviewVisible.setState(() => visible);
  try {
    if (visible) localStorage.setItem(REVIEW_KEY, 'true');
    else localStorage.removeItem(REVIEW_KEY);
  } catch {
    /* retain the choice for this window */
  }
}

const PANELS = ['setup', 'cast', 'preview', 'transcript', 'review'] as const;

// The Layout menu's choice: follow the video's shape (auto) or one arrangement always.
export const dubLayoutChoice = new Store<DubLayoutChoice>(readLayoutChoice());
// Wide videos stack the picture over the script; tall ones stand beside it.
let videoPreset: DubDockPreset = 'landscape';
const presetNow = (): DubDockPreset =>
  dubLayoutChoice.state === 'auto' ? videoPreset : dubLayoutChoice.state;
const defaultLayout = () => dubPresetLayout(presetNow(), PANELS);

export const dubDock = createDockStore('voicestudio.dub-dock.v1', PANELS, defaultLayout);

/** The open video's shape picks the arrangement while the menu says Match the video. */
export function applyDubDockPreset(next: DubDockPreset) {
  if (next === videoPreset) return;
  videoPreset = next;
  if (dubLayoutChoice.state === 'auto') dubDock.refresh();
}

/** A Layout menu choice replaces any arrangement the user made, and is remembered. */
export function chooseDubLayout(choice: DubLayoutChoice) {
  dubLayoutChoice.setState(() => choice);
  saveLayoutChoice(choice);
  dubDock.reset();
}

/** The arrangement a choice gives now: auto resolves to the open video's shape. */
export const dubLayoutFor = (choice: DubLayoutChoice) =>
  dubPresetLayout(choice === 'auto' ? videoPreset : choice, PANELS);

/**
 * The Dubbing workspace as panels the user arranges: drag Project setup,
 * Cast, Preview, Transcript or Review by its header to any side of
 * another panel or the window. A panel with nothing to show (no preview yet,
 * setup closed) steps aside and returns to its place.
 */
export function DubDock({
  setup,
  cast,
  preview,
  transcript,
  review,
}: {
  setup: { content: ReactNode; visible: boolean };
  cast: { content: ReactNode; visible: boolean };
  preview: { content: ReactNode; visible: boolean };
  transcript: ReactNode;
  review: { content: ReactNode; visible: boolean };
}) {
  const { t } = useTranslation();
  const { layout } = useStore(dubDock.store);
  const showReview = useStore(dubReviewVisible);
  useDubDockPreset(applyDubDockPreset);
  return (
    <DockLayout
      layout={layout}
      onLayout={dubDock.update}
      panels={[
        { id: 'setup', title: t('dub.project_setup'), min: 240, ...setup },
        { id: 'cast', title: t('dub.cast'), min: 140, ...cast },
        { id: 'preview', title: t('dub.preview'), min: 200, ...preview },
        {
          id: 'transcript',
          title: t('dub.transcript'),
          min: 440,
          content: transcript,
          visible: true,
        },
        {
          id: 'review',
          title: t('dub.review_panel'),
          min: 200,
          ...review,
          visible: showReview && review.visible,
        },
      ]}
    />
  );
}
