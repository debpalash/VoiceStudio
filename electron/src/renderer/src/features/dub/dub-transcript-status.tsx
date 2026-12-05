import { dubInputSelection } from './dub-input-selection';
import { PipelineFailure } from '@/components/pipeline-failure';
import { DubEmptyState } from './dub-empty-state';
import { DubbingDemo } from './dubbing-demo';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { apiFetch } from '@/lib/api/client';
import { dismissDubError, dubSession, transcribeDub } from './dub-session';
import { useTranslation } from 'react-i18next';
import type { DubTranscriptProps } from './dub-transcript-props';

export function DubTranscriptStatus({
  busy,
  demoDismissed,
  errorMessage,
  failedSpeechRow,
  failedSpeechSegmentId,
  input,
  landing,
  localSource,
  openCueOptions,
  sampleDownloadAbort,
  session,
  sourcePanel,
  setDemoDismissed,
  startUpload,
}: Pick<
  DubTranscriptProps,
  | 'busy'
  | 'demoDismissed'
  | 'errorMessage'
  | 'failedSpeechRow'
  | 'failedSpeechSegmentId'
  | 'input'
  | 'landing'
  | 'localSource'
  | 'openCueOptions'
  | 'sampleDownloadAbort'
  | 'session'
  | 'sourcePanel'
  | 'setDemoDismissed'
  | 'startUpload'
>) {
  const { t } = useTranslation();
  return (
    <>
      {errorMessage &&
        (Number(session.event?.speech_saved) > 0 || Number(session.event?.speech_reused) > 0) && (
          <p role="status" className="mb-2 text-sm text-muted-foreground">
            {t('dub.speech_checkpoint_hint')}
          </p>
        )}
      {errorMessage && (
        <PipelineFailure
          className="mb-4"
          failure={session.failure}
          fallback={errorMessage}
          onDismiss={dismissDubError}
          action={
            typeof failedSpeechSegmentId === 'string' && failedSpeechRow >= 0 ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => openCueOptions(failedSpeechSegmentId)}
              >
                {t('batch.seg', {
                  current: failedSpeechRow + 1,
                  total: session.segments.length,
                })}
              </Button>
            ) : undefined
          }
        />
      )}
      {!session.segments.length && (!session.recovery || busy) && (
        <DubEmptyState
          preparation={landing ? sourcePanel : undefined}
          session={session}
          busy={busy}
          localPreview={
            localSource?.name === session.filename && ['idle', 'preparing'].includes(session.phase)
              ? localSource.url
              : undefined
          }
          onChangeFile={() => input.current?.click()}
          onTranscribe={
            session.jobId &&
            (session.duration ?? 0) > 0 &&
            !session.skipTranscription &&
            !session.recovery &&
            session.failedPhase !== 'preparing'
              ? () => void transcribeDub()
              : undefined
          }
          demo={
            !demoDismissed && !busy ? (
              <DubbingDemo
                onTry={() => input.current?.click()}
                onEdit={async ({ path, filename }) => {
                  const current = dubSession.state;
                  const inputSnapshot = dubInputSelection.state;
                  sampleDownloadAbort.current?.abort();
                  const controller = new AbortController();
                  sampleDownloadAbort.current = controller;
                  try {
                    const response = await apiFetch(path, { signal: controller.signal });
                    const blob = await response.blob();
                    if (
                      controller.signal.aborted ||
                      dubSession.state !== current ||
                      dubInputSelection.state !== inputSnapshot
                    )
                      return;
                    startUpload(
                      new File([blob], filename, {
                        type: blob.type || 'video/mp4',
                      }),
                    );
                  } catch {
                    if (!controller.signal.aborted)
                      toast.error(t('demo.dubbing_download_failed'), {
                        action: {
                          label: t('settings.audio_tools_choose_file'),
                          onClick: () => input.current?.click(),
                        },
                      });
                  } finally {
                    if (sampleDownloadAbort.current === controller)
                      sampleDownloadAbort.current = null;
                  }
                }}
                onDismiss={() => {
                  setDemoDismissed(true);
                  try {
                    localStorage.setItem('omnivoice.dubbingDemoDismissed', '1');
                  } catch {
                    // The demo still dismisses for this session when storage is unavailable.
                  }
                }}
              />
            ) : undefined
          }
        />
      )}
    </>
  );
}
