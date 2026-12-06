import { type Dispatch, type ReactNode, type RefObject, type SetStateAction } from 'react';
import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { Profile } from '@/lib/api/types';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { DubSession } from './dub-session';
import type { ArgosPackStatus } from './argos-packs';
import { type DubGuideStep } from './dub-project-guide';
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
import { assignDubSpeakerProfile, mergeDubSpeakers } from './dub-session';

export interface DubSetupSidebarProps {
  actions: ReactNode;
  actionsInSetup: boolean;
  argosPacks: UseQueryResult<ArgosPackStatus, Error>;
  audioOnlyPreview: boolean;
  busy: boolean;
  capturePreviewPosition: (stopAudition?: boolean) => void;
  code: string | undefined;
  completePublication: string | undefined;
  completeRevision: string;
  completedAudioUrl: string;
  /** Inside the Dubbing dock: the panel sizes the sidebar. */
  docked?: boolean;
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
  previewMix: string;
  profiles: UseQueryResult<Profile[]>;
  provider: TranslationEngine | undefined;
  queryClient: QueryClient;
  /** The merge-into-sentences switch, shown under the language. */
  script: ReactNode;
  session: DubSession;
  setAudioOnlyPreview: Dispatch<SetStateAction<boolean>>;
  sidebarCollapsed: boolean;
  source: string;
  sourcePanel: ReactNode;
  voiceGuide: RefObject<HTMLDivElement | null>;
  workflow: ReactNode;
}

export function DubSetupSidebar({
  actions,
  actionsInSetup,
  argosPacks,
  audioOnlyPreview,
  busy,
  capturePreviewPosition,
  code,
  completePublication,
  completeRevision,
  completedAudioUrl,
  docked = false,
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
  previewMix,
  profiles,
  provider,
  queryClient,
  script,
  session,
  setAudioOnlyPreview,
  sidebarCollapsed,
  sourcePanel,
  voiceGuide,
  workflow,
}: DubSetupSidebarProps) {
  const { t } = useTranslation();
  const locked = busy || Boolean(session.recovery);
  const speakers = castSpeakers(session.segments).length;
  useInspectorFollowsGuide(guide.nextStep, guide.running);
  return (
    <SecondarySidebar
      title={t('dubWorkspace.title')}
      icon={FilmIcon}
      size="wide"
      variant="controls"
      headless
      docked={docked}
      collapsed={landing ? launchControlsCollapsed : sidebarCollapsed}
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
                  title: t('dub.guide_short_source'),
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
                {script}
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
                        jobId={session.jobId}
                        onMerge={mergeDubSpeakers}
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
          className="[&_[data-slot=disabled-reason]>button]:flex-1 [&_footer]:flex-col [&_footer]:items-stretch [&_footer]:px-0 [&_footer>*]:w-full"
        >
          {actions}
        </div>
      )}
    </SecondarySidebar>
  );
}
