import { HomeRecentProjects, type HomeRecentProject } from './home-recent-projects';
import { HomeFeatureIcon } from './home-feature-icon';
import { HomeAbout } from './home-about';
import { useLayoutEffect, useRef, useState } from 'react';
import { ConfirmDialog } from '@/features/clone/confirm-dialog';
import './home-page.css';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { ProfileAvatar } from '@/components/profile-avatar';
import { Button } from '@/components/ui/button';
import { useProfiles } from '@/hooks/use-profiles';
import { patchCloneSettings } from '@/lib/store/clone-settings';
import { selectCloneProfile } from '@/lib/store/reference';
import {
  blankLongformDraft,
  replaceLongformDraft,
  longformSession,
} from '@/features/longform/longform-session';
import { dubProjectsQuery, longformProjectsQuery } from '@/features/projects/project-queries';
import { useHistory } from '@/hooks/use-history';
import { openTake } from '@/lib/store/takes';
import { setWorkspace, useWorkspace } from '@/lib/store/workspace';
import { displayTitle, formatRelative } from '@/features/clone/format';
import { isVoiceWorkspaceTake, playbackKindLabelKey, takePlaybackKind, clipTitle } from '@/lib/audio/playback-kind';
import { formatClock } from '@/components/media-clock';
import { dubInputSelection, useHasStagedDubInputs } from '@/features/dub/dub-input-selection';
import { dubSession, openDubProject } from '@/features/dub/dub-session';
import { timestamp, type DubProject } from '@/features/projects/project-format';
import { Link, useNavigate } from '@tanstack/react-router';
import { useQuery } from '@tanstack/react-query';
import { apiJson, describeError } from '@/lib/api/client';
import {
  readDraft,
  replaceRecipe,
  restoreDesignProfile,
  writeDraft,
} from '@/features/design/design-draft';
import {
  ArrowRightIcon,
  AudioLinesIcon,
  LibraryIcon,
  FolderOpenIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface Destination {
  to: string;
  label: string;
  description: string;
}

interface ExportRecord {
  id: string;
  filename: string;
  destination_path: string;
  mode?: string;
}

const iconTones: Record<string, string> = {
  '/clone':
    'bg-sky-100 text-sky-700 ring-sky-300/60 dark:bg-sky-400/15 dark:text-sky-300 dark:ring-sky-300/30',
  '/design':
    'bg-violet-100 text-violet-700 ring-violet-300/60 dark:bg-violet-400/15 dark:text-violet-300 dark:ring-violet-300/30',
  '/dub':
    'bg-teal-100 text-teal-700 ring-teal-300/60 dark:bg-teal-400/15 dark:text-teal-300 dark:ring-teal-300/30',
  '/stories':
    'bg-rose-100 text-rose-700 ring-rose-300/60 dark:bg-rose-400/15 dark:text-rose-300 dark:ring-rose-300/30',
  '/audiobook':
    'bg-amber-100 text-amber-800 ring-amber-300/60 dark:bg-amber-400/15 dark:text-amber-200 dark:ring-amber-300/30',
  '/gallery':
    'bg-fuchsia-100 text-fuchsia-700 ring-fuchsia-300/60 dark:bg-fuchsia-400/15 dark:text-fuchsia-300 dark:ring-fuchsia-300/30',
  '/transcriptions':
    'bg-cyan-100 text-cyan-700 ring-cyan-300/60 dark:bg-cyan-400/15 dark:text-cyan-200 dark:ring-cyan-300/30',
  '/workflows':
    'bg-indigo-100 text-indigo-700 ring-indigo-300/60 dark:bg-indigo-400/15 dark:text-indigo-300 dark:ring-indigo-300/30',
  '/tools':
    'bg-slate-100 text-slate-700 ring-slate-300/60 dark:bg-slate-300/15 dark:text-slate-200 dark:ring-slate-300/30',
};

function DestinationList({ items, primary = false }: { items: Destination[]; primary?: boolean }) {
  return (
    <div className={`home-destinations home-destinations--${primary ? 'primary' : 'secondary'}`}>
      {items.map(({ to, label, description }) => (
        <Link
          key={to}
          to={to}
          data-destination={to}
          className={`home-destination group ${primary ? 'home-destination--primary' : 'home-destination--secondary'}`}
        >
          <div
            className={`home-destination-icon flex size-10 items-center justify-center rounded-xl ring-1 ring-inset shadow-[inset_0_1px_0_rgb(255_255_255/10%)] ${iconTones[to]}`}
          >
            <HomeFeatureIcon destination={to} />
          </div>
          <div className="home-destination-copy">
            <h3>{label}</h3>
            <p>{description}</p>
          </div>
          <ArrowRightIcon className="home-destination-arrow" aria-hidden="true" />
        </Link>
      ))}
    </div>
  );
}

export function HomePage() {
  const { homeLibraryOpen } = useWorkspace();
  const hasStagedInputs = useHasStagedDubInputs();
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const [projectError, setProjectError] = useState<string | null>(null);
  const [pendingProject, setPendingProject] = useState<HomeRecentProject | null>(null);
  const [openingProject, setOpeningProject] = useState(false);
  const projectLoad = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => projectLoad.current?.abort(), []);
  const { data: profiles = [] } = useProfiles();
  const { data: exports = [] } = useQuery({
    queryKey: ['export-history'],
    queryFn: ({ signal }) => apiJson<ExportRecord[]>('/export/history', { signal }),
    staleTime: 30_000,
  });
  const { data: dubProjects = [] } = useQuery(dubProjectsQuery);
  const { data: longformProjects = [] } = useQuery(longformProjectsQuery);
  const { data: history = [] } = useHistory();
  const destinations: Destination[] = [
    {
      to: '/clone',
      label: t('nav.clone'),
      description: t('clone.reference_hint'),
    },
    {
      to: '/design',
      label: t('designWorkspace.title'),
      description: t('homeUi.design'),
    },
    {
      to: '/dub',
      label: t('dubWorkspace.title'),
      description: t('homeUi.dub'),
    },
    {
      to: '/stories',
      label: t('nav.stories'),
      description: t('homeUi.stories'),
    },
    {
      to: '/audiobook',
      label: t('audiobook.title'),
      description: t('homeUi.audiobook'),
    },
    {
      to: '/gallery',
      label: t('nav.gallery'),
      description: t('gallery.subtitle'),
    },
    {
      to: '/transcriptions',
      label: t('nav.transcribe'),
      description: t('homeUi.transcribe'),
    },
    {
      to: '/workflows',
      label: t('workflows.title'),
      description: t('workflows.description'),
    },
    {
      to: '/tools',
      label: t('tools.title'),
      description: t('tools.desc'),
    },
  ];
  const recentProjects = [
    ...dubProjects.map((project) => ({
      kind: 'dub' as const,
      project,
      updatedAt: timestamp(project.updated_at),
    })),
    ...longformProjects.map((project) => ({
      kind: 'longform' as const,
      project,
      updatedAt: project.updatedAt,
    })),
  ]
    .sort((a, b) => b.updatedAt - a.updatedAt)
    .slice(0, 5);
  const project = recentProjects[0];
  const newestTake = history.filter(isVoiceWorkspaceTake).reduce<(typeof history)[number] | undefined>(
    (latest, item) =>
      !latest || timestamp(item.created_at) > timestamp(latest.created_at) ? item : latest,
    undefined,
  );
  const take =
    newestTake && (!project || timestamp(newestTake.created_at) > project.updatedAt)
      ? newestTake
      : undefined;
  const featured = take
    ? {
        title: clipTitle(displayTitle(take.text || ''), 120) || t('projects.generated_audio'),
        kind: t(playbackKindLabelKey(takePlaybackKind(take.mode))),
        detail: take.duration_seconds ? formatClock(take.duration_seconds) : '',
        date: timestamp(take.created_at),
      }
    : project
      ? {
          title: project.project.name,
          kind: t(
            project.kind === 'dub'
              ? 'dubWorkspace.title'
              : project.project.mode === 'stories'
                ? 'nav.stories'
                : 'audiobook.title',
          ),
          detail: '',
          date: project.updatedAt,
        }
      : null;
  const otherProjects = (take ? recentProjects : recentProjects.slice(1)).slice(0, 4);
  const openProject = (item: HomeRecentProject) => {
    setProjectError(null);
    if (longformSession.state.active) {
      setProjectError(t('audiobook.blocked.busy'));
      return;
    }
    setPendingProject(item);
  };
  const confirmProject = async () => {
    const item = pendingProject;
    if (!item || openingProject || projectLoad.current) return;
    if (longformSession.state.active) {
      setProjectError(t('audiobook.blocked.busy'));
      return;
    }
    if (item.kind === 'dub') {
      const snapshot = dubSession.state;
      const selectedInputs = dubInputSelection.state;
      const controller = new AbortController();
      projectLoad.current = controller;
      setOpeningProject(true);
      try {
        const project = await apiJson<DubProject>(
          '/projects/' + encodeURIComponent(item.project.id),
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (dubSession.state !== snapshot || dubInputSelection.state !== selectedInputs) {
          setProjectError(t('projects.draft_changed'));
        } else if (longformSession.state.active) {
          setProjectError(t('audiobook.blocked.busy'));
        } else if (!openDubProject(project)) {
          setProjectError(t('sidebarTools.wait'));
        } else {
          await navigate({ to: '/dub' });
        }
      } catch (error) {
        if (!controller.signal.aborted) setProjectError(describeError(error));
      } finally {
        projectLoad.current = null;
        setOpeningProject(false);
      }
      return;
    }
    if (
      !replaceLongformDraft(item.project.mode, {
        ...blankLongformDraft(),
        ...structuredClone(item.project.draft),
        projectId: item.project.id,
      })
    )
      return;
    setProjectError(null);
    await navigate({
      to: item.project.mode === 'stories' ? '/stories' : '/audiobook',
    });
  };
  /** Open a saved voice in its original creation workflow and restore settings. */
  const useProfile = async (profile: (typeof profiles)[number]) => {
    if (profile.kind === 'design') {
      const current = readDraft();
      const restored = restoreDesignProfile(profile, current.seed);
      writeDraft(
        replaceRecipe(current, {
          attrs: restored.attrs,
          seed: restored.seed,
          profileId: restored.profileId,
          description: restored.description,
          picks: restored.picks,
          mapped: restored.mapped,
        }),
      );
      patchCloneSettings({ language: restored.language });
      await navigate({ to: '/design' });
      return;
    }
    selectCloneProfile(profile);
    await navigate({ to: '/clone' });
  };
  const resume = async () => {
    if (take) {
      setWorkspace({ editingProfileId: null, panel: null });
      openTake(take);
      await navigate({ to: take.mode === 'design' ? '/design' : '/clone' });
    } else if (project) {
      openProject(project);
    }
  };
  return (
    <div className="flex h-full min-h-0 flex-col">
      {projectError && (
        <p role="alert" className="text-sm text-destructive">
          {projectError}
        </p>
      )}
      <ConfirmDialog
        open={pendingProject !== null}
        onOpenChange={(open) => {
          if (!open && !openingProject) setPendingProject(null);
        }}
        title={pendingProject?.project.name ?? ''}
        description={t(
          pendingProject?.kind === 'dub' && hasStagedInputs
            ? 'projectActions.open_discard_inputs'
            : 'projectActions.open',
          { name: pendingProject?.project.name ?? '' },
        )}
        destructive
        confirmDisabled={openingProject}
        onConfirm={async () => {
          await confirmProject();
          setPendingProject(null);
        }}
      />
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('nav.home')}</h1>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="ms-auto"
          aria-label={t('clone.saved_profiles')}
          title={t('clone.saved_profiles')}
          aria-expanded={homeLibraryOpen}
          onClick={() => setWorkspace({ homeLibraryOpen: !homeLibraryOpen })}
        >
          <LibraryIcon />
        </Button>
        <Link
          to="/projects"
          className=" inline-flex items-center gap-2 text-xs text-muted-foreground hover:text-foreground"
        >
          <FolderOpenIcon className="size-4" />
          {t('projects.title')}
        </Link>
      </WorkspaceHeader>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="home-content mx-auto w-full max-w-6xl">
          <div className="home-launcher" data-returning={Boolean(featured)}>
            {featured && (
              <section aria-labelledby="home-continue" className="home-resume">
                <h2 id="home-continue" className="text-sm font-medium text-muted-foreground">
                  {t('homeUi.continueWorking')}
                </h2>
                <div className="my-auto min-w-0 py-4">
                  <p className="mb-2 flex items-center gap-2 text-xs font-medium text-muted-foreground">
                    {take ? <AudioLinesIcon size={16} /> : <FolderOpenIcon size={16} />}
                    {featured.kind}
                    {featured.detail && <span>· {featured.detail}</span>}
                  </p>
                  <h3
                    id="home-latest-title"
                    dir="auto"
                    className="line-clamp-3 text-2xl leading-tight font-semibold tracking-tight [overflow-wrap:anywhere]"
                  >
                    {featured.title}
                  </h3>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <Button
                    aria-labelledby="home-resume-label home-latest-title"
                    className="rounded-full px-4"
                    onClick={() => void resume()}
                  >
                    <span id="home-resume-label">{t('common.resume')}</span>
                    <ArrowRightIcon />
                  </Button>
                  {featured.date > 0 && (
                    <span className="text-xs text-muted-foreground">
                      {formatRelative(featured.date, i18n.language)}
                    </span>
                  )}
                </div>
              </section>
            )}
            <section aria-labelledby="home-create" className="min-w-0">
              <h2 id="home-create" className="mb-2 px-1 text-lg font-semibold">
                {t('homeUi.startCreating')}
              </h2>
              <DestinationList items={destinations.slice(0, 3)} primary />
            </section>
          </div>
          <HomeRecentProjects items={otherProjects} onOpen={openProject} />
          <section className="mt-7" aria-labelledby="home-workspaces">
            <h2 id="home-workspaces" className="mb-2 px-1 text-sm font-medium">
              {t('nav.workspaces')}
            </h2>
            <DestinationList items={destinations.slice(3)} />
          </section>
          {exports.length > 0 && (
            <section className="mt-8">
              <div className="mb-2 flex items-center justify-between px-1">
                <h2 className="flex items-center gap-2 text-sm font-medium">
                  <FolderOpenIcon className="size-4 text-muted-foreground" />
                  {t('projects.exports')}
                </h2>
                <Link
                  to="/projects"
                  className="text-xs text-muted-foreground hover:text-foreground"
                >
                  {t('projects.all')}
                </Link>
              </div>
              <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,220px),1fr))] gap-2">
                {exports.slice(0, 4).map((record) => (
                  <Link
                    key={record.id}
                    to="/projects"
                    className="group flex min-w-0 items-center gap-3 studio-panel px-3 py-2.5 outline-none transition-colors hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <FolderOpenIcon className="size-4 shrink-0 text-primary" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium">
                        {record.filename ||
                          record.destination_path.split(/[\\/]/).pop() ||
                          t('projects.export')}
                      </span>
                      {record.mode && (
                        <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                          {record.mode}
                        </span>
                      )}
                    </span>
                    <ArrowRightIcon className="size-3.5 shrink-0 text-muted-foreground opacity-60 transition-opacity group-hover:opacity-100" />
                  </Link>
                ))}
              </div>
            </section>
          )}

          {profiles.length > 0 && (
            <section className="mt-8">
              {profiles.length > 0 && (
                <div>
                  <div className="mb-2 flex items-center justify-between px-1">
                    <h2 className="text-sm font-medium">{t('clone.saved_profiles')}</h2>
                    <Link
                      to="/projects"
                      className="text-xs text-muted-foreground hover:text-foreground"
                    >
                      {t('projects.all')}
                    </Link>
                  </div>
                  <div className="grid gap-1 studio-panel p-2 @3xl:grid-cols-2">
                    {profiles.slice(0, 4).map((profile) => (
                      <div
                        key={profile.id}
                        className="flex min-w-0 items-center gap-3 rounded-xl px-2.5 py-2 hover:bg-accent/50"
                      >
                        <ProfileAvatar name={profile.name} imageUrl={profile.image_url} />
                        <span className="min-w-0 flex-1 truncate text-sm font-medium">
                          {profile.name}
                        </span>
                        <Button size="sm" variant="ghost" onClick={() => void useProfile(profile)}>
                          {t('clone.select_profile')}
                        </Button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </section>
          )}
          <HomeAbout />
        </div>
      </div>
    </div>
  );
}
