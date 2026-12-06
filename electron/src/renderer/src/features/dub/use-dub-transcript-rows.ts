import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { DubSession } from './dub-session';
import { useDubLivePreview } from './use-dub-live-preview';
import { useDubOnsets } from './use-dub-onsets';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useLayoutEffect, useRef } from 'react';

export interface DubTranscriptRowsInput {
  livePreviewEnabled: boolean;
  code: string | undefined;
  ttsBlocker: 'engine' | 'loading' | null;
  busy: boolean;
  session: DubSession;
  target: string;
  mainScroll: RefObject<HTMLDivElement | null>;
  segmentScrollMargin: number;
  segmentList: RefObject<HTMLDivElement | null>;
  mainScrollContent: RefObject<HTMLDivElement | null>;
  setSegmentScrollMargin: Dispatch<SetStateAction<number>>;
}

/** Live preview, onsets and the transcript row virtualizer. */
export function useDubTranscriptRows({
  livePreviewEnabled,
  code,
  ttsBlocker,
  busy,
  session,
  target,
  mainScroll,
  segmentScrollMargin,
  segmentList,
  mainScrollContent,
  setSegmentScrollMargin,
}: DubTranscriptRowsInput) {
  const livePreview = useDubLivePreview({
    enabled:
      livePreviewEnabled && Boolean(code) && ttsBlocker === null && !busy && !session.recovery,
    language: target,
  });
  const timelineOnsets = useDubOnsets(
    session.jobId,
    !session.subtitleOnly &&
      session.segments.length > 0 &&
      ['editing', 'done'].includes(session.phase),
  );
  const segmentVirtualizer = useVirtualizer({
    count: session.segments.length,
    getScrollElement: () => mainScroll.current,
    estimateSize: () => 72,
    // Rows are heavy (editors, takes, pickers); each extra one costs every visit.
    overscan: 4,
    getItemKey: (index) => session.segments[index]?.id ?? index,
    scrollMargin: segmentScrollMargin,
  });
  // Re-checked after every render: the transcript remounts when Dubbing moves
  // between its docked and stacked layouts, and the margin must be measured
  // on the elements now on screen, not the ones that left.
  const watched = useRef<{ elements: unknown[]; stop: () => void } | null>(null);
  useLayoutEffect(() => {
    const list = segmentList.current;
    const scroll = mainScroll.current;
    const content = mainScrollContent.current;
    const elements = [list, scroll, content, session.segments.length];
    if (watched.current?.elements.every((item, index) => item === elements[index])) return;
    watched.current?.stop();
    watched.current = { elements, stop: () => {} };
    if (!list || !scroll || !content) return;
    // Measure in the virtualizer's scroll context, not an unrelated offset parent.
    const measure = () =>
      setSegmentScrollMargin(
        list.getBoundingClientRect().top - scroll.getBoundingClientRect().top + scroll.scrollTop,
      );
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(scroll);
    // Include recovery/error notices that can move the list without resizing the scrollport.
    observer.observe(content);
    watched.current.stop = () => observer.disconnect();
  });
  useLayoutEffect(
    () => () => {
      watched.current?.stop();
      watched.current = null;
    },
    [],
  );
  return { livePreview, timelineOnsets, segmentVirtualizer };
}
