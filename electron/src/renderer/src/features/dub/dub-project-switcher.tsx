import { useState, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDownIcon, FilmIcon, FolderOpenIcon } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { DubProjects } from './dub-projects';
import { DubSaveProject } from './dub-save-project';

// Title bar tokens: the palette's control colours, one hairline around the pair.
const SEGMENT = cn(
  buttonVariants({ size: 'sm', variant: 'ghost' }),
  'min-w-0 rounded-none data-popup-open:bg-(--toolbar-control-hover)',
);
const PANEL = 'flex flex-col overflow-hidden p-0';

/**
 * The project as one split control in the title bar: the open project's name
 * (capped, so a long title never crowds the bar) drops down what applies to
 * it — rename, save, save a copy, Create Story — and the folder beside it
 * drops down every saved project to switch to, with the library a click away.
 */
export function DubProjectSwitcher({
  projectName,
  triggerRef,
  onOpened,
  footerAction,
}: {
  projectName: string;
  triggerRef: RefObject<HTMLButtonElement | null>;
  /** A project was opened: clear what belonged to the previous one. */
  onOpened: () => void;
  /** An action on the open project; given a way to close its dropdown. */
  footerAction?: (close: () => void) => ReactNode;
}) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState(false);
  const [all, setAll] = useState(false);
  const action = footerAction?.(() => setCurrent(false));
  return (
    <div
      data-slot="dub-project-control"
      className="flex min-w-0 items-stretch overflow-hidden rounded-md ring-1 ring-(--toolbar-control-hover) ring-inset"
    >
      {projectName && (
        <Popover open={current} onOpenChange={setCurrent}>
          <PopoverTrigger
            data-slot="button"
            title={projectName}
            // The name truncates first; the icons and padding (64px) never squeeze away.
            className={cn(SEGMENT, 'min-w-16 shrink gap-1.5 ps-2.5 pe-2')}
          >
            <FilmIcon className="text-muted-foreground" />
            <span className="max-w-[min(16rem,22vw)] min-w-0 truncate font-medium">
              {projectName}
            </span>
            <ChevronDownIcon className="text-muted-foreground transition-transform in-data-popup-open:rotate-180 @max-3xl:hidden" />
          </PopoverTrigger>
          <PopoverContent
            side="bottom"
            align="start"
            aria-label={projectName}
            data-slot="dub-project-current"
            className={cn(PANEL, 'w-[min(22rem,calc(100vw-2rem))]')}
          >
            <DubSaveProject />
            {action && (
              <div className="flex h-9 items-center border-t border-border/45 px-1.5">
                {action}
              </div>
            )}
          </PopoverContent>
        </Popover>
      )}
      {projectName && (
        <span aria-hidden="true" className="my-1.5 w-px shrink-0 bg-(--toolbar-control-hover)" />
      )}
      <Popover open={all} onOpenChange={setAll}>
        <PopoverTrigger
          ref={triggerRef}
          data-slot="button"
          aria-label={t('projectActions.switch')}
          aria-description={projectName || undefined}
          title={t('projectActions.switch')}
          className={cn(SEGMENT, 'min-w-6 shrink-0 gap-1 px-2 @max-3xl:px-1')}
        >
          <FolderOpenIcon />
          {!projectName && (
            <span className="truncate @max-3xl:sr-only">{t('projectActions.switch')}</span>
          )}
          <ChevronDownIcon className="text-muted-foreground transition-transform in-data-popup-open:rotate-180 @max-3xl:hidden" />
        </PopoverTrigger>
        <PopoverContent
          side="bottom"
          align={projectName ? 'end' : 'start'}
          aria-label={t('projects.title')}
          data-slot="dub-project-switcher"
          className={cn(
            PANEL,
            'max-h-[min(32rem,var(--available-height))] w-[min(24rem,calc(100vw-2rem))]',
          )}
        >
          <DubProjects
            active={all}
            showSave={false}
            onOpened={() => {
              setAll(false);
              onOpened();
            }}
          />
        </PopoverContent>
      </Popover>
    </div>
  );
}
