import { Menu } from '@base-ui/react/menu';
import { ChevronUpIcon, HardDriveDownloadIcon, ServerIcon, XIcon } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RemoteBackendSettings } from '@/features/settings/remote-backend-settings';
import { Button } from './ui/button';
import { Dialog, DialogClose, DialogContent, DialogTitle } from './ui/dialog';

const itemClass =
  'flex cursor-default items-center min-h-8 gap-2.5 rounded-md px-2.5 py-1.5 text-sm leading-5 outline-none data-highlighted:bg-accent data-highlighted:text-accent-foreground';

export function SetupInstallMenu({
  disabled,
  onInstall,
}: {
  disabled: boolean;
  onInstall: () => void;
}) {
  const { t } = useTranslation();
  const trigger = useRef<HTMLButtonElement>(null);
  const [remoteOpen, setRemoteOpen] = useState(false);
  return (
    <>
      <Menu.Root>
        <Menu.Trigger
          ref={trigger}
          disabled={disabled}
          openOnHover
          closeDelay={180}
          render={
            <Button
              size="lg"
              className="h-auto min-h-11 min-w-28 gap-3 rounded-xl px-5 py-2 text-base font-bold"
            />
          }
        >
          {t('modelMaintenance.install')}
          <ChevronUpIcon aria-hidden="true" className="size-3.5 opacity-70" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner side="top" align="center" sideOffset={8} className="z-50">
            <Menu.Popup className="max-w-[calc(100vw-2rem)] rounded-xl bg-popover p-1 ring-1 ring-border/70 text-popover-foreground shadow-lg outline-none">
              <Menu.Item className={itemClass} onClick={onInstall}>
                <HardDriveDownloadIcon
                  aria-hidden="true"
                  className="size-4 shrink-0 text-muted-foreground"
                />
                {t('backend.setup_required')}
              </Menu.Item>
              <Menu.Item className={itemClass} onClick={() => setRemoteOpen(true)}>
                <ServerIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
                {t('setup.configure_remote')}
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <Dialog open={remoteOpen} onOpenChange={setRemoteOpen}>
        <DialogContent
          finalFocus={trigger}
          showCloseButton={false}
          className="max-h-[85dvh] overflow-y-auto sm:max-w-lg"
        >
          <DialogTitle className="sr-only">{t('settings.remote_backend_title')}</DialogTitle>
          <DialogClose
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                className="absolute end-3 top-2"
                aria-label={t('common.close')}
              />
            }
          >
            <XIcon aria-hidden="true" />
          </DialogClose>
          <RemoteBackendSettings compact />
        </DialogContent>
      </Dialog>
    </>
  );
}
