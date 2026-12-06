import { useState, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDownIcon, FolderOpenIcon } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { DubProjects } from './dub-projects';

/**
 * The project title is the project switcher: it drops down the saved projects
 * (save, search, open, delete) right where the open project is named, so the
 * setup sidebar holds only setup.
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
  /** An action in the dropdown's footer; given a way to close the dropdown. */
  footerAction?: (close: () => void) => ReactNode;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        ref={triggerRef}
        aria-label={t('projectActions.switch')}
        aria-description={projectName || undefined}
        title={projectName || t('projectActions.switch')}
        className={cn(
          buttonVariants({ size: 'sm', variant: 'ghost' }),
          'min-w-0 shrink overflow-hidden data-popup-open:bg-accent',
        )}
      >
        <FolderOpenIcon />
        {projectName ? (
          <span className="max-w-[min(32rem,40vw)] min-w-0 truncate font-medium">{projectName}</span>
        ) : (
          <span className="truncate @max-3xl:sr-only">{t('projectActions.switch')}</span>
        )}
        <ChevronDownIcon className="transition-transform in-data-popup-open:rotate-180" />
      </PopoverTrigger>
      <PopoverContent
        side="bottom"
        align="start"
        aria-label={t('projects.title')}
        data-slot="dub-project-switcher"
        className="flex max-h-[min(32rem,var(--available-height))] w-[min(24rem,calc(100vw-2rem))] flex-col overflow-hidden p-0"
      >
        <DubProjects
          active={open}
          footerAction={footerAction?.(() => setOpen(false))}
          onOpened={() => {
            setOpen(false);
            onOpened();
          }}
        />
      </PopoverContent>
    </Popover>
  );
}
