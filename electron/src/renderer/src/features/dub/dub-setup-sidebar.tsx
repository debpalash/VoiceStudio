import { useId, type Dispatch, type ReactNode, type RefObject, type SetStateAction } from 'react';
import { Switch } from '@/components/ui/switch';
import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { Profile } from '@/lib/api/types';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { DubSegment, DubSession } from './dub-session';
import type { ArgosPackStatus } from './argos-packs';
import { PlayInDockButton } from '@/components/now-playing-dock';
import { dubListenedKey, recordDubListened } from './dub-session';
import { type DubGuideStep } from './dub-project-guide';
import type { DubGenerationOptions } from './dub-generation-request';
import { DubProjects } from './dub-projects';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { DubExportPanel } from './dub-export-panel';
import { DubTranslationPanel } from './dub-translation-panel';
import { CastingBoard } from './casting-board';
import { DubTimingPanel } from './dub-timing-panel';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import { useTranslation } from 'react-i18next';
import {
  Clock3Icon,
  DownloadIcon,
  FilmIcon,
  HeadphonesIcon,
  LanguagesIcon,
  SlidersHorizontalIcon,
  UsersIcon,
} from 'lucide-react';
import { castSpeakers } from '@shared/utils/segments';
import { DubInspector, DubInspectorSection, useInspectorFollowsGuide } from './dub-inspector';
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
  lastEngineQuality: RefObject<'autofit' | 'cinematic' | 'fast'>;
  launchControlsCollapsed: boolean;
  llmAgentReady: boolean;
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
  selectedTranslationAgent: RepairAgentInfo | undefined;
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
  lastEngineQuality,
  launchControlsCollapsed,
  llmAgentReady,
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
  selectedTranslationAgent,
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
  const audioOnlyId = useId();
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
                  agentLabel={selectedTranslationAgent?.label}
                  agentAvailable={Boolean(selectedTranslationAgent) || llmAgentReady}
                  engineQuality={lastEngineQuality.current}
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
          {
            id: 'export',
            icon: DownloadIcon,
            label: t('dub.guide_short_export'),
            title: t('exportModal.export_options'),
            content: (
              <>
                {((code && guide.audioReady) ||
                  (hasMonitor && session.inputType === 'video' && !session.subtitleOnly)) && (
                  <DubInspectorSection title={t('dub.guide_short_audio')}>
                    {code && guide.audioReady && (
                      <div className="flex flex-wrap items-center gap-2">
                        <PlayInDockButton
                          src={completedAudioUrl}
                          source={`dub-${job}-${code}-${completePublication || completeRevision}-${previewMix}`}
                          title={`${session.filename || t('dubWorkspace.title')} · ${code.toUpperCase()}`}
                          kind="dub"
                          showLabel
                        />
                      </div>
                    )}
                    {hasMonitor && session.inputType === 'video' && !session.subtitleOnly && (
                      // A labelled switch row, like the export toggles: a lone icon read as noise.
                      <div className="flex items-center gap-2 text-xs">
                        <HeadphonesIcon
                          aria-hidden="true"
                          className="size-3.5 shrink-0 text-muted-foreground"
                        />
                        <span id={audioOnlyId} className="min-w-0 truncate font-medium">
                          {t('dub.audio_only_view')}
                        </span>
                        <Switch
                          size="sm"
                          className="ml-auto"
                          aria-labelledby={audioOnlyId}
                          checked={audioOnlyPreview}
                          onCheckedChange={(checked) => {
                            capturePreviewPosition(true);
                            setAudioOnlyPreview(checked);
                          }}
                        />
                      </div>
                    )}
                    {code && guide.audioReady && (
                      <label className="flex items-center gap-2 text-xs text-muted-foreground">
                        <input
                          type="checkbox"
                          checked={
                            session.listenedRequestKeys?.[code] === dubListenedKey(session, code)
                          }
                          onChange={(event) =>
                            recordDubListened(session, code, event.target.checked)
                          }
                        />
                        {t('dub.flow_listened')}
                      </label>
                    )}
                  </DubInspectorSection>
                )}
                <div ref={exportGuide}>
                  <DubExportPanel
                    key={session.jobId || session.inputType}
                    session={session}
                    disabled={locked}
                  />
                </div>
              </>
            ),
          },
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
