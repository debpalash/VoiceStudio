import { useMemo, useState } from 'react';
import { GanttChartIcon, Rows3Icon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { apiPath } from '@/lib/api/client';
import { requestPlaybackRange } from '@/lib/audio/playback-clock';
import { DubTimeline } from './dub-timeline';
import { dubCueEditDuration } from './dub-cue-playback';
import { dubPreservesBackground } from './dub-flow-state';
import type { LaneClip } from './dub-lanes';
import { DubTrackLanes } from './dub-track-lanes';
import { useDubOnsets } from './use-dub-onsets';
import type { DubPageModel } from './use-dub-page-model';

const KEY = 'voicestudio.dub.segment-timeline';

const TRACKS_KEY = 'voicestudio.dub.timeline-tracks';

function useRememberedFlag(key: string) {
  const [shown, setShown] = useState(() => {
    try {
      return localStorage.getItem(key) === '1';
    } catch {
      return false;
    }
  });
  const toggle = () =>
    setShown((value) => {
      const next = !value;
      try {
        localStorage.setItem(key, next ? '1' : '0');
      } catch {
        // The choice still applies until the page closes.
      }
      return next;
    });
  return [shown, toggle] as const;
}

/** Whether the segment timeline shows under the picture, remembered on this device. */
export function useSegmentTimelineShown() {
  return useRememberedFlag(KEY);
}

export function SegmentTimelineToggle({
  shown,
  onToggle,
  label,
}: {
  shown: boolean;
  onToggle: () => void;
  label: string;
}) {
  return (
    <Button
      size="xs"
      variant={shown ? 'secondary' : 'ghost'}
      aria-pressed={shown}
      title={label}
      onClick={onToggle}
    >
      <GanttChartIcon />
      {label}
    </Button>
  );
}

/**
 * Every line on one horizontal timeline under the picture, over the source
 * audio's waveform (#4717): drag a line's edges to take in a word its clip
 * missed, or move the whole line, then listen to it.
 */
export function DubSegmentTimeline({ model }: { model: DubPageModel }) {
  const {
    session,
    busy,
    playbackSource,
    preview,
    source,
    canSeekPreview,
    previewingSegmentId,
    selectedSegmentId,
    selectTranscriptSegment,
    cueRangeForTrack,
    readySpeechIds,
    regenerationBlock,
    issueSeverities,
    previewDubSegment,
    previewPlayer,
    previewTracks,
    code,
    publishedMixes,
    publicationLookupUnavailable,
    job,
  } = model;
  const { t } = useTranslation();
  const [tracksShown, toggleTracks] = useRememberedFlag(TRACKS_KEY);
  const wave = useDubOnsets(
    session.jobId,
    !session.subtitleOnly &&
      session.segments.length > 0 &&
      ['editing', 'done'].includes(session.phase),
  );
  const dubbed = preview === 'original' ? code : preview;
  const hasDub = Boolean(
    tracksShown && dubbed && previewTracks.includes(dubbed) && !publicationLookupUnavailable,
  );
  const clips = useMemo<LaneClip[]>(
    () =>
      hasDub
        ? session.segments.flatMap((segment, index) => {
            const bounds = cueRangeForTrack(dubbed!, segment);
            return bounds && bounds.end > bounds.start
              ? [{ id: segment.id, index, start: bounds.start, end: bounds.end }]
              : [];
          })
        : [],
    [hasDub, dubbed, session.segments, cueRangeForTrack],
  );
  // Lane audio is only fetched and played once Tracks is on.
  const lanes = () => {
    const publication = dubbed ? publishedMixes?.[dubbed]?.revision : undefined;
    return {
      sources: {
        original: apiPath(`/dub/stem/${job}/vocals`),
        background: apiPath(`/dub/stem/${job}/background`),
        dubbed: hasDub
          ? apiPath(
              `/dub/download-audio/${job}?lang=${encodeURIComponent(dubbed!)}&preserve_bg=false${
                publication ? `&publication=${encodeURIComponent(publication)}` : ''
              }`,
            )
          : undefined,
      },
      master: previewPlayer,
      masterRevision: `${playbackSource} ${source}`,
      previewIsDub: preview !== 'original',
      previewHasBackground: dubPreservesBackground(session),
      backgroundLevel: (session.exportOptions?.bedLevel ?? 100) / 100,
      sourceDuration: session.duration || 0,
      peaks: wave.source === 'vocals' ? wave.peaks : undefined,
      clips,
      selectedId: selectedSegmentId,
      onSelect: selectTranscriptSegment,
      // Only offered while the dubbed lane plays, so the clip is on the preview's timeline.
      onPlayClip: (id: string) => {
        const clip = clips.find((item) => item.id === id);
        if (clip && canSeekPreview)
          requestPlaybackRange(playbackSource, clip.start, clip.end, preview, source);
      },
      playbackSource,
    };
  };
  return (
    <div data-slot="dub-segment-timeline" className="shrink-0 border-t border-border/50 bg-card/30">
      <DubTimeline
        playbackSource={playbackSource}
        playbackTrack={preview}
        playbackMediaSource={source}
        canPlay={canSeekPreview}
        canScrub={Boolean(source)}
        segments={session.segments}
        disabled={busy || Boolean(session.recovery)}
        mediaDuration={dubCueEditDuration(session)}
        onsets={wave.onsets}
        peaks={wave.peaks}
        previewingId={previewingSegmentId}
        selectedId={selectedSegmentId}
        onSelect={selectTranscriptSegment}
        playbackBounds={(segment) => cueRangeForTrack(preview, segment)}
        readyIds={readySpeechIds}
        auditionBlocked={regenerationBlock}
        issueSeverities={issueSeverities}
        onPreviewSegment={(segment) => void previewDubSegment(segment)}
        toolbar={
          <Button
            size="xs"
            variant={tracksShown ? 'secondary' : 'ghost'}
            aria-pressed={tracksShown}
            onClick={toggleTracks}
          >
            <Rows3Icon />
            {t('exportModal.tracks')}
          </Button>
        }
        renderLanes={tracksShown ? (view) => <DubTrackLanes {...lanes()} {...view} /> : undefined}
      />
    </div>
  );
}
