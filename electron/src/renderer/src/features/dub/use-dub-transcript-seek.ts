import type { Dispatch, SetStateAction } from 'react';
import type { Virtualizer } from '@tanstack/react-virtual';
import type { CueBounds } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import { cuePlaybackBounds } from './dub-cue-playback';
import { requestPlaybackSeek } from '@/lib/audio/playback-clock';
import { flash, prefersReducedMotion } from '@/lib/motion';

export interface DubTranscriptSeekInput {
  session: DubSession;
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
    // The picture marks the jump, so the eye ties the line to the frame.
    flash(document.querySelector('[data-slot="dub-monitor-picture"]'), 500);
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
    requestAnimationFrame(() => {
      const scroller = segmentVirtualizer.scrollElement;
      const find = () =>
        scroller?.querySelector<HTMLElement>(`[data-dub-row-id=${JSON.stringify(id)}]`);
      const row = find();
      // A line already on the page glides to the middle and lights up.
      if (scroller && row && typeof scroller.scrollTo === 'function' && !prefersReducedMotion()) {
        const box = scroller.getBoundingClientRect();
        const rect = row.getBoundingClientRect();
        scroller.scrollTo({
          top: scroller.scrollTop + rect.top - box.top - (box.height - rect.height) / 2,
          behavior: 'smooth',
        });
        flash(row);
        return;
      }
      // A distant one jumps: smooth scrolling is interrupted as virtual rows are measured.
      segmentVirtualizer.scrollToIndex(index, { align: 'center', behavior: 'instant' });
      requestAnimationFrame(() => flash(find()));
    });
  };
  const openCueOptions = (id: string) => {
    setExpandedSegmentId(id);
    selectTranscriptSegment(id);
  };
  return { previewBounds, seekToSegment, selectTranscriptSegment, openCueOptions };
}
