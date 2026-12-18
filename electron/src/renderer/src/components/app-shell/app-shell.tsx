import { WorkspaceSidebar } from './workspace-sidebar';
import { ContextSidebar } from './context-sidebar';
import { CommandPalette } from '@/components/command-palette';
import { Outlet, useRouterState } from '@tanstack/react-router';
import { BackendGate } from '../backend-gate';
import { RepairAgentDock } from './repair-agent-dock';
import { isMac } from '../bridge';
import { cn } from '@/lib/utils';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { AccountCorner } from './account-corner';
import { AnalyticsConsentBanner } from '@/components/analytics-consent';
import { NowPlayingDock } from '@/components/now-playing-dock';
import { KEPT_PATHS, KeepAliveOutlet } from './keep-alive-outlet';
import { Activity, useState } from 'react';

export function AppShell() {
  const backend = useBackendStatus();
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const resolvedRoute = useRouterState({
    select: (state) => state.status === 'idle' ? state.resolvedLocation?.href : undefined,
  });
  const shellOnly = pathname.startsWith('/settings') || pathname === '/pro';
  // Once a kept page (Dubbing) exists, the workspace stays mounted, hidden,
  // while Settings or Pro shows, so going back doesn't rebuild that page.
  const [keeping, setKeeping] = useState(false);
  if (!keeping && KEPT_PATHS.includes(pathname)) setKeeping(true);
  // Settings pads its own header (account-corner-safe); every other page, /pro
  // included, gets the shared clearance so its search button never sits under
  // the account corner and notifications bell.
  const macWorkspace = isMac() && !pathname.startsWith('/settings');
  // Keep the Settings list mounted while Scalar takes over the detail pane's main landmark.
  const SettingsWorkspace = pathname === '/pro' ? 'main' : 'div';
  return (
    <div
      data-workspace-route={resolvedRoute}
      className={cn(
        'app-surface relative flex h-full flex-col bg-background text-foreground',
        __WEB_DEPLOYMENT__ && '[--native-controls-width:0.875rem]',
        macWorkspace && 'macos-notification-safe-area',
      )}
    >
      {/* Keep the navigation rail on the physical left, clear of the window controls.
          Text and controls inside the panes still follow the interface direction. */}
      <div className="flex min-h-0 flex-1 rtl:flex-row-reverse">
        {shellOnly && (
          <>
            <CommandPalette />
            <WorkspaceSidebar />
            <SettingsWorkspace
              data-slot="workspace-content"
              className="@container relative flex min-w-0 flex-1 flex-col overflow-hidden"
            >
              <div className="min-h-0 flex-1 overflow-hidden">
                <Outlet />
              </div>
              <RepairAgentDock />
            </SettingsWorkspace>
          </>
        )}
        {(!shellOnly || keeping) && (
          <Activity mode={shellOnly ? 'hidden' : 'visible'}>
            <BackendGate repairDock={<RepairAgentDock />}>
              <CommandPalette />
              <WorkspaceSidebar />
              <ContextSidebar />
              <main
                data-slot="workspace-content"
                className="@container relative flex min-w-0 flex-1 flex-col overflow-hidden"
              >
                <div className="min-h-0 flex-1 overflow-hidden">
                  <KeepAliveOutlet parked={shellOnly} />
                </div>
                <RepairAgentDock />
              </main>
            </BackendGate>
          </Activity>
        )}
      </div>
      <AnalyticsConsentBanner />
      <NowPlayingDock />
      {/* Native drag-region hit testing follows document order. Keep these
          no-drag controls after every workspace titlebar, outside BackendGate. */}
      <AccountCorner backendStage={backend.stage} />
    </div>
  );
}
