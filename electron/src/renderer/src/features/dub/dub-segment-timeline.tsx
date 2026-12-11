import { useState } from 'react';
import { GanttChartIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { DubTimeline } from './dub-timeline';
import { dubCueEditDuration } from './dub-cue-playback';
import { useDubOnsets } from './use-dub-onsets';
import type { DubPageModel } from './use-dub-page-model';

const KEY = 'voicestudio.dub.segment-timeline';

function readShown() {
  try {
    return localStorage.getItem(KEY) === '1';
  } catch {
    return false;
  }
}

/** Whether the segment timeline shows under the picture, remembered on this device. */
export function useSegmentTimelineShown() {
  const [shown, setShown] = useState(readShown);
  const toggle = () =>
    setShown((value) => {
      const next = !value;
      try {
        localStorage.setItem(KEY, next ? '1' : '0');
      } catch {
        // The choice still applies until the page closes.
      }
      return next;
    });
  return [shown, toggle] as const;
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
  } = model;
  const wave = useDubOnsets(
    session.jobId,
    !session.subtitleOnly &&
      session.segments.length > 0 &&
      ['editing', 'done'].includes(session.phase),
  );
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
      />
    </div>
  );
}
