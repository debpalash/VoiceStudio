// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
import {
  ChevronDownIcon,
  FolderOpenIcon,
  GlobeIcon,
  HardDriveIcon,
  InfoIcon,
  MessageSquareTextIcon,
  MapPinIcon,
  LocateFixedIcon,
  ShieldIcon,
  RotateCcwIcon,
  TriangleAlertIcon,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { ExistingPythonSettings } from '@/features/settings/existing-python-settings';
import { RemoteBackendSettings } from '@/features/settings/remote-backend-settings';
import { AppLanguageSelect } from './app-language-select';
import CN from 'country-flag-icons/react/3x2/CN';
import RU from 'country-flag-icons/react/3x2/RU';
import { cn } from '@/lib/utils';
import type { BackendStatus, RuntimeRegion } from '../../../preload/index.d';
import { getBridge } from './bridge';
import { MODEL_HEADROOM_GIB, SetupHardware } from './setup-extras';

/** A CPU choice saved by an earlier install stays until the user drops it here (#4730). */
function UseDetectedBuild() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const bridge = getBridge();
  if (!bridge?.backend.useDetectedBuild) return null;
  return (
    <Button
      type="button"
      variant="link"
      size="sm"
      className="h-auto p-0 text-xs"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await bridge.backend.useDetectedBuild?.();
        } finally {
          setBusy(false);
        }
      }}
    >
      {t('setup.use_detected_build')}
    </Button>
  );
}

const selectRow =
  'grid min-w-0 grid-cols-[auto_minmax(0,1fr)_minmax(0,min(50%,13rem))] items-center gap-x-2.5 px-3.5 py-2 text-sm text-muted-foreground';

export function SetupLocaleRows({
  status,
  disabled,
}: {
  status: BackendStatus;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="divide-y divide-border/50 rounded-xl border border-border/50 bg-card/20">
      <div className={selectRow}>
        <MessageSquareTextIcon aria-hidden="true" className="size-4 shrink-0" />
        <span className="font-medium text-foreground">{t('settings.language')}</span>
        <AppLanguageSelect />
      </div>
      <SetupRegion status={status} disabled={disabled} />
    </div>
  );
}

/** Where the runtime goes and whether it fits: one compact card above the install button. */
export function SetupLocation({
  status,
  disabled,
  showChange,
  compact = false,
  onChange,
}: {
  status: BackendStatus;
  disabled: boolean;
  /** False when the primary action already is "Choose another folder". */
  showChange: boolean;
  compact?: boolean;
  onChange: () => void;
}) {
  const { t } = useTranslation();
  if (!status.runtimePath) return null;
  const { runtimeFreeGib: free, setupRequiredGib: needed } = status;
  const measured = free !== undefined && needed !== undefined;
  const lowHeadroom = measured && free >= needed && free < needed + MODEL_HEADROOM_GIB;
  return (
    <section
      aria-label={t('firstrun.env_dir')}
      className={cn(
        'min-w-0 px-3.5 py-3',
        compact
          ? 'grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-2'
          : 'flex items-start gap-3 rounded-xl border border-border/50 bg-card/20',
      )}
    >
      <FolderOpenIcon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className={compact ? 'contents' : 'min-w-0 flex-1'}>
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 text-sm">
          <span className="font-medium">{t('firstrun.env_dir')}</span>
          {compact && (
            <details className="group contents">
              <summary
                aria-label={t('firstrun.env_dir') + ' · ' + t('common.more_info')}
                className="grid size-6 cursor-pointer list-none place-items-center rounded text-muted-foreground hover:bg-muted focus-visible:outline-ring"
              >
                {lowHeadroom ? (
                  <TriangleAlertIcon className="size-3.5 text-warning" aria-hidden="true" />
                ) : (
                  <InfoIcon className="size-3.5" aria-hidden="true" />
                )}
              </summary>
              <div className="order-last w-full pb-1 text-xs leading-5 text-muted-foreground">
                {t(
                  status.runtimeStorage?.models
                    ? 'firstrun.env_dir_desc_scoped'
                    : 'firstrun.env_dir_desc',
                )}
                <p className="break-all font-mono" dir="auto">
                  {status.runtimePath}
                </p>
                {lowHeadroom && (
                  <p data-testid="setup-model-space" className="mt-1 text-warning">
                    {t('setup.models_space')}
                  </p>
                )}
              </div>
            </details>
          )}
          {!compact && (
            <span className="text-xs text-muted-foreground">
              {t(
                status.runtimeStorage?.models
                  ? 'firstrun.env_dir_desc_scoped'
                  : 'firstrun.env_dir_desc',
              )}
            </span>
          )}
        </div>
        {!compact && (
          <p
            className="mt-0.5 truncate font-mono text-xs text-muted-foreground"
            title={status.runtimePath}
          >
            {status.runtimePath}
          </p>
        )}
        {measured ? (
          <p
            data-testid="setup-free-space"
            className={cn(
              'mt-1 flex items-center gap-1.5 text-xs',
              compact && 'col-span-full',
              free < needed ? 'text-warning' : 'text-muted-foreground',
            )}
          >
            {compact && <HardDriveIcon className="size-3.5 shrink-0" aria-hidden="true" />}
            {t(compact ? 'setup.drive_space' : 'firstrun.free_space', { free, needed })}
          </p>
        ) : null}
        {lowHeadroom && !compact ? (
          <p
            data-testid="setup-model-space"
            className="mt-0.5 flex items-center gap-1.5 text-xs text-warning"
          >
            {t('setup.models_space')}
          </p>
        ) : null}
        {status.setupHardware && (
          <div className={compact ? 'col-span-full' : undefined}>
            <SetupHardware hardware={status.setupHardware} />
            {status.detectedBuildAvailable && <UseDetectedBuild />}
          </div>
        )}
        {status.runtimeStorage && (
          <dl className="col-span-full mt-1.5 space-y-0.5 text-xs text-muted-foreground">
            {(['data', 'models', 'temp'] as const)
              .filter((kind) => status.runtimeStorage?.[kind])
              .map((kind) => (
                <div key={kind} className="flex gap-2">
                  <dt className="shrink-0">{t(`firstrun.storage_${kind}`)}</dt>
                  <dd className="min-w-0 truncate font-mono" title={status.runtimeStorage?.[kind]}>
                    {status.runtimeStorage?.[kind]}
                  </dd>
                </div>
              ))}
          </dl>
        )}
      </div>
      <div
        className={cn(
          'flex shrink-0 flex-wrap justify-end gap-1',
          compact && 'col-start-3 row-start-1',
        )}
      >
        {status.runtimeCustom && (
          <Button
            size="sm"
            variant="ghost"
            title={t('firstrun.reset_default')}
            aria-label={t('firstrun.reset_default')}
            disabled={disabled}
            onClick={() => {
              void getBridge()
                ?.backend.useDefaultRuntimeLocation()
                .catch(() => {
                  /* The setup screen remains retryable if IPC is interrupted. */
                });
            }}
          >
            {compact ? <RotateCcwIcon className="size-4" /> : t('firstrun.reset_default')}
          </Button>
        )}
        {showChange && (
          <Button size="sm" variant="outline" disabled={disabled} onClick={onChange}>
            {t('firstrun.change')}
          </Button>
        )}
      </div>
    </section>
  );
}

const REGIONS = ['auto', 'global', 'china', 'russia', 'restricted'] as const;

const regionIcons = {
  auto: LocateFixedIcon,
  global: GlobeIcon,
  china: CN,
  russia: RU,
  restricted: ShieldIcon,
};

function regionLabel({ value, label }: { value: RuntimeRegion; label: string }) {
  const Icon = regionIcons[value];
  return (
    <span className="flex min-w-0 items-center gap-2 text-sm">
      <Icon aria-hidden="true" className="h-3.5 w-[18px] shrink-0 rounded-[2px]" />
      <span className="truncate">{label}</span>
    </span>
  );
}

function SetupRegion({ status, disabled }: { status: BackendStatus; disabled: boolean }) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const options = REGIONS.map((value) => ({
    value,
    label: t(value === 'auto' ? 'bootstrap.auto_detect' : `bootstrap.region_${value}`),
  }));
  return (
    <div className={selectRow}>
      <MapPinIcon className="size-4 shrink-0" aria-hidden="true" />
      <span className="font-medium text-foreground">{t('firstrun.region_label')}</span>
      <div className="min-w-0 max-w-full">
        <SearchableSelect
          ariaLabel={t('firstrun.region_label')}
          value={status.runtimeRegion || 'auto'}
          options={options}
          renderValue={regionLabel}
          renderOption={regionLabel}
          menuPortal
          disabled={disabled || saving}
          onChange={async (value: RuntimeRegion) => {
            setFailed(false);
            setSaving(true);
            try {
              await getBridge()?.backend.setRuntimeRegion(value);
            } catch {
              setFailed(true);
            } finally {
              setSaving(false);
            }
          }}
        />
        {failed && (
          <p role="alert" className="mt-1 text-xs text-destructive">
            {t('settings.save_failed')}
          </p>
        )}
      </div>
    </div>
  );
}

export function SetupOptions({
  status,
  regionDisabled,
  showPython,
  showRemote,
}: {
  status: BackendStatus;
  regionDisabled: boolean;
  showPython: boolean;
  /** False when the remote editor is already on screen (Intel Macs). */
  showRemote: boolean;
}) {
  const { t } = useTranslation();
  const [connectionOpen, setConnectionOpen] = useState(false);
  // Mounted on first open and kept, so a typed address or a running test survives a toggle.
  const [connectionShown, setConnectionShown] = useState(false);
  return (
    <div className="space-y-4">
      <SetupLocaleRows status={status} disabled={regionDisabled} />
      {showPython ? <ExistingPythonSettings /> : null}
      {showRemote ? (
        <Collapsible
          open={connectionOpen}
          onOpenChange={(open) => {
            if (open) setConnectionShown(true);
            setConnectionOpen(open);
          }}
        >
          <CollapsibleTrigger
            render={
              <Button
                variant="outline"
                size="sm"
                className="h-auto min-h-8 whitespace-normal py-1.5"
              />
            }
          >
            {t('setup.use_other_computer')}
            <ChevronDownIcon
              className={cn('size-4 transition-transform', connectionOpen && 'rotate-180')}
              aria-hidden="true"
            />
          </CollapsibleTrigger>
          <CollapsibleContent keepMounted className="pt-3">
            {connectionShown ? <RemoteBackendSettings /> : null}
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </div>
  );
}
