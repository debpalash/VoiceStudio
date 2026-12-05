import type { useNavigate } from '@tanstack/react-router';
import type { useLongformSession } from '../longform/longform-session';
import type { Dispatch, RefObject, SetStateAction } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Profile } from '@/lib/api/types';
import type { DubSession } from './dub-session';
import { dubInputSelection } from './dub-input-selection';
import { DubSaveProject } from './dub-save-project';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { ConfirmDialog } from '../clone/confirm-dialog';
import { useTranslation } from 'react-i18next';
import {
  ChevronDownIcon,
  AudioLinesIcon,
  PlusIcon,
  SlidersHorizontalIcon,
  FolderOpenIcon,
} from 'lucide-react';
import { Button } from '@/components/ui/button';

export interface DubProjectNavigationProps {
  createStoryFromDub: () => void;
  landing: boolean;
  launchControlsCollapsed: boolean;
  longform: ReturnType<typeof useLongformSession>;
  navigate: ReturnType<typeof useNavigate>;
  newProjectOpen: boolean;
  profiles: UseQueryResult<Profile[]>;
  projectListOpen: boolean;
  projectLocked: boolean;
  projectName: string;
  projectSetupToggle: RefObject<HTMLButtonElement | null>;
  savingBeforeNew: boolean;
  session: DubSession;
  setLaunchControlsCollapsed: Dispatch<SetStateAction<boolean>>;
  setNewProjectOpen: Dispatch<SetStateAction<boolean>>;
  setSavingBeforeNew: Dispatch<SetStateAction<boolean>>;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setSidebarView: Dispatch<SetStateAction<'controls' | 'library'>>;
  setStoryOpen: Dispatch<SetStateAction<boolean>>;
  sidebarCollapsed: boolean;
  sidebarView: 'controls' | 'library';
  startNewProject: () => void;
  storyFromDub: boolean;
  storyOccupied: boolean;
  storyOpen: boolean;
  switchProjectToggle: RefObject<HTMLButtonElement | null>;
}

export function DubProjectNavigation({
  createStoryFromDub,
  landing,
  launchControlsCollapsed,
  longform,
  newProjectOpen,
  profiles,
  projectListOpen,
  projectLocked,
  projectName,
  projectSetupToggle,
  savingBeforeNew,
  session,
  setLaunchControlsCollapsed,
  setNewProjectOpen,
  setSavingBeforeNew,
  setSidebarCollapsed,
  setSidebarView,
  setStoryOpen,
  sidebarCollapsed,
  sidebarView,
  startNewProject,
  storyFromDub,
  storyOccupied,
  storyOpen,
  switchProjectToggle,
}: DubProjectNavigationProps) {
  const { t } = useTranslation();
  const setupOpen =
    sidebarView === 'controls' && !(landing ? launchControlsCollapsed : sidebarCollapsed);
  return (
    <>
      {/* Sits in the title bar beside the page title, so the editor gets the full height. */}
      <div data-slot="dub-project-navigation" className="flex min-w-0 flex-1 items-center gap-2">
        {/* Beside the page name: it opens and closes the pane underneath. */}
        <Button
          ref={projectSetupToggle}
          size="sm"
          title={t('dub.project_setup')}
          variant={setupOpen ? 'secondary' : 'ghost'}
          className="shrink-0"
          aria-expanded={setupOpen}
          onClick={() => {
            if (landing) setLaunchControlsCollapsed(setupOpen);
            else setSidebarCollapsed(setupOpen);
            setSidebarView('controls');
          }}
        >
          <SlidersHorizontalIcon />
          <span className="@max-5xl:sr-only">{t('dub.project_setup')}</span>
        </Button>
        <div className="flex min-w-0 items-center gap-1">
          <Button
            ref={switchProjectToggle}
            size="sm"
            variant="ghost"
            className="min-w-0 shrink overflow-hidden"
            aria-label={t('projectActions.switch')}
            aria-description={projectName || undefined}
            title={t('projectActions.switch')}
            aria-expanded={projectListOpen}
            onClick={() => {
              if (projectListOpen) {
                setSidebarView('controls');
                if (landing) setLaunchControlsCollapsed(true);
                return;
              }
              setSidebarView('library');
              if (landing) setLaunchControlsCollapsed(false);
              else setSidebarCollapsed(false);
            }}
          >
            <FolderOpenIcon />
            {projectName ? (
              <span title={projectName} className="max-w-[18rem] min-w-0 truncate font-medium">
                {projectName}
              </span>
            ) : (
              <span className="truncate @max-3xl:sr-only">{t('projectActions.switch')}</span>
            )}
            <ChevronDownIcon />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            className="shrink-0"
            aria-label={t('projectActions.new')}
            title={t('projectActions.new')}
            disabled={projectLocked}
            onClick={() => {
              const staged = dubInputSelection.state;
              if (staged.submitting) return;
              if (session.jobId || staged.media || staged.captions) setNewProjectOpen(true);
              else startNewProject();
            }}
          >
            <PlusIcon />
          </Button>
        </div>
        <div className="ms-auto flex shrink-0 items-center gap-1">
          {storyFromDub && (
            <Button
              variant="ghost"
              size="sm"
              // editLongform is a no-op while a longform render is running, so the
              // action would navigate to Stories having loaded nothing.
              disabled={Boolean(longform.active) || !profiles.isSuccess}
              title={
                longform.active
                  ? t('dubWorkspace.storyBusy')
                  : !profiles.isSuccess
                    ? t(profiles.isError ? 'common.error' : 'common.loading')
                    : t('dubWorkspace.createStory')
              }
              onClick={() => (storyOccupied ? setStoryOpen(true) : createStoryFromDub())}
            >
              <AudioLinesIcon />
              <span className="@max-5xl:sr-only">{t('dubWorkspace.createStory')}</span>
            </Button>
          )}
        </div>
      </div>
      <Dialog
        open={newProjectOpen}
        onOpenChange={(open) => {
          if (!savingBeforeNew) setNewProjectOpen(open);
        }}
      >
        <DialogContent showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>{t('projectActions.new')}</DialogTitle>
            <DialogDescription>{t('projectActions.new_confirm')}</DialogDescription>
          </DialogHeader>
          {session.jobId && (
            <DubSaveProject onSaved={startNewProject} onSavingChange={setSavingBeforeNew} />
          )}
          <DialogFooter>
            <Button
              variant="ghost"
              disabled={savingBeforeNew}
              onClick={() => setNewProjectOpen(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button
              variant="outline"
              disabled={projectLocked || savingBeforeNew}
              onClick={startNewProject}
            >
              {t('projectActions.start_unsaved')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={storyOpen}
        onOpenChange={setStoryOpen}
        title={t('dubWorkspace.createStory')}
        description={t('dubWorkspace.createStoryConfirm')}
        confirmLabel={t('dubWorkspace.createStory')}
        destructive
        onConfirm={createStoryFromDub}
      />
    </>
  );
}
