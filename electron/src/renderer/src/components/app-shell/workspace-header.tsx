import { ConnectMenu } from './connect-menu';
import { SupportShortcut } from './support-shortcut';
import { type ReactNode, useLayoutEffect, useState } from 'react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { EllipsisIcon, SearchIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { isMac } from '@/components/bridge';
import { usePageTitleInset } from '@/hooks/use-traffic-light-inset';

/**
 * True when a page's own pane is titled exactly like the page, so the pane
 * hides its duplicate and the title is read once, top left, on every page.
 */
export function paneTitleInShell(row: HTMLElement, title: string): boolean {
  const shell = row.closest('[data-slot="workspace-content"]');
  const heading = shell?.querySelector('[data-slot="workspace-header"] h1');
  return Boolean(title.trim() && heading?.textContent?.trim() === title.trim());
}

export function WorkspaceHeader({
  children,
  inlineShortcuts = false,
  reserveWindowControls = true,
}: {
  children: ReactNode;
  inlineShortcuts?: boolean;
  reserveWindowControls?: boolean;
}) {
  const { t } = useTranslation();
  const titleInset = usePageTitleInset();
  const [compact, setCompact] = useState(false);
  const { ref } = titleInset;
  useLayoutEffect(() => {
    const header = ref.current;
    if (!inlineShortcuts || !header) return;
    // The content box excludes the window controls, account corner and traffic lights.
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 420));
    observer.observe(header);
    return () => observer.disconnect();
  }, [inlineShortcuts, ref]);
  const showInline = inlineShortcuts && !compact;
  return (
    <header
      {...titleInset}
      data-slot="workspace-header"
      className={cn(
        'workspace-titlebar flex shrink-0 items-center gap-3 px-5',
        reserveWindowControls && !isMac() && 'native-controls-right',
      )}
    >
      {/* The sidebar opens and closes from its own logo and Close button, never from here. */}
      {/* The page's own items fill the bar, so one pushed right with ms-auto sits beside
          search instead of splitting the free space with it. */}
      <div
        className={cn(
          'flex min-w-0 flex-1 items-center gap-3',
          // One title style and place on every page: the h1 always leads, top left.
          '[&>h1]:min-w-0 [&>h1]:truncate [&>h1]:text-sm [&>h1]:font-semibold [&>h1]:tracking-tight [&>h1]:text-foreground',
        )}
      >
        {children}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {showInline && (
          <>
            <ConnectMenu />
            <SupportShortcut />
          </>
        )}
        <Button
          variant="ghost"
          size="icon-sm"
          className="size-7 shrink-0 text-muted-foreground hover:text-foreground"
          aria-keyshortcuts={isMac() ? 'Meta+K' : 'Control+K'}
          title={`${t('preferences.search')} (${isMac() ? '⌘K' : 'Ctrl K'})`}
          onClick={() => window.dispatchEvent(new Event('voicestudio:commands'))}
        >
          <SearchIcon />
          <span className="sr-only">{t('preferences.search')}</span>
        </Button>
        {!showInline && (
          <Popover>
            <PopoverTrigger
              render={<Button variant="ghost" size="icon-sm" />}
              aria-label={t('gallery.more_actions')}
              title={t('gallery.more_actions')}
            >
              <EllipsisIcon />
            </PopoverTrigger>
            <PopoverContent
              align="end"
              aria-label={t('gallery.more_actions')}
              className="flex max-w-[90vw] flex-col items-start gap-1.5 p-2"
            >
              <ConnectMenu overflow labelClassName="inline max-w-52 truncate" />
              <SupportShortcut />
            </PopoverContent>
          </Popover>
        )}
      </div>
    </header>
  );
}
