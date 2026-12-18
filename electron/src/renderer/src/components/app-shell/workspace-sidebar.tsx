import { useLayoutEffect, useRef, type MouseEvent } from 'react';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { PanelLeftIcon, PanelLeftOpenIcon, SettingsIcon } from 'lucide-react';
import { brandIcon } from '@/lib/brand';
import { appVersion, isMac } from '@/components/bridge';
import { cn } from '@/lib/utils';
import { Button, buttonVariants } from '@/components/ui/button';
import { usePaneResize } from '@/hooks/use-pane-resize';
import { useWindowFullscreen } from '@/hooks/use-window-fullscreen';
import { MAC_TRAFFIC_LIGHTS_BAND, MAC_TRAFFIC_LIGHTS_INLINE_END } from '@shared/utils/windowChrome';
import { useWorkspace } from '@/lib/store/workspace';
import { useWorkspaceSidebarState } from './use-workspace-sidebar';
import { WorkspaceNavigation } from './workspace-menu';
import { StatusBar } from './status-bar';

export function versionTranslationKey(development: boolean) {
  return development ? ('app.version_dev' as const) : ('app.version' as const);
}

export function WorkspaceSidebar() {
  const { t } = useTranslation();
  const mac = isMac();
  // Fullscreen hides the traffic lights, so their reserved corner is given back to the brand.
  const fullscreen = useWindowFullscreen();
  const trafficLights = mac && !fullscreen;
  const versionLabel = t(versionTranslationKey(import.meta.env.DEV), {
    version: appVersion(),
  });
  const { libraryOpen } = useWorkspace();
  const { compact, compactViewport, forceExpanded, secondaryWorkspace, setOpen } =
    useWorkspaceSidebarState();
  const railPointer = useRef('mouse');
  const toggleRef = useRef<HTMLButtonElement>(null);
  const restoreToggleFocus = useRef(false);
  const toggleSidebar = (event: MouseEvent<HTMLButtonElement>) => {
    restoreToggleFocus.current = event.detail === 0;
    setOpen(compact);
  };
  useLayoutEffect(() => {
    if (restoreToggleFocus.current) {
      toggleRef.current?.focus();
      restoreToggleFocus.current = false;
    }
  }, [compact]);
  const sidebarResize = usePaneResize({
    storageKey: 'voicestudio.nav-width',
    side: 'left',
    minimum: 196,
    initial: mac ? 248 : 216,
    maximum: 288,
    reserve: compactViewport && secondaryWorkspace && forceExpanded ? 520 : 640,
    enabled: libraryOpen,
  });
  const narrowBrand = trafficLights && sidebarResize.width < 248;
  const brandLabel = `${t('app.name')} ${versionLabel}`;
  return (
    <>
      {compact && (
        <aside
          aria-label={t('app.name')}
          data-slot="compact-main-sidebar"
          onPointerDownCapture={(event) => {
            railPointer.current = event.pointerType;
          }}
          onDoubleClick={() => {
            if (railPointer.current === 'mouse') setOpen(true);
          }}
          className={cn(
            'brand-sidebar relative isolate grid h-full min-h-0 shrink-0 grid-rows-[auto_minmax(0,1fr)_auto_auto] overflow-hidden',
            mac ? 'w-16' : 'w-12',
          )}
        >
          <div
            data-slot="titlebar-row"
            style={trafficLights ? { paddingTop: MAC_TRAFFIC_LIGHTS_BAND } : undefined}
            className="workspace-titlebar box-content flex h-12 shrink-0 items-center justify-center"
          >
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={t('clone.toggle_sidebar')}
              title={t('clone.toggle_sidebar')}
              aria-expanded={false}
              ref={toggleRef}
              onClick={toggleSidebar}
              className="group/rail relative"
            >
              <img
                src={brandIcon}
                alt=""
                data-slot="rail-brand"
                className="size-5 transition-opacity duration-150 group-hover/rail:opacity-0 group-focus-visible/rail:opacity-0 motion-reduce:transition-none"
              />
              <PanelLeftOpenIcon
                aria-hidden="true"
                className="absolute size-4 opacity-0 transition-opacity duration-150 group-hover/rail:opacity-100 group-focus-visible/rail:opacity-100 motion-reduce:transition-none"
              />
            </Button>
          </div>
          <WorkspaceNavigation compact />
          {!mac && <StatusBar compact />}
          <div
            className={cn(
              // One centered column, like the navigation above it.
              'flex shrink-0 flex-col items-center gap-1 py-2',
            )}
          >
            <Link
              to="/settings"
              aria-label={t('nav.settings')}
              title={t('nav.settings')}
              className={cn(
                buttonVariants({ variant: 'ghost', size: 'icon-sm' }),
                'workspace-nav-item',
              )}
            >
              <SettingsIcon
                className="workspace-nav-icon"
                data-tone="settings"
                data-motion="turn"
              />
            </Link>
            {mac && <StatusBar compact inline />}
          </div>
        </aside>
      )}
      {libraryOpen && !compact && (
        <aside
          ref={sidebarResize.host}
          style={{ width: sidebarResize.width }}
          aria-label={t('app.name')}
          className="brand-sidebar relative isolate grid h-full min-h-0 min-w-0 shrink-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto] overflow-hidden"
        >
          <header
            data-slot="titlebar-row"
            // Window controls stay on the physical left, including in RTL.
            style={trafficLights ? { paddingLeft: MAC_TRAFFIC_LIGHTS_INLINE_END + (narrowBrand ? 0 : 10) } : undefined}
            className={cn(
              'workspace-titlebar flex shrink-0 items-center after:absolute after:inset-e-0 after:h-5 after:w-px after:bg-sidebar-border/60',
              trafficLights ? 'gap-1 pr-3' : 'gap-2 px-3',
            )}
          >
            <Link
              to="/"
              title={brandLabel}
              aria-label={brandLabel}
              className={cn(
                'flex min-w-0 flex-1 items-center rounded outline-none focus-visible:ring-2 focus-visible:ring-ring',
                narrowBrand ? 'gap-1' : 'gap-1.5',
              )}
            >
              <img
                src={brandIcon}
                alt=""
                className={cn('shrink-0', narrowBrand ? 'size-5' : 'size-[22px]')}
              />
              <span
                className={cn(
                  'truncate font-semibold tracking-tight',
                  narrowBrand ? 'text-[12px]' : 'text-[14px]',
                  trafficLights && sidebarResize.width < 216 && 'sr-only',
                )}
              >
                {t('app.name')}
              </span>
            </Link>
            <Button
              type="button"
              variant="ghost"
              size={trafficLights ? 'icon-xs' : 'icon-sm'}
              aria-label={t('common.close')}
              title={t('common.close')}
              ref={toggleRef}
              onClick={toggleSidebar}
            >
              <PanelLeftIcon aria-hidden="true" />
            </Button>
          </header>
          <div
            {...sidebarResize.separatorProps}
            aria-label={t('app.name')}
            className="workspace-resize-handle absolute inset-y-0 right-0 z-20 w-3 cursor-col-resize touch-none outline-none [--resize-line-offset:0px]"
          />
          <div className="min-h-0 min-w-0 overflow-y-auto overflow-x-hidden">
            <WorkspaceNavigation />
          </div>
          <div className="flex min-w-0 shrink-0 flex-col">
            <StatusBar
              footerLeading={
                mac ? (
                  <Link
                    to="/settings"
                    aria-label={t('nav.settings')}
                    title={t('nav.settings')}
                    className={cn(
                      buttonVariants({ variant: 'ghost', size: 'sm' }),
                      // Settings may shrink (label truncates) so long translations never push
                      // the footer row wider than the pane.
                      'workspace-nav-item h-7 min-w-0 shrink gap-1.5 px-2 text-xs',
                    )}
                  >
                    <SettingsIcon
                      className="workspace-nav-icon"
                      data-tone="settings"
                      data-motion="turn"
                    />
                    <span className="hidden min-w-0 truncate @[11rem]/engines:inline">
                      {t('nav.settings')}
                    </span>
                  </Link>
                ) : undefined
              }
            />
            {!mac && (
              <div className="flex items-center justify-between gap-2 px-3 py-2">
                <Link
                  to="/settings"
                  className={cn(
                    buttonVariants({ variant: 'ghost', size: 'sm' }),
                    'workspace-nav-item',
                  )}
                >
                  <SettingsIcon
                    className="workspace-nav-icon"
                    data-tone="settings"
                    data-motion="turn"
                  />
                  {t('nav.settings')}
                </Link>
              </div>
            )}
          </div>
        </aside>
      )}
    </>
  );
}
