import { DubMonitorCue } from './dub-monitor-cue';
import { DubReviewTransport } from './dub-review-controls';
import { languageTagName } from '@/lib/language-variants';
import { DubMediaPreview } from './dub-media-preview';
import { DisabledReason } from '@/components/disabled-reason';
import { FilmIcon } from 'lucide-react';
import { DubExportButton } from './dub-export-popover';
import { Button } from '@/components/ui/button';
import { apiPath } from '@/lib/api/client';
import { cn } from '@/lib/utils';
import { switchDubEditingLanguage } from './dub-session';
import type { DubPageModel } from './use-dub-page-model';
import {
  DubSegmentTimeline,
  SegmentTimelineToggle,
  useSegmentTimelineShown,
} from './dub-segment-timeline';

export function DubMonitor({ model }: { model: DubPageModel }) {
  const {
    t,
    i18n,
    session,
    playbackSource,
    previewPlayer,
    previewHandoff,
    auditionSource,
    previewPosition,
    setEditingSegmentId,
    busy,
    guide,
    previewTracks,
    sidebarCollapsed,
    preview,
    previewLanguage,
    publishedPlayback,
    publishedMixes,
    publicationLookupUnavailable,
    canSeekPreview,
    editsDifferentTrack,
    canEditPreviewCue,
    nextStepBlock,
    job,
    previewPublication,
    previewAudio,
    splitWorkspace,
    monitorResize,
    source,
    previewBounds,
    selectTranscriptSegment,
    switchPreview,
    restorePreviewPosition,
    selectGuideStep,
    code,
    completedAudioUrl,
    completePublication,
    completeRevision,
    previewMix,
    audioOnlyPreview,
    setAudioOnlyPreview,
    capturePreviewPosition,
    exportGuide,
  } = model;
  const [timelineShown, toggleTimeline] = useSegmentTimelineShown();
  const timelineAvailable = !session.subtitleOnly && session.segments.length > 0;
  return (
    <section
      ref={monitorResize.host}
      data-slot="dub-monitor"
      aria-label={t('dub.preview')}
      className="relative flex min-h-0 min-w-0 shrink-0 flex-col border-b border-border/60"
    >
      <header
        data-dock-handle=""
        className="flex min-h-10 items-center gap-2 border-b border-border/50 bg-card/35 px-3 py-1"
      >
        <h2 className="me-auto flex min-w-0 items-center gap-2 text-sm font-semibold">
          <FilmIcon className="size-4 shrink-0 text-primary" />
          <span className="truncate">{t('dub.preview')}</span>
        </h2>
        <div
          className="flex min-w-0 items-center gap-1 overflow-x-auto rounded-md bg-muted/40 p-0.5"
          aria-label={t('dub.preview')}
          role="group"
        >
          {(session.subtitleOnly ? previewTracks : ['original', ...previewTracks]).map((track) => (
            <Button
              key={track}
              size="xs"
              className="shrink-0"
              variant={preview === track ? 'secondary' : 'ghost'}
              aria-pressed={preview === track}
              onClick={() => switchPreview(track)}
            >
              {track === 'original'
                ? t('dub.original_audio')
                : languageTagName(track, i18n.language)}
            </Button>
          ))}
        </div>
        <DubExportButton
          disabled={busy || Boolean(session.recovery)}
          session={session}
          code={code}
          audioReady={guide.audioReady}
          hasMonitor
          locked={busy || Boolean(session.recovery)}
          completedAudioUrl={completedAudioUrl}
          job={job}
          completePublication={completePublication}
          completeRevision={completeRevision}
          previewMix={previewMix}
          audioOnlyPreview={audioOnlyPreview}
          setAudioOnlyPreview={setAudioOnlyPreview}
          capturePreviewPosition={capturePreviewPosition}
          exportGuide={exportGuide}
        />
      </header>
      <div
        data-slot="dub-monitor-picture"
        data-kind={previewAudio ? 'audio' : 'video'}
        className={cn('relative grid min-w-0 items-center bg-black', previewAudio && 'px-5 py-2')}
      >
        <DubMediaPreview
          key={playbackSource}
          sourceKey={playbackSource}
          track={preview}
          src={source}
          allowCueSeeks={canSeekPreview}
          kind={previewAudio ? 'audio' : 'video'}
          poster={apiPath(`/dub/thumb/${job}`)}
          playerRef={previewPlayer}
          onMetadata={restorePreviewPosition}
          onCanPlay={restorePreviewPosition}
          onLoadError={
            previewPublication
              ? () => {
                  void publishedPlayback.refetch();
                }
              : undefined
          }
          onPlaybackPosition={(media, appliedSeek) => {
            if (!Number.isFinite(media.currentTime)) return;
            if (appliedSeek) {
              auditionSource.current = appliedSeek.end === undefined ? null : source;
            } else if (media.paused || media.ended) {
              auditionSource.current = null;
            }
            const handoff = previewHandoff.current;
            if (appliedSeek && handoff && appliedSeek.id > handoff.seekId) {
              previewHandoff.current = null;
              if (handoff.play && !appliedSeek.play && media.paused)
                void media.play().catch(() => {});
            }
            previewPosition.current = {
              source: playbackSource,
              url: source,
              time: media.currentTime,
              play: !media.paused && !media.ended,
            };
          }}
        />
      </div>
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-2 border-t border-border/50 bg-card/45 px-3 py-1">
        {!(publicationLookupUnavailable && preview !== 'original') && (
          <DubMonitorCue
            playbackSource={playbackSource}
            segments={session.segments}
            playbackBounds={previewBounds}
            publishedCues={publishedMixes?.[preview]?.cues}
            disabled={busy || Boolean(session.recovery) || !canEditPreviewCue || !canSeekPreview}
            onEdit={(id) => {
              if (!canEditPreviewCue) return;
              if (
                editsDifferentTrack &&
                previewLanguage &&
                !switchDubEditingLanguage({ lang: previewLanguage, code: preview })
              )
                return;
              selectTranscriptSegment(id, false);
              setEditingSegmentId(id);
            }}
          />
        )}
        {canSeekPreview && <DubReviewTransport />}
        {timelineAvailable && (
          <SegmentTimelineToggle
            shown={timelineShown}
            onToggle={toggleTimeline}
            label={t('stories.timeline')}
          />
        )}
        {sidebarCollapsed && !guide.audioReady && !busy && (
          <DisabledReason reason={nextStepBlock}>
            {(describedBy) => (
              <Button
                size="xs"
                variant="secondary"
                disabled={Boolean(session.recovery || nextStepBlock)}
                aria-describedby={describedBy}
                onClick={() => selectGuideStep(guide.nextStep)}
              >
                {t('dub.guide_next')} {t('dub.guide_' + guide.nextStep)}
              </Button>
            )}
          </DisabledReason>
        )}
      </div>
      {timelineAvailable && timelineShown && <DubSegmentTimeline model={model} />}
      {splitWorkspace && (
        <div
          {...monitorResize.separatorProps}
          aria-label={t('dub.preview')}
          className="dub-monitor-divider workspace-resize-handle absolute inset-y-0 -end-1.5 z-20 hidden w-3 cursor-col-resize touch-none outline-none"
        />
      )}
    </section>
  );
}
