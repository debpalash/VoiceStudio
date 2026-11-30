import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { DubGenerationOptions } from './dub-generation-request';
import type { DubGuideStep } from './dub-project-guide';
import type { DubSegment, DubSession } from './dub-session';
import { useEffect, useLayoutEffect, useCallback, useRef, useMemo } from 'react';
import { revokeObjectUrl, createObjectUrl } from '@/lib/audio/object-url';
import { dubSourceRemovable, uploadDub, removeDubSource } from './dub-session';
import { type DubInputOptions } from './dub-input-selection';
import { dubSegmentIssues, MIN_SPOKEN_CUE_SECONDS } from './dub-issue-state';
import { speechPreviewFor } from './dub-speech-preview';

export interface DubAuditionsInput {
  segmentPreviewAbort: RefObject<AbortController | null>;
  sampleDownloadAbort: RefObject<AbortController | null>;
  segmentPreview: { jobId: string; id: string; url: string } | null;
  session: NoInfer<DubSession>;
  cancelling: boolean;
  localSource: { name: string; size: number; url?: string } | null;
  busy: boolean;
  setPreview: (track: string) => void;
  setLocalSource: Dispatch<SetStateAction<{ name: string; size: number; url?: string } | null>>;
  livePreview: {
    liveSegmentId: string | null;
    onEdit: (segment: DubSegment, text: string) => void;
    onToggle: (segment: DubSegment) => void;
    stop: () => void;
  };
  setSegmentPreview: Dispatch<SetStateAction<{ jobId: string; id: string; url: string } | null>>;
  setPreviewingSegmentId: Dispatch<SetStateAction<string | null>>;
  target: string;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  qcAbort: RefObject<AbortController | null>;
  setQcRunning: Dispatch<SetStateAction<boolean>>;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  setSelectedSegmentIds: Dispatch<SetStateAction<Set<string>>>;
  setExpandedSegmentId: Dispatch<SetStateAction<string | null>>;
  setEditingSegmentId: Dispatch<SetStateAction<string | null>>;
  cursors: RefObject<Map<string, number>>;
  setGenerationReview: Dispatch<
    SetStateAction<{
      options: DubGenerationOptions;
      segments?: DubSegment[];
      effectiveTts?: string;
    } | null>
  >;
  setGlossaryOpen: Dispatch<SetStateAction<boolean>>;
  setGlossaryCount: Dispatch<SetStateAction<number>>;
  setAudioOnlyPreview: Dispatch<SetStateAction<boolean>>;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  code: string | undefined;
}

/** Upload, audition cleanup and per-cue readiness. */
export function useDubAuditions({
  segmentPreviewAbort,
  sampleDownloadAbort,
  segmentPreview,
  session,
  cancelling,
  localSource,
  busy,
  setPreview,
  setLocalSource,
  livePreview,
  setSegmentPreview,
  setPreviewingSegmentId,
  target,
  setPasteTranslationOpen,
  qcAbort,
  setQcRunning,
  setSelectedSegmentId,
  setSelectedSegmentIds,
  setExpandedSegmentId,
  setEditingSegmentId,
  cursors,
  setGenerationReview,
  setGlossaryOpen,
  setGlossaryCount,
  setAudioOnlyPreview,
  guide,
  code,
}: DubAuditionsInput) {
  useEffect(() => () => segmentPreviewAbort.current?.abort(), []);
  useLayoutEffect(() => () => sampleDownloadAbort.current?.abort(), []);
  useEffect(() => () => revokeObjectUrl(segmentPreview?.url), [segmentPreview?.url]);

  const sourceRemovable = dubSourceRemovable(session, cancelling);
  useEffect(() => () => revokeObjectUrl(localSource?.url), [localSource]);
  const startUpload = (
    file: File,
    subtitles?: File,
    profileId?: string,
    options?: DubInputOptions,
  ) => {
    if (busy || cancelling || session.recovery) return false;
    setPreview('original');
    setLocalSource({
      name: file.name,
      size: file.size,
      url: file.size > 0 ? createObjectUrl(file) || undefined : undefined,
    });
    return uploadDub(file, subtitles, profileId, options);
  };
  const clearAuditions = useCallback(() => {
    livePreview.stop();
    segmentPreviewAbort.current?.abort();
    segmentPreviewAbort.current = null;
    setSegmentPreview(null);
    setPreviewingSegmentId(null);
  }, [livePreview.stop]);
  const auditionTarget = useRef(target);
  useLayoutEffect(() => {
    if (auditionTarget.current === target) return;
    auditionTarget.current = target;
    clearAuditions();
    setPasteTranslationOpen(false);
  }, [target, clearAuditions]);
  const removeVideo = async () => {
    if (!sourceRemovable || !(await removeDubSource())) return;
    clearAuditions();
    setPreview('original');
    setLocalSource(null);
  };

  const auditionJob = useRef(session.jobId);
  const cancelVerification = useCallback(() => {
    const controller = qcAbort.current;
    if (!controller) return;
    qcAbort.current = null;
    controller.abort();
    setQcRunning(false);
  }, []);
  useEffect(
    () => () => {
      qcAbort.current?.abort();
      qcAbort.current = null;
    },
    [],
  );
  const clearCueSelection = useCallback(() => {
    setSelectedSegmentId(null);
    setSelectedSegmentIds(new Set());
    setExpandedSegmentId(null);
    setEditingSegmentId(null);
    cursors.current.clear();
  }, []);
  useEffect(() => {
    if (auditionJob.current === session.jobId) return;
    auditionJob.current = session.jobId;
    cancelVerification();
    clearCueSelection();
    clearAuditions();
    setGenerationReview(null);
    setPasteTranslationOpen(false);
    setGlossaryOpen(false);
    setGlossaryCount(0);
    setAudioOnlyPreview(false);
  }, [session.jobId, cancelVerification, clearAuditions, clearCueSelection]);

  const segmentIssues = useMemo(() => dubSegmentIssues(session), [session]);
  const issueSeverities = useMemo(
    () => new Map(segmentIssues.map((issue) => [issue.segment.id, issue.severity])),
    [segmentIssues],
  );
  const canFitShortSpeech = Boolean(
    session.narration?.enabled || (session.subtitleOnly && session.autoFitOverflow),
  );
  const readySpeechIds = useMemo(
    () =>
      new Set(
        session.segments
          .filter(
            (segment) =>
              segment.text.trim() &&
              ((guide.audioReady &&
                (canFitShortSpeech || segment.end - segment.start > MIN_SPOKEN_CUE_SECONDS)) ||
                speechPreviewFor(segment, session, code)),
          )
          .map((segment) => segment.id),
      ),
    [
      session.segments,
      session.speechPreviews,
      session.target,
      session.steps,
      session.guidance,
      session.speed,
      session.instruct,
      session.voiceMatch,
      code,
      guide.audioReady,
      canFitShortSpeech,
    ],
  );
  return {
    sourceRemovable,
    startUpload,
    clearAuditions,
    removeVideo,
    cancelVerification,
    clearCueSelection,
    issueSeverities,
    readySpeechIds,
  };
}
