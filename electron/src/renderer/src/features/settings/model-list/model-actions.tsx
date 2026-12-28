import { useContext, type ReactNode } from 'react';
import { SettingsPageTitleContext } from '../settings-layout';
import { useTranslation } from 'react-i18next';
import {
  CheckIcon,
  DownloadIcon,
  MemoryStickIcon,
  RefreshCwIcon,
  Trash2Icon,
  WrenchIcon,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { InstallProgress } from '@/components/model-install-progress';
import { fmtBytes, fmtGb } from '@shared/components/settings/models/format';
import type { CatalogueModel } from '../model-catalogue-query';
import { ModelLicense } from '../model-license';
import type { ModelOps } from './model-ops';
import { InstallControl, type WeightDownload } from './install-control';
import type { JobInfo } from './model-job';

export function ModelSize({ model }: { model: CatalogueModel }) {
  const sizes = [
    model.incomplete && model.size_on_disk_bytes ? fmtBytes(model.size_on_disk_bytes) : '',
    model.size_gb ? fmtGb(model.size_gb) : '',
  ].filter(Boolean);
  return (
    <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
      {sizes.join(' / ') || fmtGb(model.size_gb)}
    </span>
  );
}

function DownloadProgress({
  model,
  ops,
  info,
}: {
  model: CatalogueModel;
  ops: ModelOps;
  info: JobInfo;
}) {
  if (!info.view) return null;
  return (
    <InstallProgress
      className="min-w-40 flex-1 @2xl:max-w-72"
      view={info.view}
      busy={ops.pending === model.repo_id}
      onCancel={() => void ops.cancel(model.repo_id)}
    />
  );
}

function DeleteButton({ model, ops }: { model: CatalogueModel; ops: ModelOps }) {
  const { t } = useTranslation();
  return (
    <Button
      size="icon-sm"
      variant="ghost"
      className="text-muted-foreground hover:text-destructive"
      disabled={Boolean(ops.pending)}
      title={t('modelMaintenance.delete')}
      aria-label={t('modelMaintenance.delete')}
      onClick={() => ops.requestDelete(model)}
    >
      <Trash2Icon />
    </Button>
  );
}

export function weightDownload(
  model: CatalogueModel,
  info: JobInfo,
  ops: ModelOps,
): WeightDownload | undefined {
  if (!model.supported || model.incomplete || info.downloading || model.installed) return;
  return {
    size: fmtGb(model.size_gb),
    disabled: Boolean(ops.pending),
    onClick: () => void ops.install(model.repo_id),
  };
}

/**
 * The install lifecycle of one catalogue model: download (with progress and
 * cancel), repair, installed state with unload/reinstall/delete. `select` is
 * the caller's Select control, shown once the model is installed.
 */
export function ModelActions({
  model,
  ops,
  info,
  select,
  maintenance = true,
  showSize = true,
  engineWeights = false,
  header = false,
  device,
  reason,
}: {
  model: CatalogueModel;
  ops: ModelOps;
  info: JobInfo;
  select?: ReactNode;
  /** False in first-run setup: no unload, reinstall or delete there. */
  maintenance?: boolean;
  showSize?: boolean;
  engineWeights?: boolean;
  header?: boolean;
  device?: string | null;
  reason?: string | null;
}) {
  const { t } = useTranslation();
  const browsing = useContext(SettingsPageTitleContext) !== null;
  const downloadLabel = t(
    engineWeights && browsing ? 'modelMaintenance.downloadWeights' : 'modelMaintenance.download',
  );
  const download = browsing && (header || device) ? weightDownload(model, info, ops) : undefined;
  const sizeButton = Boolean(download);
  const sizeLabel = fmtGb(model.size_gb);
  const downloadTitle = sizeButton ? downloadLabel + ' · ' + sizeLabel : undefined;
  const resident = maintenance ? ops.residentFor(model) : undefined;
  const busy = Boolean(ops.pending);
  if (download && device)
    return <InstallControl device={device} reason={reason} weights={download} />;
  return (
    <>
      {showSize && !sizeButton && <ModelSize model={model} />}
      {info.downloading ? (
        <DownloadProgress model={model} ops={ops} info={info} />
      ) : model.installed ? (
        <>
          {(model.license_acceptance?.required && !model.license_acceptance.accepted) ||
          model.license_dependencies_complete === false ||
          (model.license_dependencies ?? []).some(
            (dependency) => dependency.required && !dependency.accepted,
          ) ? (
            // Downloaded but unusable until every licence its engine needs is accepted (#3855).
            <ModelLicense
              repoId={model.repo_id}
              label={model.label}
              info={model.license_info}
              acceptance={model.license_acceptance}
              dependencies={model.license_dependencies}
              triggerLabel={t('modelLicense.acceptNeeded')}
            />
          ) : (
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <CheckIcon className="size-3.5 text-primary" />
              {t('modelMaintenance.installed')}
            </span>
          )}
          {resident && (
            <span
              className="flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary"
              title={[
                t('modelMaintenance.inMemoryDescription'),
                resident.device,
                resident.vram_mb ? `${resident.vram_mb.toFixed(0)} MB VRAM` : undefined,
              ]
                .filter(Boolean)
                .join(' · ')}
            >
              <MemoryStickIcon className="size-3.5" />
              {t('modelMaintenance.inMemory')}
              {resident.device ? ` · ${resident.device}` : ''}
            </span>
          )}
          {resident?.unloadable && (
            <Button
              size="sm"
              variant="outline"
              disabled={ops.pending === model.repo_id}
              onClick={() => void ops.unload(model)}
            >
              {t('modelMaintenance.unload')}
            </Button>
          )}
          {select}
          {maintenance && (
            <>
              <Button
                size="icon-sm"
                variant="ghost"
                className="text-muted-foreground"
                disabled={busy}
                title={t('modelMaintenance.reinstall')}
                aria-label={t('modelMaintenance.reinstall')}
                onClick={() => ops.requestReinstall(model)}
              >
                <RefreshCwIcon />
              </Button>
              <DeleteButton model={model} ops={ops} />
            </>
          )}
        </>
      ) : model.incomplete ? (
        <>
          <span
            className="flex items-center gap-1 text-xs text-warning-foreground"
            title={t('modelMaintenance.repairDescription')}
          >
            <WrenchIcon className="size-3.5" />
            {t('modelMaintenance.incomplete')}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !model.supported}
            onClick={() => void ops.install(model.repo_id)}
          >
            <WrenchIcon />
            {t('modelMaintenance.repair')}
          </Button>
          {maintenance && <DeleteButton model={model} ops={ops} />}
        </>
      ) : (
        <Button
          size="sm"
          variant="outline"
          title={downloadTitle}
          aria-label={downloadTitle}
          className={sizeButton ? 'gap-1.5 text-xs tabular-nums' : undefined}
          disabled={busy || !model.supported}
          onClick={() => void ops.install(model.repo_id)}
        >
          <DownloadIcon />
          {model.supported
            ? sizeButton
              ? sizeLabel
              : downloadLabel
            : t('modelSettings.unavailable')}
        </Button>
      )}
    </>
  );
}

/** Keep download state and size in the header. An installed model's management controls belong in its details. */
export function modelRowActions(props: Parameters<typeof ModelActions>[0]) {
  const { model, info } = props;
  if (model.installed && !info.downloading)
    return {
      header: <ModelSize model={model} />,
      details: <ModelActions {...props} showSize={false} />,
    };
  return { header: <ModelActions {...props} header />, details: null };
}
