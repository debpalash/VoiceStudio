import { HomeRecentProjects, type HomeRecentProject } from './home-recent-projects';
import { HomeFeatureBadge } from './home-feature-icon';
import { HomeSectionHeader } from './home-section-header';
import { AudioPreviewButton } from '@/components/audio-preview-button';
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
import {
  isVoiceWorkspaceTake,
  playbackKindLabelKey,
  takePlaybackKind,
  clipTitle,
} from '@/lib/audio/playback-kind';
import { formatClock } from '@/components/media-clock';
import { dubInputSelection, useHasStagedDubInputs } from '@/features/dub/dub-input-selection';
import { dubSession, openDubProject } from '@/features/dub/dub-session';
import { projectDisplayName, timestamp, type DubProject } from '@/features/projects/project-format';
import { Link, useNavigate } from '@tanstack/react-router';
import { useQuery } from '@tanstack/react-query';
import { apiJson, describeError, profileAudioUrl } from '@/lib/api/client';
import {
  readDraft,
  replaceRecipe,
  restoreDesignProfile,
  writeDraft,
} from '@/features/design/design-draft';
import { ArrowRightIcon, AudioLinesIcon, LibraryIcon, FolderOpenIcon } from 'lucide-react';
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
          <HomeFeatureBadge destination={to} size={primary ? 'md' : 'sm'} />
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
      to: '/music/create',
      label: t('music.make'),
      description: t('music.prompt'),
    },
    {
      to: '/audiobook',
      label: t('audiobook.title'),
      description: t('homeUi.audiobook'),
    },
    {
      to: '/gallery',
      label: t('nav.gallery'),
      description: t('homeUi.gallery'),
    },
    {
      to: '/transcriptions',
      label: t('nav.transcribe'),
      description: t('homeUi.transcribe'),
    },
    {
      to: '/workflows',
      label: t('workflows.title'),
      description: t('homeUi.workflows'),
    },
    {
      to: '/tools',
      label: t('tools.title'),
      description: t('homeUi.tools'),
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
  const newestTake = history
    .filter(isVoiceWorkspaceTake)
    .reduce<(typeof history)[number] | undefined>(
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
          title:
            project.kind === 'dub' ? projectDisplayName(project.project.name) : project.project.name,
          kind: t(
            project.kind === 'dub'
              ? 'dubWorkspace.title'
              : project.project.mode === 'stories'
                ? 'nav.stories'
                : 'audiobook.title',
          ),
          detail:
            project.kind === 'dub' && project.project.duration
              ? formatClock(project.project.duration)
              : '',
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
      <WorkspaceHeader inlineShortcuts>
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
          title={t('projects.title')}
          className="inline-flex h-7 min-w-7 items-center justify-center gap-2 text-xs text-muted-foreground hover:text-foreground"
        >
          <FolderOpenIcon className="size-4 shrink-0" />
          <span className="@max-[40rem]:sr-only">{t('projects.title')}</span>
        </Link>
      </WorkspaceHeader>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="home-content mx-auto w-full max-w-6xl">
          <div className="home-launcher" data-returning={Boolean(featured)}>
            {featured && (
              <section aria-labelledby="home-continue" className="home-launcher-column">
                <HomeSectionHeader id="home-continue" title={t('homeUi.continueWorking')} />
                <div className="home-resume">
                  <svg
                    className="home-resume-art"
                    aria-hidden="true"
                    viewBox="0 0 360 180"
                    preserveAspectRatio="xMaxYMid slice"
                  >
                    {Array.from({ length: 23 }, (_, i) => (
                      <path
                        key={i}
                        d={`M0 130 C140 ${260 - i * 6} 222 ${-150 + i * 14} 380 ${78 + i * 3}`}
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.25"
                      />
                    ))}
                  </svg>
                  <div className="my-auto min-w-0 py-2">
                    <p className="mb-2 flex items-center gap-2 text-xs font-medium text-muted-foreground">
                      {take ? <AudioLinesIcon size={16} /> : <FolderOpenIcon size={16} />}
                      {featured.kind}
                      {featured.detail && <span>· {featured.detail}</span>}
                    </p>
                    <h3
                      id="home-latest-title"
                      title={!take && project?.kind === 'dub' ? project.project.name : undefined}
                      dir="auto"
                      className="line-clamp-3 text-xl leading-tight font-semibold tracking-tight [overflow-wrap:anywhere]"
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
                </div>
              </section>
            )}
            <section aria-labelledby="home-create" className="home-launcher-column">
              <HomeSectionHeader id="home-create" title={t('homeUi.startCreating')} />
              <DestinationList items={destinations.slice(0, 3)} primary />
            </section>
          </div>
          <HomeRecentProjects items={otherProjects} onOpen={openProject} />
          <section className="home-section" aria-labelledby="home-workspaces">
            <HomeSectionHeader id="home-workspaces" title={t('nav.workspaces')} />
            <DestinationList items={destinations.slice(3)} />
          </section>
          {exports.length > 0 && (
            <section className="home-section" aria-labelledby="home-exports">
              <HomeSectionHeader
                id="home-exports"
                title={t('projects.exports')}
                allTo="/projects"
              />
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
            <section className="home-section" aria-labelledby="home-voices">
              <HomeSectionHeader
                id="home-voices"
                title={t('clone.saved_profiles')}
                allTo="/personas"
              />
              <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,260px),1fr))] gap-2">
                {profiles.slice(0, 4).map((profile) => {
                  const hasAudio = Boolean(profile.ref_audio_path || profile.locked_audio_path);
                  return (
                    <div key={profile.id} className="home-voice studio-panel">
                      <ProfileAvatar name={profile.name} imageUrl={profile.image_url} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{profile.name}</span>
                        <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                          {t(
                            profile.kind === 'design'
                              ? 'projects.designed_voice'
                              : 'projects.cloned_voice',
                          )}
                        </span>
                      </span>
                      {hasAudio && (
                        <AudioPreviewButton
                          src={profileAudioUrl(profile.id, profile.audio_url)}
                          source={'home-profile-' + profile.id}
                        />
                      )}
                      <Button size="sm" variant="outline" onClick={() => void useProfile(profile)}>
                        {t('clone.select_profile')}
                      </Button>
                    </div>
                  );
                })}
              </div>
            </section>
          )}
          <HomeAbout />
        </div>
      </div>
    </div>
  );
}
