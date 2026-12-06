import { useEffect } from 'react';
import { useStore } from '@tanstack/react-store';
import { requestPlaybackRange, usePlaybackValue } from '@/lib/audio/playback-clock';
import { isImeComposing } from '@/lib/ime';
import type { DubPageModel } from './use-dub-page-model';
import {
  dubReview,
  isReviewed,
  reviewScope,
  setReviewLoop,
  setReviewed,
  stepReviewRate,
} from './dub-review';

/** Keys belong to whatever control already uses them: typing, menus, sliders, buttons. */
const ownsKeys = (target: EventTarget | null, key: string) =>
  target instanceof HTMLElement &&
  (target.isContentEditable ||
    Boolean(
      target.closest(
        'input, textarea, select, [role="slider"], [role="menu"], [role="listbox"], [role="dialog"], [role="tablist"], [aria-modal="true"]',
      ),
    ) ||
    (key === ' ' &&
      Boolean(target.closest('button, a, summary, [role="button"], [role="switch"]'))));

const setPlayerRate = (player: HTMLMediaElement, rate: number) => {
  if (player.playbackRate !== rate) player.playbackRate = rate;
};

/**
 * Reviewing by ear without the mouse: step through lines, play or loop the
 * current one, compare with the original, change speed and mark lines checked.
 */
export function useDubReviewKeys(model: DubPageModel) {
  const {
    session,
    selectedSegmentId,
    selectTranscriptSegment,
    previewPlayer,
    playbackSource,
    preview,
    source,
    cueRangeForTrack,
    canSeekPreview,
    hasMonitor,
    switchPreview,
    previewTracks,
    code,
    landing,
  } = model;
  const { rate, loop } = useStore(dubReview, (state) => state);
  const selected = session.segments.find((segment) => segment.id === selectedSegmentId);
  const bounds = hasMonitor && canSeekPreview ? cueRangeForTrack(preview, selected) : undefined;
  const play = () => {
    if (bounds) requestPlaybackRange(playbackSource, bounds.start, bounds.end, preview, source);
  };

  // The player keeps the chosen speed across track switches and new renders.
  useEffect(() => {
    const player = previewPlayer.current;
    if (!player) return;
    const apply = () => setPlayerRate(player, rate);
    apply();
    player.addEventListener('loadedmetadata', apply);
    return () => player.removeEventListener('loadedmetadata', apply);
  }, [previewPlayer, rate, source, preview, hasMonitor]);

  // Looping: when the selected line's range has played out, play it again.
  const ended = usePlaybackValue(playbackSource, (clock) =>
    Boolean(
      loop &&
      bounds &&
      !clock.seek &&
      clock.time >= bounds.end - 0.04 &&
      // Only a line that just played out; scrubbing elsewhere is left alone.
      clock.time <= bounds.end + 0.5,
    ),
  );
  const loopStart = bounds?.start;
  const loopEnd = bounds?.end;
  useEffect(() => {
    if (!ended || loopStart === undefined || loopEnd === undefined) return;
    const again = window.setTimeout(
      () => requestPlaybackRange(playbackSource, loopStart, loopEnd, preview, source),
      180,
    );
    return () => window.clearTimeout(again);
  }, [ended, loopStart, loopEnd, playbackSource, preview, source]);

  useEffect(() => {
    if (landing || !session.segments.length) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        isImeComposing(event) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        ownsKeys(event.target, event.key)
      )
        return;
      const index = session.segments.findIndex((segment) => segment.id === selectedSegmentId);
      const go = (step: number) => {
        const next = session.segments[index < 0 ? 0 : index + step];
        if (next) selectTranscriptSegment(next.id);
      };
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      const actions: Record<string, () => void> = {
        ArrowDown: () => go(1),
        ArrowUp: () => go(-1),
        ' ': play,
        l: () => setReviewLoop(!dubReview.state.loop),
        ',': () => stepReviewRate(-1),
        '.': () => stepReviewRate(1),
        o: () => {
          if (preview !== 'original') switchPreview('original');
          else if (code && previewTracks.includes(code)) switchPreview(code);
        },
        r: () => {
          if (!selected) return;
          const scope = reviewScope(session.jobId, code);
          const done = isReviewed(dubReview.state.reviewed, scope, selected);
          setReviewed(scope, selected, !done);
          // Marking a line checked moves on to the next one.
          if (!done) go(1);
        },
      };
      const action = actions[key];
      if (!action || (event.shiftKey && key !== ' ')) return;
      event.preventDefault();
      action();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });
}
