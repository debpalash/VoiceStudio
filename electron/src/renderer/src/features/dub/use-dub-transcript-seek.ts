import type { Dispatch, SetStateAction } from 'react';
import type { Virtualizer } from '@tanstack/react-virtual';
import type { CueBounds } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import { cuePlaybackBounds } from './dub-cue-playback';
import { requestPlaybackSeek } from '@/lib/audio/playback-clock';

export interface DubTranscriptSeekInput {
  session: NoInfer<DubSession>;
  playbackCuesByLang: { [k: string]: Record<string, CueBounds> };
  preview: string;
  hasMonitor: boolean;
  canSeekPreview: boolean;
  cueRangeForTrack: (track: string, cue: DubSegment | undefined) => CueBounds | undefined;
  playbackSource: string;
  source: string;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  segmentVirtualizer: Virtualizer<HTMLDivElement, Element>;
  setExpandedSegmentId: Dispatch<SetStateAction<string | null>>;
}

/** Cue seeking and transcript row selection. */
export function useDubTranscriptSeek({
  session,
  playbackCuesByLang,
  preview,
  hasMonitor,
  canSeekPreview,
  cueRangeForTrack,
  playbackSource,
  source,
  setSelectedSegmentId,
  segmentVirtualizer,
  setExpandedSegmentId,
}: DubTranscriptSeekInput) {
  const previewBounds = (segment: (typeof session.segments)[number]) =>
    cuePlaybackBounds(playbackCuesByLang, preview, segment);
  const seekToSegment = (segment: (typeof session.segments)[number]) => {
    if (!hasMonitor || !canSeekPreview) return;
    const bounds = cueRangeForTrack(preview, segment);
    if (!bounds) return;
    requestPlaybackSeek(playbackSource, bounds.start, {
      track: preview,
      mediaSource: source,
      cue: true,
      deferClamping: true,
    });
  };
  const selectTranscriptSegment = (id: string, seek = true) => {
    const index = session.segments.findIndex((segment) => segment.id === id);
    if (index < 0) return;
    setSelectedSegmentId(id);
    if (seek) seekToSegment(session.segments[index]);
    // CSS smooth scrolling can interrupt distant jumps as virtual rows are measured.
    requestAnimationFrame(() =>
      segmentVirtualizer.scrollToIndex(index, { align: 'center', behavior: 'instant' }),
    );
  };
  const openCueOptions = (id: string) => {
    setExpandedSegmentId(id);
    selectTranscriptSegment(id);
  };
  return { previewBounds, seekToSegment, selectTranscriptSegment, openCueOptions };
}
