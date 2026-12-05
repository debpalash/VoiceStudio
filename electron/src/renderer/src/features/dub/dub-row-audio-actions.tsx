import { HeadphonesIcon, LoaderCircleIcon, RefreshCwIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { DisabledReason } from '@/components/disabled-reason';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { MIN_SPOKEN_CUE_SECONDS } from './dub-issue-state';
import type { DubSegment } from './dub-session';
import type { DubTranscriptProps } from './dub-transcript-props';

/** A transcript row's speech controls: render and keep this line, or audition it. */
export function DubRowAudioActions({
  busy,
  code,
  generateTargets,
  livePreview,
  livePreviewEnabled,
  previewDubSegment,
  previewingSegmentId,
  regenerationBlock,
  segment,
  session,
  speechReady,
}: Pick<
  DubTranscriptProps,
  | 'busy'
  | 'code'
  | 'generateTargets'
  | 'livePreview'
  | 'livePreviewEnabled'
  | 'previewDubSegment'
  | 'previewingSegmentId'
  | 'regenerationBlock'
  | 'session'
> & { segment: DubSegment; speechReady: boolean }) {
  const { t } = useTranslation();
  const auditionReason = speechReady ? undefined : regenerationBlock;
  // Narration and auto-fitted subtitles also speak cues too short for a strict slot.
  const canFitShortSpeech = Boolean(
    session.narration?.enabled || (session.subtitleOnly && session.autoFitOverflow),
  );
  // One line can be re-rendered only into a track that already exists (#4617).
  const canRegenerate = Boolean(
    code &&
    session.tracks.includes(code) &&
    segment.text.trim() &&
    (canFitShortSpeech || segment.end - segment.start > MIN_SPOKEN_CUE_SECONDS),
  );
  const auditioning =
    previewingSegmentId === segment.id || livePreview.liveSegmentId === segment.id;
  return (
    <>
      {canRegenerate && (
        <DisabledReason reason={regenerationBlock}>
          {(describedBy) => (
            <Button
              size="icon-xs"
              variant="ghost"
              disabled={busy || Boolean(session.recovery || regenerationBlock)}
              aria-label={t('dub.regen_one')}
              aria-describedby={describedBy}
              title={t('dub.regen_one')}
              onClick={() => generateTargets([segment.id])}
            >
              <RefreshCwIcon />
            </Button>
          )}
        </DisabledReason>
      )}
      <DisabledReason reason={auditionReason}>
        {(describedBy) => (
          <Button
            size="icon-xs"
            variant="ghost"
            disabled={
              busy ||
              !segment.text.trim() ||
              Boolean(session.recovery || auditionReason) ||
              Boolean(previewingSegmentId)
            }
            aria-label={t('dub.live_preview')}
            aria-describedby={describedBy}
            aria-busy={auditioning}
            aria-pressed={livePreview.liveSegmentId === segment.id}
            className={cn(livePreview.liveSegmentId === segment.id && 'bg-primary/10 text-primary')}
            onClick={() => {
              if (speechReady || !livePreviewEnabled) void previewDubSegment(segment);
              else if (!auditionReason) livePreview.onToggle(segment);
            }}
          >
            {auditioning ? <LoaderCircleIcon className="animate-spin" /> : <HeadphonesIcon />}
          </Button>
        )}
      </DisabledReason>
    </>
  );
}
