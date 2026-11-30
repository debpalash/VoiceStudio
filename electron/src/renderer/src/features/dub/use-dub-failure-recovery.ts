import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { TFunction } from 'i18next';
import type { CatalogueModel } from '@/features/settings/model-catalogue-query';
import type { DubSession } from './dub-session';
import { bestSplitPoint } from './dub-page-helpers';
import { splitDubSegment, DUB_AGENT_UNAVAILABLE, DUB_STOP_FAILED, resumeDub } from './dub-session';
import { dubErrorRevision } from './dub-issue-state';
import { apiJson, describeError } from '@/lib/api/client';
import { toast } from 'sonner';
import { useEffect } from 'react';

export interface DubFailureRecoveryInput {
  cursors: RefObject<Map<string, number>>;
  busy: boolean;
  session: DubSession;
  t: TFunction<'translation', undefined>;
  installedAsrModel: CatalogueModel | undefined;
  recoveringAsr: boolean;
  setRecoveringAsr: Dispatch<SetStateAction<boolean>>;
  mainScroll: RefObject<HTMLDivElement | null>;
}

/** Split handler, error presentation and ASR recovery. */
export function useDubFailureRecovery({
  cursors,
  busy,
  session,
  t,
  installedAsrModel,
  recoveringAsr,
  setRecoveringAsr,
  mainScroll,
}: DubFailureRecoveryInput) {
  const splitAtCursor = (id: string, text: string) => {
    const remembered = cursors.current.get(id);
    const point =
      remembered && remembered > 0 && remembered < text.length ? remembered : bestSplitPoint(text);
    if (point > 0) splitDubSegment(id, point);
  };
  const savedGenerationError =
    !busy &&
    session.lastGenerationError?.language === session.target &&
    (!session.lastGenerationError.segment_id ||
      session.lastGenerationError.revision ===
        dubErrorRevision(session, session.lastGenerationError.segment_id, session.target))
      ? session.lastGenerationError
      : undefined;
  const errorMessage = session.asrModelMissing
    ? null
    : session.error === DUB_AGENT_UNAVAILABLE
      ? t('dub_workflow.cinematic_no_llm')
      : session.error === DUB_STOP_FAILED || session.error === 'Cancellation could not be confirmed'
        ? t('dub_workflow.stop_failed')
        : session.error || savedGenerationError?.reason;
  const failedSpeechSegmentId =
    session.event?.type === 'error' &&
    ['dub_speech_missing', 'dub_timing_overflow'].includes(String(session.event.error_code))
      ? session.event.segment_id
      : savedGenerationError?.segment_id;
  const failedSpeechRow =
    typeof failedSpeechSegmentId === 'string'
      ? session.segments.findIndex((segment) => segment.id === failedSpeechSegmentId)
      : -1;
  const recoverWithInstalledAsr = async () => {
    if (!installedAsrModel || recoveringAsr) return;
    setRecoveringAsr(true);
    try {
      await apiJson('/engines/select', {
        method: 'POST',
        body: JSON.stringify({
          family: 'asr',
          backend_id: 'faster-whisper',
          model_id: installedAsrModel.repo_id,
        }),
      });
      await resumeDub();
    } catch (error) {
      toast.error(describeError(error));
    } finally {
      setRecoveringAsr(false);
    }
  };
  useEffect(() => {
    if (errorMessage) mainScroll.current?.scrollTo({ top: 0 });
  }, [errorMessage]);
  return {
    splitAtCursor,
    errorMessage,
    failedSpeechSegmentId,
    failedSpeechRow,
    recoverWithInstalledAsr,
  };
}
