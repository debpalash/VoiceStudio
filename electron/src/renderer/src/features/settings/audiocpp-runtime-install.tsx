import { audioRuntimeId, engineInstallQuery, trackEngine } from '@/lib/install-activity';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { InstallControl, type WeightDownload } from './model-list/install-control';
import { apiJson, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { CancelInstallButton } from './cancel-install-button';
import { SettingsActionError } from './settings-action-error';

/** TTS engines served by the managed audio.cpp runtime. */
export const AUDIOCPP_TTS_ENGINES: ReadonlySet<string> = new Set([
  'audiocpp',
  'audiocpp-dots',
  'audiocpp-drama3',
]);

/**
 * Install button for the shared audio.cpp runtime on an audio.cpp TTS engine
 * row. Renders nothing once the runtime is installed or when this host has no
 * prebuilt runtime. Shares its query with the diarisation list.
 */
export function AudioCppRuntimeInstall({
  device,
  reason,
  weights,
}: {
  device?: string | null;
  reason?: string | null;
  weights?: WeightDownload;
} = {}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [starting, setStarting] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const status = useQuery({
    ...engineInstallQuery(audioRuntimeId),
    refetchInterval: (state) => (state.state.data?.job?.state === 'running' ? 1_500 : 10_000),
  });
  useEffect(() => {
    if (status.data?.job?.state === 'running') trackEngine(audioRuntimeId, 'audio.cpp');
  }, [status.data?.job?.state]);
  useEffect(() => {
    if (status.data?.installed) void client.invalidateQueries({ queryKey: queryKeys.engines });
  }, [client, status.data?.installed]);
  const pending = status.isPending;
  if (status.data?.installed || (!status.data?.supported && !(pending && weights)))
    return weights ? <InstallControl device={device} reason={reason} weights={weights} /> : null;
  const running = starting || status.data?.job?.state === 'running';
  const blocked = status.data?.install_allowed === false;
  const jobError = status.data?.job?.state === 'error' ? status.data.job.error : null;
  return (
    <div className="flex flex-col items-end gap-1">
      <InstallControl
        device={device}
        reason={reason}
        weights={weights}
        runtime={{
          disabled: pending || running || blocked,
          stateLabel: running ? t('backend.installing') : undefined,
          onClick: async () => {
            if (pending || blocked) return;
            setStarting(true);
            setFailed(null);
            try {
              await apiJson('/engines/audiocpp/runtime/install', { method: 'POST' });
              const refreshed = await status.refetch();
              if (refreshed.data?.job?.state === 'running' || refreshed.isError)
                trackEngine(audioRuntimeId, 'audio.cpp');
            } catch (error) {
              setFailed(describeError(error));
            } finally {
              setStarting(false);
            }
          },
        }}
      />
      {!starting && status.data?.job?.state === 'running' && !blocked && (
        <CancelInstallButton
          path="/engines/audiocpp/runtime/install"
          cancelling={status.data.job.cancelling}
          onRequested={status.refetch}
        />
      )}
      {blocked && (
        <p className="max-w-sm text-xs text-muted-foreground">
          {t('engines.localInstallRequired')}
        </p>
      )}
      {(failed || jobError) && (
        <SettingsActionError
          className="max-w-sm text-left"
          title={t('modelMaintenance.failed')}
          detail={failed || jobError || ''}
          onDismiss={() => setFailed(null)}
        />
      )}
    </div>
  );
}
