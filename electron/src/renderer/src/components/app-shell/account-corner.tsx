import { useLayoutEffect, useRef } from 'react';
import { isMac } from '@/components/bridge';
import { AppLanguageSelect } from '@/components/app-language-select';
import { isBackendReachable } from '@shared/utils/backendStage';
import type { BackendStage } from '../../../../preload/index.d';
import { cn } from '@/lib/utils';
import { AccountMenu } from './account-menu';
import { SystemNotifications } from './system-notifications';
import { UpdatePill } from './update-pill';

const SPACE_VAR = '--corner-space';
/** Clear space kept between a page's own title bar buttons and the corner. */
const CORNER_GAP = 12;

/**
 * Shared by every route and first-run step. The language picker remains usable
 * even when the backend is offline and the other controls aren't available.
 *
 * Windows/Linux draw their window buttons over the right 148px (titleBarOverlay),
 * so the corner sits just left of them; on macOS and web it sits at the edge. While it
 * shows, `--corner-space` widens every page title bar's right padding
 * (globals.css), so it never covers a page's own buttons.
 */
export function AccountCorner({ backendStage }: { backendStage: BackendStage }) {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const root = document.documentElement;
    const node = host.current;
    const measure = () => {
      if (node && node.childElementCount > 0)
        root.style.setProperty(SPACE_VAR, `${Math.ceil(node.offsetWidth) + CORNER_GAP}px`);
      else root.style.removeProperty(SPACE_VAR);
    };
    measure();
    const resize =
      node && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    if (node && resize) resize.observe(node);
    const children =
      node && typeof MutationObserver !== 'undefined' ? new MutationObserver(measure) : null;
    if (node && children) children.observe(node, { childList: true, subtree: true });
    return () => {
      resize?.disconnect();
      children?.disconnect();
      root.style.removeProperty(SPACE_VAR);
    };
  }, []);
  return (
    <div
      ref={host}
      data-slot="account-corner"
      className={cn(
        // Spans the 52px title bar so the corner centres on the same line as every header control.
        'app-no-drag fixed top-0 z-50 flex h-[52px] items-center gap-0.5',
        __WEB_DEPLOYMENT__ || isMac() ? 'right-3.5' : 'right-[148px]',
      )}
    >
      {backendStage !== 'setup_required' && <UpdatePill />}
      <AppLanguageSelect compact />
      <AccountMenu />
      {backendStage !== 'setup_required' && backendStage !== 'installing' && (
        <SystemNotifications enabled={isBackendReachable(backendStage)} titlebar />
      )}
    </div>
  );
}
