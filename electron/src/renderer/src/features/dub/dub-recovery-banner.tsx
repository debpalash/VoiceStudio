import { AgentFixButton } from '@/components/agent-fix-button';
import { EnableSpeechToTextButton } from '@/components/speech-to-text-off';
import { ASR_DISABLED } from '@/lib/speech-to-text';
import { Link } from '@tanstack/react-router';
import { LoaderCircleIcon } from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { cancelDub, resumeDub, discardDubRecovery } from './dub-session';
import { useTranslation } from 'react-i18next';
import type { DubTranscriptProps } from './dub-transcript-props';

export function DubRecoveryBanner({
  input,
  installedAsrModel,
  recoverWithInstalledAsr,
  recoveringAsr,
  session,
}: Pick<
  DubTranscriptProps,
  'input' | 'installedAsrModel' | 'recoverWithInstalledAsr' | 'recoveringAsr' | 'session'
>) {
  const { t } = useTranslation();
  const off = session.asrModelMissing?.error === ASR_DISABLED;
  return (
    <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-warning/20 bg-warning/5 px-2.5 py-1.5">
      <div className="mr-auto flex min-w-0 flex-wrap items-baseline gap-x-2">
        <p className="text-sm font-medium">
          {off
            ? t('asr_missing.off')
            : session.asrModelMissing
              ? t('asr_missing.message')
              : t('dub.pipeline')}
        </p>
        <p className="text-xs text-muted-foreground">
          {session.asrModelMissing && !off && installedAsrModel
            ? `${installedAsrModel.label} · ${t('asr_missing.installed')}`
            : t(
                session.recovery === 'transcribing'
                  ? 'dub.retry_transcription'
                  : session.recovery === 'generating'
                    ? 'dub_workflow.generating_dub'
                    : 'dub.prep_preparing',
              )}
        </p>
      </div>
      {off ? (
        <EnableSpeechToTextButton onEnabled={() => void resumeDub(session.jobId)} />
      ) : session.asrModelMissing ? (
        installedAsrModel ? (
          <Button
            size="sm"
            variant="outline"
            disabled={recoveringAsr}
            onClick={() => void recoverWithInstalledAsr()}
          >
            {recoveringAsr && (
              <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
            )}
            {t('asr_missing.use', {
              label: installedAsrModel.label,
            })}
          </Button>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/settings/models/$family"
              params={{ family: 'asr' }}
              className={buttonVariants({
                variant: 'outline',
                size: 'sm',
              })}
            >
              {t('asr_missing.choose')}
            </Link>
            <AgentFixButton request="Restore local ASR readiness for this Dubbing job. Install and activate the best supported Faster-Whisper model through VoiceStudio's setup interfaces, preserve the prepared media, and leave transcription ready to retry." />
          </div>
        )
      ) : (
        <Button size="sm" variant="outline" onClick={() => void resumeDub()}>
          {t(session.recovery === 'transcribing' ? 'common.retry' : 'common.resume')}
        </Button>
      )}
      <Button size="sm" variant="ghost" onClick={() => void cancelDub()}>
        {t('common.cancel')}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          discardDubRecovery();
          requestAnimationFrame(() => input.current?.click());
        }}
      >
        {t('dub.change_file')}
      </Button>
    </div>
  );
}
