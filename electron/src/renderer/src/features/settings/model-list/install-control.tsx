import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDownIcon, DownloadIcon } from 'lucide-react';
import { ComputeVendorIcon, formatComputeRuntime } from '@/components/compute-vendor-icon';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button } from '@/components/ui/button';

interface InstallAction {
  onClick: () => void;
  disabled?: boolean;
}

export interface WeightDownload extends InstallAction {
  size: string;
}

/** A single header action. Engines with separate packages expose both choices. */
export function InstallControl({
  device,
  reason,
  runtime,
  weights,
}: {
  device?: string | null;
  reason?: string | null;
  runtime?: InstallAction & { stateLabel?: string };
  weights?: WeightDownload;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!runtime && !weights) return null;

  const label =
    runtime?.stateLabel ||
    (device
      ? t('modelMaintenance.installForDevice', { device: formatComputeRuntime(device) })
      : t('modelMaintenance.install'));
  const icon = device ? (
    <ComputeVendorIcon runtime={device} className="size-3.5 shrink-0" />
  ) : (
    <DownloadIcon aria-hidden="true" />
  );
  const size = weights && (
    <span className="border-s border-border ps-1.5 text-xs tabular-nums text-foreground/75">
      {weights.size}
    </span>
  );

  if (runtime && weights) {
    const choose = (action: InstallAction) => {
      setOpen(false);
      action.onClick();
    };
    return (
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={
            <Button
              data-install-device={device || undefined}
              size="sm"
              variant="outline"
              title={reason || undefined}
              disabled={runtime.disabled && weights.disabled}
            />
          }
        >
          {icon}
          {label}
          {size}
          <ChevronDownIcon aria-hidden="true" className="size-3" />
        </PopoverTrigger>
        <PopoverContent align="end" aria-label={label} className="grid min-w-48 gap-0.5 p-1">
          <Button
            variant="ghost"
            size="sm"
            className="justify-start"
            disabled={runtime.disabled}
            onClick={() => choose(runtime)}
          >
            {icon}
            {runtime.stateLabel || t('modelMaintenance.installRuntime')}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="justify-start"
            disabled={weights.disabled}
            onClick={() => choose(weights)}
          >
            <DownloadIcon aria-hidden="true" />
            {t('modelMaintenance.downloadWeights')}
            <span className="ms-auto ps-2 text-xs tabular-nums text-foreground/75">
              {weights.size}
            </span>
          </Button>
        </PopoverContent>
      </Popover>
    );
  }
  const action = runtime ?? weights!;
  const title = [weights && t('modelMaintenance.downloadWeights'), reason]
    .filter(Boolean)
    .join(' · ');
  return (
    <Button
      size="sm"
      variant="outline"
      data-install-device={device || undefined}
      title={title || undefined}
      disabled={action.disabled}
      onClick={action.onClick}
    >
      {icon}
      {label}
      {size}
    </Button>
  );
}
