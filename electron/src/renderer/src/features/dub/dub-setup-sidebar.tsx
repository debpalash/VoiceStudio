import { type Dispatch, type ReactNode, type RefObject, type SetStateAction } from 'react';
import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { Profile } from '@/lib/api/types';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { DubSegment, DubSession } from './dub-session';
import type { ArgosPackStatus } from './argos-packs';
import { type DubGuideStep } from './dub-project-guide';
import type { DubGenerationOptions } from './dub-generation-request';
import { DubProjects } from './dub-projects';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { DubExportContent } from './dub-export-popover';
import { DubTranslationPanel } from './dub-translation-panel';
import { CastingBoard } from './casting-board';
import { DubTimingPanel } from './dub-timing-panel';
import { useTranslation } from 'react-i18next';
import {
  Clock3Icon,
  DownloadIcon,
  FilmIcon,
  LanguagesIcon,
  SlidersHorizontalIcon,
  UsersIcon,
} from 'lucide-react';
import { castSpeakers } from '@shared/utils/segments';
import { DubInspector, useInspectorFollowsGuide } from './dub-inspector';
import { DubVoiceControls } from './dub-voice-controls';
import { resetPlaybackClock } from '@/lib/audio/playback-clock';
import { assignDubSpeakerProfile } from './dub-session';
import { useMediaQuery } from '@/hooks/use-media-query';

const PROJECTS_BELOW_QUERY = '(min-height: 60rem)';

export interface DubSetupSidebarProps {
  actions: ReactNode;
  actionsInSetup: boolean;
  argosPacks: UseQueryResult<ArgosPackStatus, Error>;
  audioOnlyPreview: boolean;
  busy: boolean;
  cancelVerification: () => void;
  capturePreviewPosition: (stopAudition?: boolean) => void;
  clearAuditions: () => void;
  clearCueSelection: () => void;
  code: string | undefined;
  completePublication: string | undefined;
  completeRevision: string;
  completedAudioUrl: string;
  exportGuide: RefObject<HTMLDivElement | null>;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  hasMonitor: boolean;
  input: RefObject<HTMLInputElement | null>;
  installArgosLanguagePacks: () => Promise<void>;
  installingArgosPacks: boolean;
  job: string;
  landing: boolean;
  languageGuide: RefObject<HTMLDivElement | null>;
  launchControlsCollapsed: boolean;
  missingArgosPacks: { source_lang: string; target_lang: string; installed: boolean }[];
  pendingCueRange: RefObject<{ cueId: string; track: string; seekId: number } | null>;
  playbackSource: string;
  previewHandoff: RefObject<{ time: number; play: boolean; seekId: number } | null>;
  previewMix: string;
  previewPosition: RefObject<{ source: string; url: string; time: number; play: boolean } | null>;
  profiles: UseQueryResult<Profile[]>;
  provider: TranslationEngine | undefined;
  queryClient: QueryClient;
  sampleDownloadAbort: RefObject<AbortController | null>;
  session: DubSession;
  setAudioOnlyPreview: Dispatch<SetStateAction<boolean>>;
  setGenerationReview: Dispatch<
    SetStateAction<{
      options: DubGenerationOptions;
      segments?: DubSegment[] | undefined;
      effectiveTts?: string | undefined;
    } | null>
  >;
  setGlossaryCount: Dispatch<SetStateAction<number>>;
  setGlossaryOpen: Dispatch<SetStateAction<boolean>>;
  setLocalSource: Dispatch<
    SetStateAction<{ name: string; size: number; url?: string | undefined } | null>
  >;
  setPaneChoice: Dispatch<SetStateAction<{ jobId: string | null; collapsed: boolean } | undefined>>;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  setPreviewChoice: Dispatch<SetStateAction<{ job: string | null; track: string } | undefined>>;
  setSidebarView: Dispatch<SetStateAction<'controls' | 'library'>>;
  sidebarCollapsed: boolean;
  sidebarView: 'controls' | 'library';
  source: string;
  sourcePanel: ReactNode;
  switchProjectToggle: RefObject<HTMLButtonElement | null>;
  voiceGuide: RefObject<HTMLDivElement | null>;
  workflow: ReactNode;
}

export function DubSetupSidebar({
  actions,
  actionsInSetup,
  argosPacks,
  audioOnlyPreview,
  busy,
  cancelVerification,
  capturePreviewPosition,
  clearAuditions,
  clearCueSelection,
  code,
  completePublication,
  completeRevision,
  completedAudioUrl,
  exportGuide,
  guide,
  hasMonitor,
  installArgosLanguagePacks,
  installingArgosPacks,
  job,
  landing,
  languageGuide,
  launchControlsCollapsed,
  missingArgosPacks,
  pendingCueRange,
  playbackSource,
  previewHandoff,
  previewMix,
  previewPosition,
  profiles,
  provider,
  queryClient,
  sampleDownloadAbort,
  session,
  setAudioOnlyPreview,
  setGenerationReview,
  setGlossaryCount,
  setGlossaryOpen,
  setLocalSource,
  setPaneChoice,
  setPasteTranslationOpen,
  setPreviewChoice,
  setSidebarView,
  sidebarCollapsed,
  sidebarView,
  sourcePanel,
  switchProjectToggle,
  voiceGuide,
  workflow,
}: DubSetupSidebarProps) {
  const { t } = useTranslation();
  const locked = busy || Boolean(session.recovery);
  const speakers = castSpeakers(session.segments).length;
  useInspectorFollowsGuide(guide.nextStep, guide.running);
  // A tall sidebar has room below the setup panes: the project list lives there.
  const projectsBelow = useMediaQuery(PROJECTS_BELOW_QUERY) && !landing;
  const projectOpened = () => {
    sampleDownloadAbort.current?.abort();
    cancelVerification();
    clearCueSelection();
    clearAuditions();
    setPasteTranslationOpen(false);
    setGlossaryOpen(false);
    setGlossaryCount(0);
    setGenerationReview(null);
    previewHandoff.current = null;
    pendingCueRange.current = null;
    previewPosition.current = null;
    resetPlaybackClock(playbackSource);
    setLocalSource(null);
    setPreviewChoice(undefined);
    setAudioOnlyPreview(false);
    setSidebarView('controls');
    setPaneChoice(undefined);
    requestAnimationFrame(() => switchProjectToggle.current?.focus());
  };
  return (
    <SecondarySidebar
      title={t('dubWorkspace.title')}
      icon={FilmIcon}
      size="wide"
      variant="controls"
      headless
      view={sidebarView}
      collapsed={landing ? launchControlsCollapsed : sidebarCollapsed}
      library={(active) => <DubProjects active={active} onOpened={projectOpened} />}
      libraryLabel={t('projects.title')}
      // The guide's header runs to the pane's edges, level with the headers beside it.
      className="flex flex-col gap-2 [&>nav:first-child]:-mx-3.5 [&>nav:first-child]:-mt-3.5"
    >
      {hasMonitor && workflow}
      <DubInspector
        label={t('dub.project_setup')}
        panes={[
          ...(landing
            ? []
            : [
                {
                  id: 'source' as const,
                  icon: FilmIcon,
                  label: t('dub.guide_short_source'),
                  title: t('dub.flow_material_ready'),
                  content: sourcePanel,
                },
              ]),
          {
            id: 'text',
            icon: LanguagesIcon,
            label: t('dub.guide_short_text'),
            title: t('dub.target_language'),
            content: (
              <div ref={languageGuide}>
                <DubTranslationPanel
                  session={session}
                  locked={locked}
                  provider={provider}
                  argos={{
                    error: argosPacks.isError ? argosPacks.error : null,
                    missing: missingArgosPacks,
                    installing: installingArgosPacks,
                    retry: () =>
                      void queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] }),
                    install: () => void installArgosLanguagePacks(),
                  }}
                />
              </div>
            ),
          },
          ...(speakers
            ? [
                {
                  id: 'cast' as const,
                  icon: UsersIcon,
                  label: t('dub.cast'),
                  title: t('dub.cast'),
                  badge: speakers,
                  content: (
                    <div ref={voiceGuide}>
                      <CastingBoard
                        segments={session.segments}
                        profiles={profiles.data || []}
                        disabled={locked}
                        onAssign={assignDubSpeakerProfile}
                      />
                    </div>
                  ),
                },
              ]
            : []),
          // A merged script keeps its own block timing, so the Timing pane steps aside.
          ...(session.narration?.enabled
            ? []
            : [
                {
                  id: 'timing' as const,
                  icon: Clock3Icon,
                  label: t('dub.timing_label'),
                  title: t('dub.timing_label'),
                  content: <DubTimingPanel session={session} locked={locked} />,
                },
              ]),
          {
            id: 'controls',
            icon: SlidersHorizontalIcon,
            label: t('dub.guide_short_voice'),
            title: t('clone.production_overrides'),
            content: <DubVoiceControls session={session} locked={locked} />,
          },
          // With a preview, export opens from its Export button; without one it needs a pane.
          ...(hasMonitor
            ? []
            : [
                {
                  id: 'export' as const,
                  icon: DownloadIcon,
                  label: t('dub.guide_short_export'),
                  title: t('exportModal.export_options'),
                  content: (
                    <DubExportContent
                      session={session}
                      code={code}
                      audioReady={guide.audioReady}
                      hasMonitor={hasMonitor}
                      locked={locked}
                      completedAudioUrl={completedAudioUrl}
                      job={job}
                      completePublication={completePublication}
                      completeRevision={completeRevision}
                      previewMix={previewMix}
                      audioOnlyPreview={audioOnlyPreview}
                      setAudioOnlyPreview={setAudioOnlyPreview}
                      capturePreviewPosition={capturePreviewPosition}
                      exportGuide={exportGuide}
                    />
                  ),
                },
              ]),
        ]}
      />
      {actionsInSetup && (
        // In the sidebar the actions are a column of full-width buttons, not a
        // right-aligned footer row that wraps into odd, centered widths.
        <div
          data-slot="dub-setup-actions"
          className="[&_[data-slot=disabled-reason]>button]:flex-1 [&_[data-slot=translate-with-agent]]:flex-1 [&_footer]:flex-col [&_footer]:items-stretch [&_footer]:px-0 [&_footer>*]:w-full"
        >
          {actions}
        </div>
      )}
      {projectsBelow && (
        <section
          data-slot="dub-projects-below"
          aria-label={t('projects.title')}
          className="-mx-3.5 -mb-3.5 mt-2 flex min-h-[18rem] flex-1 flex-col border-t border-border/60"
        >
          <h3 className="px-3.5 pt-3 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
            {t('projects.title')}
          </h3>
          <DubProjects active={sidebarView === 'controls'} onOpened={projectOpened} />
        </section>
      )}
    </SecondarySidebar>
  );
}
