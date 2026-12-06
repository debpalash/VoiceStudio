import type { ReactNode } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { LayoutDashboardIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { DockLayout } from '@/components/dock/dock-layout';
import { createDockStore } from '@/components/dock/dock-store';
import { dubPresetLayout, useDubDockPreset, type DubDockPreset } from './dub-dock-preset';

/** Wide enough for panels side by side; narrower windows keep the stacked editor. */
export const DUB_DOCK_QUERY = '(min-width: 64rem)';

const PANELS = ['setup', 'preview', 'transcript', 'timeline'] as const;

// Wide videos stack the picture over the script; tall ones stand beside it.
let preset: DubDockPreset = 'landscape';
const defaultLayout = () => dubPresetLayout(preset, PANELS);

export const dubDock = createDockStore('voicestudio.dub-dock.v1', PANELS, defaultLayout);

/** The open video's shape picks the default arrangement; one the user made stays. */
export function applyDubDockPreset(next: DubDockPreset) {
  if (next === preset) return;
  preset = next;
  dubDock.refresh();
}

/**
 * The Dubbing workspace as panels the user arranges: drag Project setup,
 * Preview, Transcript or Segment timeline by its header to any side of
 * another panel or the window. A panel with nothing to show (no preview yet,
 * setup closed) steps aside and returns to its place.
 */
export function DubDock({
  setup,
  preview,
  transcript,
  timeline,
}: {
  setup: { content: ReactNode; visible: boolean };
  preview: { content: ReactNode; visible: boolean };
  transcript: ReactNode;
  timeline: { content: ReactNode; visible: boolean };
}) {
  const { t } = useTranslation();
  const { layout } = useStore(dubDock.store);
  useDubDockPreset(applyDubDockPreset);
  return (
    <DockLayout
      layout={layout}
      onLayout={dubDock.update}
      panels={[
        { id: 'setup', title: t('dub.project_setup'), min: 240, ...setup },
        { id: 'preview', title: t('dub.preview'), min: 200, ...preview },
        {
          id: 'transcript',
          title: t('dub.transcript'),
          min: 440,
          content: transcript,
          visible: true,
        },
        { id: 'timeline', title: t('segmentEditing.timeline'), min: 90, ...timeline },
      ]}
    />
  );
}

/** Back to the default arrangement; shown only once the user has moved something. */
export function DubLayoutReset() {
  const { t } = useTranslation();
  const { custom } = useStore(dubDock.store);
  if (!custom) return null;
  return (
    <Button
      size="icon-sm"
      variant="ghost"
      aria-label={t('dock.reset')}
      title={t('dock.reset')}
      onClick={dubDock.reset}
    >
      <LayoutDashboardIcon />
    </Button>
  );
}
