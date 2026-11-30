import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { CueBounds } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import { useLayoutEffect, useCallback, useEffect } from 'react';
import {
  resetPlaybackClock,
  getAppliedPlaybackSeekId,
  getPlaybackSeekId,
  requestPlaybackRange,
  publishPlaybackClock,
} from '@/lib/audio/playback-clock';
import { dubStageKey, dubProgressPercent } from './dub-task-status';
import { isImeComposing } from '@/lib/ime';
import { isFindBarTarget } from './use-segment-find';
import {
  redoDubEdit,
  undoDubEdit,
  splitDubSegment,
  mergeDubSegment,
  planDubIncremental,
} from './dub-session';
import { isAbortError } from '@/lib/api/client';

export interface DubPreviewPlaybackInput {
  previewHandoff: RefObject<{ time: number; play: boolean; seekId: number } | null>;
  pendingCueRange: RefObject<{ cueId: string; track: string; seekId: number } | null>;
  auditionSource: RefObject<string | null>;
  previewPosition: RefObject<{ source: string; url: string; time: number; play: boolean } | null>;
  playbackSource: string;
  source: string;
  previewPlayer: RefObject<HTMLMediaElement | null>;
  preview: string;
  setPreview: (track: string) => void;
  canSeekPreview: boolean;
  cueRangeForTrack: (track: string, cue: DubSegment | undefined) => CueBounds | undefined;
  session: NoInfer<DubSession>;
  busy: boolean;
  selectedSegmentId: string | null;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  setSelectedSegmentIds: Dispatch<SetStateAction<Set<string>>>;
  code: string | undefined;
  fingerprints: Record<string, string> | undefined;
  target: string;
  setIncrementalResult: Dispatch<
    SetStateAction<{ scope: object; stale: string[]; fresh: string[] } | null>
  >;
  incrementalScope: { code: string | undefined; target: string };
}

/** Preview position capture and restore, and stage-driven playback effects. */
export function useDubPreviewPlayback({
  previewHandoff,
  pendingCueRange,
  auditionSource,
  previewPosition,
  playbackSource,
  source,
  previewPlayer,
  preview,
  setPreview,
  canSeekPreview,
  cueRangeForTrack,
  session,
  busy,
  selectedSegmentId,
  setSelectedSegmentId,
  setSelectedSegmentIds,
  code,
  fingerprints,
  target,
  setIncrementalResult,
  incrementalScope,
}: DubPreviewPlaybackInput) {
  useLayoutEffect(() => {
    previewHandoff.current = null;
    pendingCueRange.current = null;
    auditionSource.current = null;
    previewPosition.current = null;
    return () => resetPlaybackClock(playbackSource);
  }, [playbackSource]);
  useLayoutEffect(() => {
    const previous = previewPosition.current;
    if (previous?.source === playbackSource && previous.url !== source && !previewHandoff.current) {
      previewHandoff.current = {
        time: previous.time,
        play: previous.play,
        seekId: getAppliedPlaybackSeekId(playbackSource),
      };
    }
  }, [playbackSource, source]);
  const capturePreviewPosition = (stopAudition = false) => {
    const player = previewPlayer.current;
    if (player && !previewHandoff.current) {
      previewHandoff.current = {
        time: Number.isFinite(player.currentTime) ? player.currentTime : 0,
        play: !player.paused && !(stopAudition && auditionSource.current === source),
        seekId: getAppliedPlaybackSeekId(playbackSource),
      };
    }
  };
  const switchPreview = (next: string) => {
    if (next === preview) return;
    if (pendingCueRange.current?.track !== next) pendingCueRange.current = null;
    capturePreviewPosition(true);
    setPreview(next);
  };
  const restorePreviewPosition = useCallback(() => {
    const player = previewPlayer.current;
    const handoff = previewHandoff.current;
    const range = pendingCueRange.current;
    if (!player) return;
    // Keep a Listen request for this track until seeking is possible.
    if (canSeekPreview || range?.track !== preview) pendingCueRange.current = null;
    const latestSeek = getPlaybackSeekId(playbackSource, preview);
    if (canSeekPreview && range?.track === preview && latestSeek <= range.seekId) {
      const bounds = cueRangeForTrack(
        preview,
        session.segments.find((cue) => cue.id === range.cueId),
      );
      if (bounds && (!Number.isFinite(player.duration) || bounds.start < player.duration)) {
        requestPlaybackRange(playbackSource, bounds.start, bounds.end, preview, source);
        return;
      }
    }
    previewHandoff.current = null;
    if (!handoff || latestSeek > handoff.seekId) return;
    const duration = Number.isFinite(player.duration) ? player.duration : handoff.time;
    if (!player.seeking && player.currentTime === 0)
      player.currentTime = Math.max(0, Math.min(handoff.time, duration));
    publishPlaybackClock(playbackSource, player.currentTime, player.duration);
    previewPosition.current = {
      source: playbackSource,
      url: source,
      time: player.currentTime,
      play: handoff.play,
    };
    if (handoff.play) void player.play().catch(() => {});
  }, [canSeekPreview, cueRangeForTrack, playbackSource, preview, session.segments, source]);
  // Metadata/canplay may have fired while seeking was still blocked; apply the
  // retained Listen range as soon as seeking opens up.
  useEffect(() => {
    const player = previewPlayer.current;
    if (
      canSeekPreview &&
      player &&
      player.readyState >= 1 &&
      pendingCueRange.current?.track === preview
    )
      restorePreviewPosition();
  }, [canSeekPreview, preview, restorePreviewPosition]);
  const stage = dubStageKey(session);
  const progressPercent = dubProgressPercent(session);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        isImeComposing(event) ||
        event.repeat ||
        !(event.ctrlKey || event.metaKey) ||
        busy ||
        session.recovery
      )
        return;
      const key = event.key.toLowerCase();
      const field = event.target;
      if (key === 'z') {
        // The find and replace inputs keep their own text undo.
        if (isFindBarTarget(field)) return;
        // Other inputs keep their own undo; only segment text shares the transcript history.
        const editing =
          field instanceof HTMLElement &&
          (field.matches('input, textarea') || field.isContentEditable);
        if (editing && !(field instanceof HTMLTextAreaElement && field.dataset.segmentId)) return;
        event.preventDefault();
        if (event.shiftKey) redoDubEdit();
        else undoDubEdit();
        return;
      }
      if (!(field instanceof HTMLTextAreaElement)) return;
      const id = field.dataset.segmentId;
      if (!id) return;
      if (key === 'd') {
        event.preventDefault();
        splitDubSegment(id, field.selectionStart);
      } else if (key === 'm') {
        event.preventDefault();
        mergeDubSegment(id, event.shiftKey ? 'prev' : 'next');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, session.recovery]);
  useEffect(() => {
    if (selectedSegmentId && !session.segments.some((segment) => segment.id === selectedSegmentId))
      setSelectedSegmentId(null);
  }, [selectedSegmentId, session.segments]);
  useEffect(() => {
    setSelectedSegmentIds(
      (current) =>
        new Set([...current].filter((id) => session.segments.some((segment) => segment.id === id))),
    );
  }, [session.segments]);
  useEffect(() => {
    if (session.narration?.enabled || session.phase !== 'done' || !code || !fingerprints) {
      return;
    }
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      void planDubIncremental(code, controller.signal, target)
        .then((plan) => {
          if (plan && !controller.signal.aborted)
            setIncrementalResult({ ...plan, scope: incrementalScope });
        })
        .catch((error) => {
          if (!isAbortError(error)) console.warn('Could not plan incremental dub:', error);
        });
    }, 250);
    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [
    code,
    target,
    fingerprints,
    incrementalScope,
    session.phase,
    session.segments,
    session.voiceMatch,
    session.narration?.enabled,
  ]);
  return { capturePreviewPosition, switchPreview, restorePreviewPosition, stage, progressPercent };
}
