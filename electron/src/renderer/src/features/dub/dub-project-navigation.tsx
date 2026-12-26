import { useEffect } from 'react';
import { useStore } from '@tanstack/react-store';
import type { useNavigate } from '@tanstack/react-router';
import type { useLongformSession } from '../longform/longform-session';
import type { Dispatch, RefObject, SetStateAction } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Profile } from '@/lib/api/types';
import type { DubSession } from './dub-session';
import { dubInputSelection } from './dub-input-selection';
import { dubNewProjectRequest } from './dub-new-project';
import { DubSaveProject } from './dub-save-project';
import { DubProjectSwitcher } from './dub-project-switcher';
import { DubLayoutMenu } from './dub-layout-menu';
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
import { AudioLinesIcon, PlusIcon, SlidersHorizontalIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';

export interface DubProjectNavigationProps {
  createStoryFromDub: () => void;
  landing: boolean;
  launchControlsCollapsed: boolean;
  longform: ReturnType<typeof useLongformSession>;
  navigate: ReturnType<typeof useNavigate>;
  newProjectOpen: boolean;
  profiles: UseQueryResult<Profile[]>;
  onProjectOpened: () => void;
  projectLocked: boolean;
  projectName: string;
  projectSetupToggle: RefObject<HTMLButtonElement | null>;
  savingBeforeNew: boolean;
  session: DubSession;
  setLaunchControlsCollapsed: Dispatch<SetStateAction<boolean>>;
  setNewProjectOpen: Dispatch<SetStateAction<boolean>>;
  setSavingBeforeNew: Dispatch<SetStateAction<boolean>>;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setStoryOpen: Dispatch<SetStateAction<boolean>>;
  /** Shown only where setup can be closed: the start screen and the stacked layout. */
  setupToggle: boolean;
  sidebarCollapsed: boolean;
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
  onProjectOpened,
  projectLocked,
  projectName,
  projectSetupToggle,
  savingBeforeNew,
  session,
  setLaunchControlsCollapsed,
  setNewProjectOpen,
  setSavingBeforeNew,
  setSidebarCollapsed,
  setStoryOpen,
  setupToggle,
  sidebarCollapsed,
  startNewProject,
  storyFromDub,
  storyOccupied,
  storyOpen,
  switchProjectToggle,
}: DubProjectNavigationProps) {
  const { t } = useTranslation();
  const requested = useStore(dubNewProjectRequest);
  useEffect(() => {
    if (!requested) return;
    dubNewProjectRequest.setState(() => false);
    const staged = dubInputSelection.state;
    if (projectLocked || staged.submitting) return;
    if (session.jobId || staged.media || staged.captions) setNewProjectOpen(true);
  }, [requested, projectLocked, session.jobId, setNewProjectOpen]);
  const setupOpen = !(landing ? launchControlsCollapsed : sidebarCollapsed);
  return (
    <>
      {/* Sits in the title bar beside the page title, so the editor gets the full height. */}
      <div data-slot="dub-project-navigation" className="flex min-w-0 flex-1 items-center gap-2">
        {/* Beside the page name: it opens and closes the pane underneath. */}
        {setupToggle && (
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
            }}
          >
            <SlidersHorizontalIcon />
            <span className="@max-5xl:sr-only">{t('dub.project_setup')}</span>
          </Button>
        )}
        <div className="flex min-w-0 items-center gap-1">
          <DubProjectSwitcher
            projectName={projectName}
            triggerRef={switchProjectToggle}
            onOpened={onProjectOpened}
            footerAction={
              storyFromDub
                ? (close) => (
                    <Button
                      variant="ghost"
                      size="xs"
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
                      onClick={() => {
                        close();
                        if (storyOccupied) setStoryOpen(true);
                        else createStoryFromDub();
                      }}
                    >
                      <AudioLinesIcon />
                      {t('dubWorkspace.createStory')}
                    </Button>
                  )
                : undefined
            }
          />
          <Button
            size="sm"
            variant="ghost"
            className="shrink-0"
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
            <span className="@max-5xl:sr-only">{t('projectActions.new')}</span>
          </Button>
        </div>
        <div className="ms-auto flex shrink-0 items-center gap-1">
          {/* The panel arrangements, only where the workspace is docked. */}
          {!setupToggle && <DubLayoutMenu />}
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
