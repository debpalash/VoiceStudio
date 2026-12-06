import { useId, type RefObject } from 'react';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { DownloadIcon, HeadphonesIcon } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { PlayInDockButton } from '@/components/now-playing-dock';
import { buttonVariants } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import { DubExportPanel } from './dub-export-panel';
import { DubInspectorSection } from './dub-inspector';
import { dubListenedKey, recordDubListened, type DubSession } from './dub-session';

/** Whether the Export dropdown is open, shared so the guide's Export step can open it. */
export const dubExportOpen = new Store(false);
export const setDubExportOpen = (open: boolean) => dubExportOpen.setState(() => open);

export interface DubExportContentProps {
  session: DubSession;
  code: string | undefined;
  audioReady: boolean;
  hasMonitor: boolean;
  locked: boolean;
  completedAudioUrl: string;
  job: string;
  completePublication: string | undefined;
  completeRevision: string;
  previewMix: string;
  audioOnlyPreview: boolean;
  setAudioOnlyPreview: (value: boolean) => void;
  capturePreviewPosition: (stopAudition?: boolean) => void;
  exportGuide: RefObject<HTMLDivElement | null>;
}

/** The finished audio and the export options: the Export dropdown's body. */
export function DubExportContent({
  session,
  code,
  audioReady,
  hasMonitor,
  locked,
  completedAudioUrl,
  job,
  completePublication,
  completeRevision,
  previewMix,
  audioOnlyPreview,
  setAudioOnlyPreview,
  capturePreviewPosition,
  exportGuide,
}: DubExportContentProps) {
  const { t } = useTranslation();
  const audioOnlyId = useId();
  const listen = Boolean(code && audioReady);
  const audioOnly = hasMonitor && session.inputType === 'video' && !session.subtitleOnly;
  return (
    <div className="space-y-4">
      {(listen || audioOnly) && (
        <DubInspectorSection title={t('dub.guide_short_audio')}>
          {listen && code && (
            <div className="flex flex-wrap items-center gap-2">
              <PlayInDockButton
                src={completedAudioUrl}
                source={`dub-${job}-${code}-${completePublication || completeRevision}-${previewMix}`}
                title={`${session.filename || t('dubWorkspace.title')} · ${code.toUpperCase()}`}
                kind="dub"
                showLabel
              />
            </div>
          )}
          {audioOnly && (
            <div className="flex items-center gap-2 text-xs">
              <HeadphonesIcon
                aria-hidden="true"
                className="size-3.5 shrink-0 text-muted-foreground"
              />
              <span id={audioOnlyId} className="min-w-0 truncate font-medium">
                {t('dub.audio_only_view')}
              </span>
              <Switch
                size="sm"
                className="ml-auto"
                aria-labelledby={audioOnlyId}
                checked={audioOnlyPreview}
                onCheckedChange={(checked) => {
                  capturePreviewPosition(true);
                  setAudioOnlyPreview(checked);
                }}
              />
            </div>
          )}
          {listen && code && (
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={session.listenedRequestKeys?.[code] === dubListenedKey(session, code)}
                onChange={(event) => recordDubListened(session, code, event.target.checked)}
              />
              {t('dub.flow_listened')}
            </label>
          )}
        </DubInspectorSection>
      )}
      <div ref={exportGuide}>
        <DubExportPanel
          key={session.jobId || session.inputType}
          session={session}
          disabled={locked}
        />
      </div>
    </div>
  );
}

/**
 * Export lives on the Export button: export happens once, at the end, so its
 * options open from there instead of holding a sidebar pane all along.
 */
export function DubExportButton({
  disabled,
  ...content
}: DubExportContentProps & { disabled: boolean }) {
  const { t } = useTranslation();
  const open = useStore(dubExportOpen);
  return (
    <Popover open={open && !disabled} onOpenChange={setDubExportOpen}>
      <PopoverTrigger disabled={disabled} className={cn(buttonVariants({ size: 'sm' }))}>
        <DownloadIcon />
        {t('dub.export')}
      </PopoverTrigger>
      <PopoverContent
        side="bottom"
        align="end"
        aria-label={t('exportModal.export_options')}
        data-slot="dub-export-popover"
        className="@container/inspector max-h-[min(40rem,var(--available-height))] w-[min(22rem,calc(100vw-2rem))] overflow-y-auto p-3.5 text-[13px]"
      >
        <DubExportContent {...content} />
      </PopoverContent>
    </Popover>
  );
}
