import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { TFunction } from 'i18next';
import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { PublishedCuePlayback } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import { speechPreviewFor, speechPreviewKey, segmentAuditionRequest } from './dub-speech-preview';
import { beginAppActivity } from '@/lib/app-activity';
import { dubSession, applyDubQc } from './dub-session';
import { apiFetch, isAbortError, describeError, apiJson } from '@/lib/api/client';
import { createObjectUrl, revokeObjectUrl } from '@/lib/audio/object-url';
import { toast } from 'sonner';
import { translationTargetCode } from '@/lib/translation-targets';

export interface DubVerifyInput {
  session: NoInfer<DubSession>;
  previewingSegmentId: string | null;
  regenerationBlock: string | undefined;
  readySpeechIds: Set<string>;
  segmentPreviewAbort: RefObject<AbortController | null>;
  code: string | undefined;
  busy: boolean;
  livePreview: {
    liveSegmentId: string | null;
    onEdit: (segment: DubSegment, text: string) => void;
    onToggle: (segment: DubSegment) => void;
    stop: () => void;
  };
  setPreviewingSegmentId: Dispatch<SetStateAction<string | null>>;
  seekToSegment: (segment: DubSegment) => void;
  t: TFunction<'translation', undefined>;
  setSegmentPreview: Dispatch<SetStateAction<{ jobId: string; id: string; url: string } | null>>;
  preview: string;
  publishedMixes: PublishedCuePlayback | undefined;
  qcAbort: RefObject<AbortController | null>;
  narrationPending: boolean;
  queryClient: QueryClient;
  publishedPlayback: UseQueryResult<{ mixes: PublishedCuePlayback; sourceVoices: string[] }, Error>;
  publishedPlaybackKey: readonly [
    'dub-published-playback',
    string,
    Record<string, string> | undefined,
  ];
  playbackSource: string;
  setQcRunning: Dispatch<SetStateAction<boolean>>;
  switchPreview: (next: string) => void;
}

/** Cue preview and published-mix verification. */
export function useDubVerify({
  session,
  previewingSegmentId,
  regenerationBlock,
  readySpeechIds,
  segmentPreviewAbort,
  code,
  busy,
  livePreview,
  setPreviewingSegmentId,
  seekToSegment,
  t,
  setSegmentPreview,
  preview,
  publishedMixes,
  qcAbort,
  narrationPending,
  queryClient,
  publishedPlayback,
  publishedPlaybackKey,
  playbackSource,
  setQcRunning,
  switchPreview,
}: DubVerifyInput) {
  const previewDubSegment = async (segment: (typeof session.segments)[number]) => {
    if (!session.jobId || previewingSegmentId || !segment.text.trim()) return;
    if (regenerationBlock && !readySpeechIds.has(segment.id)) return;
    segmentPreviewAbort.current?.abort();
    const controller = new AbortController();
    const readyUrl = speechPreviewFor(segment, session, code);
    const inputs = speechPreviewKey(segment, session);
    if (busy && !readyUrl) return;
    livePreview.stop();
    // Saved takes are read back; a line without one is auditioned as before.
    const request = segmentAuditionRequest({
      jobId: session.jobId,
      segment,
      session,
      index: session.segments.findIndex((row) => row.id === segment.id),
      code,
      savedUrl: readyUrl,
      saved: readySpeechIds.has(segment.id),
    });
    const finishActivity = request.synthesizes ? beginAppActivity('synthesis') : () => {};
    segmentPreviewAbort.current = controller;
    setPreviewingSegmentId(segment.id);
    seekToSegment(segment);
    const stillCurrent = () => {
      const current = dubSession.state;
      const cue = current.segments.find((row) => row.id === segment.id);
      return (
        Boolean(cue) &&
        current.jobId === session.jobId &&
        current.playbackDraftId === session.playbackDraftId &&
        current.timingStrategy === session.timingStrategy &&
        cue!.start === segment.start &&
        cue!.end === segment.end &&
        speechPreviewKey(cue!, current) === inputs
      );
    };
    try {
      const response = await apiFetch(request.path, {
        ...request.init,
        signal: controller.signal,
      });
      const url = createObjectUrl(await response.blob());
      if (!url) throw new Error(t('player.unavailable'));
      if (controller.signal.aborted || !stillCurrent()) {
        revokeObjectUrl(url);
        return;
      }
      setSegmentPreview({ jobId: session.jobId, id: segment.id, url });
    } catch (error) {
      if (!controller.signal.aborted && !isAbortError(error) && stillCurrent())
        toast.error(t('tts_errors.error_prefix', { message: describeError(error) }));
    } finally {
      finishActivity();
      if (segmentPreviewAbort.current === controller) {
        segmentPreviewAbort.current = null;
        setPreviewingSegmentId(null);
      }
    }
  };
  const verificationLanguage = preview === 'original' ? session.tracks[0] : preview;
  const verificationPublication = publishedMixes?.[verificationLanguage]?.revision;
  const verifyDub = async () => {
    const language = verificationLanguage;
    const publication = verificationPublication;
    if (!session.jobId || !language || !publication || qcAbort.current || narrationPending) return;
    const sameTrack = () => {
      const current = dubSession.state;
      return (
        current.jobId === session.jobId &&
        current.playbackDraftId === session.playbackDraftId &&
        current.publishedRevisionByLang?.[language] ===
          session.publishedRevisionByLang?.[language] &&
        current.fingerprintsByLang?.[language] === session.fingerprintsByLang?.[language] &&
        // Another language publishing changes the query key, not this mix.
        queryClient
          .getQueriesData<typeof publishedPlayback.data>({
            queryKey: [publishedPlaybackKey[0], playbackSource],
          })
          .some(([, data]) => data?.mixes[language]?.revision === publication)
      );
    };
    const controller = new AbortController();
    qcAbort.current = controller;
    setQcRunning(true);
    const finishActivity = beginAppActivity('transcription');
    if (preview === 'original') switchPreview(language);
    try {
      const result = await apiJson<{
        segments: Array<{
          seg_id: string;
          drift: number;
          flagged: boolean;
          recognized_text: string;
          measured_start?: number | null;
          measured_end?: number | null;
          input?: { text: string; start: number; end: number } | null;
        }>;
      }>(
        `/dub/qc/${encodeURIComponent(session.jobId)}?lang=${encodeURIComponent(language)}&publication=${encodeURIComponent(publication)}`,
        {
          method: 'POST',
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted || !sameTrack()) return;
      const current = dubSession.state;
      const active = translationTargetCode(current.target) === language;
      const byId = new Map(current.segments.map((cue) => [cue.id, cue]));
      const applicable = result.segments.filter(({ seg_id, input }) => {
        const cue = byId.get(String(seg_id));
        if (!cue || !input) return false;
        const text = cue.translations?.[language] ?? (active ? cue.text : cue.text_original);
        return text === input.text && cue.start === input.start && cue.end === input.end;
      });
      applyDubQc(language, applicable);
      const flagged = applicable.filter((cue) => cue.flagged).length;
      const description =
        applicable.length < result.segments.length ? t('dub.qc_saved_mix') : undefined;
      if (flagged)
        toast.warning(t('dub.qc_result', { flagged, total: applicable.length }), { description });
      else if (applicable.length)
        toast.success(t('dub.qc_clean', { total: applicable.length }), { description });
      else if (description) toast.info(description);
    } catch (error) {
      if (!controller.signal.aborted && sameTrack())
        toast.error(t('dub.qc_failed', { message: describeError(error) }));
    } finally {
      finishActivity();
      if (qcAbort.current === controller) {
        qcAbort.current = null;
        setQcRunning(false);
      }
    }
  };
  return { previewDubSegment, verificationPublication, verifyDub };
}
