import { AgentFixButton } from '@/components/agent-fix-button';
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
  return (
    <div className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-warning/20 bg-warning/5 p-3">
      <div className="mr-auto min-w-48">
        <p className="text-sm font-medium">
          {session.asrModelMissing ? t('asr_missing.message') : t('dub.pipeline')}
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {session.asrModelMissing && installedAsrModel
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
      {session.asrModelMissing ? (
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
