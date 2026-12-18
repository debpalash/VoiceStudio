import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from '@tanstack/react-router';
import { Trash2Icon, HardDriveIcon, XIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { apiJson, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { ConfirmDialog } from '@/features/clone/confirm-dialog';
import { SettingsActionError } from './settings-action-error';

import { InstallControl, type WeightDownload } from './model-list/install-control';

export function EngineInstall({
  id,
  name,
  repairOnly = false,
  inline = false,
  onRemoved,
  device,
  reason,
  weights,
}: {
  device?: string | null;
  reason?: string | null;
  weights?: WeightDownload;
  id: string;
  /** Shown in the delete confirmation; defaults to the engine id. */
  name?: string;
  repairOnly?: boolean;
  inline?: boolean;
  onRemoved?: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [starting, setStarting] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [dismissedFailure, setDismissedFailure] = useState(false);
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  const [removing, setRemoving] = useState(false);
  // Synchronous guard: a second confirm click must not send a second DELETE.
  const removeInFlight = useRef(false);
  const [removeFailed, setRemoveFailed] = useState<string | null>(null);
  const status = useQuery({
    queryKey: ['engine-install', id],
    queryFn: () =>
      apiJson<{
        installed: boolean;
        repair_available?: boolean;
        /** The app installed it, so the app may delete it (never a user's own clone). */
        managed?: boolean;
        install_allowed?: boolean;
        job: null | {
          state: string;
          disk_space?: { required: number; free: number };
          weights_progress?: { filename: string; downloaded: number; total: number } | null;
          steps: { name?: string; state: string }[];
          error?: string | null;
          remediation?: string | null;
        };
      }>(`/engines/sidecar/${encodeURIComponent(id)}/install/status`),
    refetchInterval: (query) =>
      query.state.data?.job?.state === 'running' ? 1500 : repairOnly ? false : 10_000,
  });
  useEffect(() => {
    if (status.data?.installed) void client.invalidateQueries({ queryKey: queryKeys.engines });
  }, [status.data?.installed, status.data?.job?.state, client]);
  const progress = status.data?.job?.weights_progress;
  const running = starting || status.data?.job?.state === 'running';
  // Every app-installed engine can be deleted again (#4490): its folder holds
  // the venv and often gigabytes of weights that nothing else lists. Based on
  // the managed folder, not install health, so leftovers of an incomplete
  // delete can be deleted again.
  const removable = Boolean(status.data?.managed) && !running;
  const disk =
    !running && !failed && !status.isError && status.data?.job?.state === 'failed'
      ? status.data.job.disk_space
      : undefined;
  const errorWidth = inline ? 'w-full basis-full min-w-0' : 'max-w-sm';
  const installShown =
    !repairOnly ||
    Boolean(status.data?.repair_available) ||
    running ||
    Boolean(failed) ||
    status.data?.job?.state === 'failed';
  if (!installShown && !removable && !removeFailed) return null;
  const remove = async () => {
    if (removeInFlight.current) return;
    removeInFlight.current = true;
    setRemoving(true);
    setRemoveFailed(null);
    try {
      await apiJson(`/engines/sidecar/${encodeURIComponent(id)}/install`, { method: 'DELETE' });
      await status.refetch();
      void client.invalidateQueries({ queryKey: queryKeys.engines });
      onRemoved?.();
    } catch (error) {
      setRemoveFailed(describeError(error));
    } finally {
      removeInFlight.current = false;
      setRemoving(false);
    }
  };
  return (
    <div className={inline ? 'contents' : 'flex flex-col items-end gap-1'}>
      <div className="flex flex-col items-end gap-1">
        <div className="flex flex-wrap justify-end gap-2">
          {installShown && (
            <InstallControl
              device={device}
              reason={reason}
              weights={weights}
              runtime={{
                disabled:
                  running ||
                  // Never install or repair into files a delete is removing.
                  removing ||
                  status.isPending ||
                  status.isError ||
                  (status.data?.installed && !status.data?.repair_available) ||
                  status.data?.install_allowed === false,
                onClick: async () => {
                  if (status.data?.install_allowed === false || removeInFlight.current) return;
                  setStarting(true);
                  setFailed(null);
                  setDismissedFailure(false);
                  try {
                    await apiJson(`/engines/sidecar/${encodeURIComponent(id)}/install`, {
                      method: 'POST',
                    });
                    await status.refetch();
                  } catch (error) {
                    setFailed(describeError(error));
                  } finally {
                    setStarting(false);
                  }
                },
                stateLabel: running
                  ? t('modelMaintenance.installing')
                  : disk
                    ? t('common.retry')
                    : status.data?.repair_available
                      ? t('modelMaintenance.repair')
                      : undefined,
              }}
            />
          )}
          {removable && (
            <Button
              size="sm"
              variant="ghost"
              disabled={removing}
              onClick={() => setConfirmingRemove(true)}
            >
              <Trash2Icon />
              {t('modelMaintenance.delete')}
            </Button>
          )}
        </div>
        {running && progress && progress.total > 0 && progress.filename === 'download' && (
          <div role="status" className="grid w-44 gap-1 text-xs tabular-nums text-muted-foreground">
            <progress
              aria-label={name}
              className="h-1.5 w-full accent-primary"
              max={progress.total}
              value={progress.downloaded}
            />
            <span className="flex justify-between" dir="ltr">
              <span>
                {(progress.downloaded / 1e9).toFixed(2)} / {(progress.total / 1e9).toFixed(2)} GB
              </span>
              {Math.floor((progress.downloaded / progress.total) * 100)}%
            </span>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={confirmingRemove}
        onOpenChange={setConfirmingRemove}
        title={t('modelMaintenance.engineDeleteTitle')}
        description={t('modelMaintenance.engineDeleteConfirm', { name: name || id })}
        confirmLabel={t('modelMaintenance.delete')}
        confirmDisabled={removing}
        onConfirm={remove}
      />
      {removeFailed && (
        <SettingsActionError
          className={errorWidth + ' text-start'}
          title={t('modelMaintenance.engineDeleteFailed')}
          detail={removeFailed}
          onDismiss={() => setRemoveFailed(null)}
        />
      )}
      {status.data?.install_allowed === false && (
        <p className="max-w-sm text-xs text-muted-foreground">
          {t('engines.localInstallRequired')}
        </p>
      )}
      {!dismissedFailure && disk ? (
        <div
          role="alert"
          className={
            errorWidth +
            ' flex flex-wrap items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-start text-sm text-foreground'
          }
        >
          <HardDriveIcon
            className="size-4 shrink-0 text-amber-600 dark:text-amber-400"
            aria-hidden="true"
          />
          <span className="min-w-0 flex-1 basis-48">
            {t('modelMaintenance.freeSpace', {
              size: Math.ceil(((disk.required - disk.free) * 10) / 2 ** 30) / 10 + ' GiB',
            })}
          </span>
          <Link to="/settings/storage" className="font-medium underline underline-offset-4">
            {t('failureAction.storage')}
          </Link>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label={t('common.dismiss')}
            onClick={() => setDismissedFailure(true)}
          >
            <XIcon />
          </Button>
        </div>
      ) : (
        !dismissedFailure &&
        !running &&
        (failed || status.isError || status.data?.job?.state === 'failed') && (
          <SettingsActionError
            className={errorWidth + ' text-start'}
            title={t('modelMaintenance.failed')}
            detail={
              failed ||
              (status.isError ? describeError(status.error) : '') ||
              [status.data?.job?.error, status.data?.job?.remediation].filter(Boolean).join('\n\n')
            }
            onDismiss={() => setDismissedFailure(true)}
          />
        )
      )}
    </div>
  );
}
