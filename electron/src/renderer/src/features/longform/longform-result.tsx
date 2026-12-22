import type { MediaPlayerInstance } from '@/components/media-player';
import { useTranslation } from 'react-i18next';
import { DownloadIcon, ListIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { apiPath } from '@/lib/api/client';
import type { Draft } from './longform-session';
import { IconAction } from './story-chips';
import { StoryTimeline } from './story-timeline';
import type { DropSlot } from './story-timeline-model';
import { SyncedAudiobookPlayer } from './synced-audiobook-player';

interface ResultActions {
  playerRef?: React.RefObject<MediaPlayerInstance | null>;
  draft: Draft;
  /** Whether the render has chapter cues to save as a cue sheet. */
  canSaveCues: boolean;
  exporting: boolean;
  onSaveCues: () => void;
  onDownload: () => void;
}

const audioSrc = (output: string) => apiPath('/audio/' + encodeURIComponent(output));

/** Stories' bottom dock: the last render's play bar and the timeline of the script. */
export function StoriesResultDock({
  draft,
  playerRef,
  canSaveCues,
  exporting,
  onSaveCues,
  onDownload,
  onMoveLine,
  onChangeLines,
}: ResultActions & {
  /** Move a line by dragging its clip; absent while editing is locked. */
  onMoveLine?: (id: string, slot: DropSlot) => void;
  /** Replace the script's lines from the timeline (blade, marks); absent while locked. */
  onChangeLines?: (lines: Draft['lines']) => void;
}) {
  const { t } = useTranslation();
  return (
    <StoryTimeline
      playerRef={playerRef}
      draft={draft}
      onMoveLine={onMoveLine}
      onChangeLines={onChangeLines}
      src={draft.output ? audioSrc(draft.output) : null}
      status={
        draft.output && (
          <div className="flex items-baseline gap-2 px-1 pt-0.5 text-[11px] text-muted-foreground">
            <h2 className="font-medium">{t('audiobook.last_completed_render')}</h2>
            {draft.outputFailedChapters > 0 && (
              <span>{t('audiobook.failed_note', { count: draft.outputFailedChapters })}</span>
            )}
          </div>
        )
      }
      actions={
        draft.output && (
          <>
            {canSaveCues && (
              <IconAction
                label={t('audiobook.download_cues')}
                icon={ListIcon}
                onClick={onSaveCues}
              />
            )}
            <IconAction
              label={t('audiobook.download')}
              icon={DownloadIcon}
              disabled={exporting}
              onClick={onDownload}
            />
          </>
        )
      }
    />
  );
}

/** The Audiobook page's last render: its notes, downloads and a chapter-synced player. */
export function AudiobookResult({
  draft,
  playerRef,
  canSaveCues,
  exporting,
  onSaveCues,
  onDownload,
}: ResultActions) {
  const { t } = useTranslation();
  return (
    <section className="shrink-0 space-y-3 border-t border-border/50 pt-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-medium">{t('audiobook.last_completed_render')}</h2>
          {draft.outputCachedChapters > 0 && (
            <p className="mt-0.5 text-xs text-muted-foreground">
              {t('audiobook.cached_note', { count: draft.outputCachedChapters })}
            </p>
          )}
          {draft.outputFailedChapters > 0 && (
            <p className="mt-0.5 text-xs text-muted-foreground">
              {t('audiobook.failed_note', { count: draft.outputFailedChapters })}
            </p>
          )}
        </div>
        <div className="flex items-center gap-1">
          {canSaveCues && (
            <Button variant="ghost" size="sm" onClick={onSaveCues}>
              <ListIcon />
              {t('audiobook.download_cues')}
            </Button>
          )}
          <Button variant="ghost" size="sm" disabled={exporting} onClick={onDownload}>
            <DownloadIcon />
            {t('audiobook.download')}
          </Button>
        </div>
      </div>
      <SyncedAudiobookPlayer
        playerRef={playerRef}
        src={audioSrc(draft.output)}
        script={draft.outputScript}
        chapters={draft.outputChapters}
      />
    </section>
  );
}
