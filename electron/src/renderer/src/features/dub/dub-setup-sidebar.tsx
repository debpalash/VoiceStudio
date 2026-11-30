import type { Dispatch, ReactNode, RefObject, SetStateAction } from 'react';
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
import { setDubFitOptions, setDubProduction } from './dub-session';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import { useTranslation } from 'react-i18next';
import { ChevronDownIcon, Clock3Icon, FilmIcon, SlidersHorizontalIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { resetPlaybackClock } from '@/lib/audio/playback-clock';
import { assignDubSpeakerProfile } from './dub-session';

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
  narrationDisclosure: { keepOpen: boolean; setKeepOpen: (open: boolean) => void };
  pendingCueRange: RefObject<{ cueId: string; track: string; seekId: number } | null>;
  playbackSource: string;
  previewHandoff: RefObject<{ time: number; play: boolean; seekId: number } | null>;
  previewMix: string;
  previewPosition: RefObject<{ source: string; url: string; time: number; play: boolean } | null>;
  profiles: UseQueryResult<Profile[]>;
  projectSetupToggle: RefObject<HTMLButtonElement | null>;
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
  setLaunchControlsCollapsed: Dispatch<SetStateAction<boolean>>;
  setLocalSource: Dispatch<
    SetStateAction<{ name: string; size: number; url?: string | undefined } | null>
  >;
  setPaneChoice: Dispatch<SetStateAction<{ jobId: string | null; collapsed: boolean } | undefined>>;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  setPreviewChoice: Dispatch<SetStateAction<{ job: string | null; track: string } | undefined>>;
  setSidebarCollapsed: (collapsed: boolean) => void;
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
  narrationDisclosure,
  pendingCueRange,
  playbackSource,
  previewHandoff,
  previewMix,
  previewPosition,
  profiles,
  projectSetupToggle,
  provider,
  queryClient,
  sampleDownloadAbort,
  selectedTranslationAgent,
  session,
  setAudioOnlyPreview,
  setGenerationReview,
  setGlossaryCount,
  setGlossaryOpen,
  setLaunchControlsCollapsed,
  setLocalSource,
  setPaneChoice,
  setPasteTranslationOpen,
  setPreviewChoice,
  setSidebarCollapsed,
  setSidebarView,
  sidebarCollapsed,
  sidebarView,
  sourcePanel,
  switchProjectToggle,
  voiceGuide,
  workflow,
}: DubSetupSidebarProps) {
  const { t } = useTranslation();
  return (
    <SecondarySidebar
      title={t('dubWorkspace.title')}
      icon={FilmIcon}
      size="wide"
      variant="controls"
      tabsInHeader
      view={sidebarView}
      onViewChange={(view) => {
        setSidebarView(view);
        if (view === 'library' && !landing) setSidebarCollapsed(false);
      }}
      collapsed={landing ? launchControlsCollapsed : sidebarCollapsed}
      onCollapsedChange={
        landing
          ? setLaunchControlsCollapsed
          : (collapsed) => {
              if (collapsed) projectSetupToggle.current?.focus();
              setSidebarCollapsed(collapsed);
            }
      }
      library={(active) => (
        <DubProjects
          active={active}
          onOpened={() => {
            sampleDownloadAbort.current?.abort();
            cancelVerification();
            clearCueSelection();
            clearAuditions();
            setPasteTranslationOpen(false);
            setGlossaryOpen(false);
            setGlossaryCount(0);
            setGenerationReview(null);
            narrationDisclosure.setKeepOpen(false);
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
          }}
        />
      )}
      libraryLabel={t('projects.title')}
      className="flex flex-col gap-2"
    >
      {hasMonitor && workflow}
      {!landing && sourcePanel}
      <div ref={languageGuide}>
        <DubTranslationPanel
          session={session}
          locked={busy || Boolean(session.recovery)}
          provider={provider}
          agentLabel={selectedTranslationAgent?.label}
          agentAvailable={Boolean(selectedTranslationAgent) || llmAgentReady}
          engineQuality={lastEngineQuality.current}
          argos={{
            error: argosPacks.isError ? argosPacks.error : null,
            missing: missingArgosPacks,
            installing: installingArgosPacks,
            retry: () => void queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] }),
            install: () => void installArgosLanguagePacks(),
          }}
        />
      </div>
      <div ref={voiceGuide}>
        <CastingBoard
          segments={session.segments}
          profiles={profiles.data || []}
          disabled={busy || Boolean(session.recovery)}
          onAssign={assignDubSpeakerProfile}
        />
      </div>
      {!session.narration?.enabled && (
        <details className="group studio-panel p-3">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
            <Clock3Icon className="size-4 text-muted-foreground" />
            {t('dub.timing_label')}
            <ChevronDownIcon className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180" />
          </summary>
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap gap-1">
              {(['concise', 'smart_fit', 'stretch_video', 'strict_slot'] as const).map((value) => (
                <Button
                  key={value}
                  size="xs"
                  disabled={busy || Boolean(session.recovery)}
                  aria-pressed={(session.timingStrategy || 'strict_slot') === value}
                  variant={
                    (session.timingStrategy || 'strict_slot') === value ? 'secondary' : 'ghost'
                  }
                  onClick={() => setDubProduction({ timingStrategy: value })}
                >
                  {t('dub.timing_' + (value === 'strict_slot' ? 'lip_sync' : value))}
                </Button>
              ))}
            </div>
            <label className="flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                className="mt-0.5 accent-primary"
                checked={session.autoFitOverflow === true}
                disabled={busy || Boolean(session.recovery)}
                onChange={(event) => setDubProduction({ autoFitOverflow: event.target.checked })}
              />
              <span>
                {t('dub.auto_fit_overflow')}
                <span className="mt-1 block text-muted-foreground">
                  {t('dub.auto_fit_overflow_hint')}
                </span>
              </span>
            </label>
            {['smart_fit', 'stretch_video'].includes(session.timingStrategy || '') && (
              <p className="text-xs text-muted-foreground">{t('exportModal.retime_note')}</p>
            )}
            {session.timingStrategy === 'smart_fit' && (
              <div className="space-y-2">
                <p className="text-xs text-muted-foreground">{t('dub.fit_speed_hint')}</p>
                {(
                  [
                    {
                      key: 'audio_rate_cap',
                      label: 'dub.fit_max_speed',
                      min: 1,
                      max: 2,
                      defaultValue: 1.5,
                    },
                    {
                      key: 'min_audio_rate',
                      label: 'dub.fit_min_speed',
                      min: 0.5,
                      max: 1,
                      defaultValue: 0.85,
                    },
                  ] as const
                ).map((knob) => {
                  const current = session.fitOptions?.[knob.key] ?? knob.defaultValue;
                  return (
                    <label key={knob.key} className="block space-y-1 text-xs">
                      <span className="flex justify-between">
                        <span>{t(knob.label)}</span>
                        <span className="tabular-nums">{current.toFixed(2)}×</span>
                      </span>
                      <input
                        type="range"
                        className="w-full accent-primary"
                        aria-label={t(knob.label)}
                        min={knob.min}
                        max={knob.max}
                        step={0.05}
                        value={current}
                        disabled={busy || Boolean(session.recovery)}
                        onChange={(event) => {
                          const value = Number(event.target.value);
                          setDubFitOptions({
                            [knob.key]: value === knob.defaultValue ? undefined : value,
                          });
                        }}
                      />
                    </label>
                  );
                })}
              </div>
            )}
            <p className="text-xs font-medium text-muted-foreground">{t('dub.voice_match')}</p>
            <p className="text-xs text-muted-foreground">{t('dub.voice_match_title')}</p>
            <div className="flex flex-wrap gap-1">
              {(['per_line', 'consistent'] as const).map((value) => (
                <Button
                  key={value}
                  size="xs"
                  disabled={busy || Boolean(session.recovery)}
                  aria-pressed={(session.voiceMatch || 'per_line') === value}
                  variant={(session.voiceMatch || 'per_line') === value ? 'secondary' : 'ghost'}
                  onClick={() => setDubProduction({ voiceMatch: value })}
                >
                  {t('dub.voice_match_' + value)}
                </Button>
              ))}
            </div>
          </div>
        </details>
      )}
      <details className="group studio-panel p-3">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
          <SlidersHorizontalIcon className="size-4 text-muted-foreground" />
          {t('clone.production_overrides')}
          <ChevronDownIcon className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180" />
        </summary>
        <div className="mt-3 space-y-3">
          {(
            [
              {
                key: 'steps',
                label: 'steps',
                min: 8,
                max: 64,
                step: 1,
                defaultValue: 16,
              },
              {
                key: 'guidance',
                label: 'cfg',
                min: 0,
                max: 4,
                step: 0.1,
                defaultValue: 2,
              },
              {
                key: 'speed',
                label: 'speed',
                min: 0.5,
                max: 2,
                step: 0.05,
                defaultValue: 1,
              },
            ] as const
          ).map((knob) => (
            <label key={knob.key} className="block space-y-2 text-xs">
              <span className="flex justify-between">
                <span>{t('clone.' + knob.label)}</span>
                <span className="tabular-nums">{session[knob.key] ?? knob.defaultValue}</span>
              </span>
              <input
                type="range"
                className="w-full accent-primary"
                aria-label={t('clone.' + knob.label)}
                min={knob.min}
                max={knob.max}
                step={knob.step}
                value={session[knob.key] ?? knob.defaultValue}
                disabled={busy || Boolean(session.recovery)}
                onChange={(event) =>
                  setDubProduction({
                    [knob.key]: Number(event.target.value),
                  })
                }
              />
            </label>
          ))}
          <label className="block space-y-2 text-xs">
            <span>{t('dub.style')}</span>
            <Input
              value={session.instruct || ''}
              placeholder={t('dub.style_placeholder')}
              disabled={busy || Boolean(session.recovery)}
              onChange={(event) => setDubProduction({ instruct: event.target.value })}
            />
          </label>
          <Button
            size="xs"
            variant="ghost"
            disabled={busy || Boolean(session.recovery)}
            onClick={() =>
              setDubProduction({
                steps: undefined,
                guidance: undefined,
                speed: undefined,
                instruct: undefined,
              })
            }
          >
            {t('dub.reset')}
          </Button>
        </div>
      </details>
      {hasMonitor && session.inputType === 'video' && !session.subtitleOnly && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            capturePreviewPosition(true);
            setAudioOnlyPreview(!audioOnlyPreview);
          }}
        >
          {t(audioOnlyPreview ? 'dub.watch_video' : 'dub.audio_only_view')}
        </Button>
      )}
      <div ref={exportGuide}>
        <DubExportPanel
          key={session.jobId || session.inputType}
          session={session}
          disabled={busy || Boolean(session.recovery)}
        />
      </div>
      {code && guide.audioReady && (
        <div className="flex flex-wrap items-center gap-3 px-2">
          <PlayInDockButton
            src={completedAudioUrl}
            source={`dub-${job}-${code}-${completePublication || completeRevision}-${previewMix}`}
            title={`${session.filename || t('dubWorkspace.title')} · ${code.toUpperCase()}`}
            kind="dub"
            showLabel
          />
          {guide.audioReady && (
            <label className="flex items-start gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={session.listenedRequestKeys?.[code] === dubListenedKey(session, code)}
                onChange={(event) => recordDubListened(session, code, event.target.checked)}
              />
              {t('dub.flow_listened')}
            </label>
          )}
        </div>
      )}
      {actionsInSetup && actions}
    </SecondarySidebar>
  );
}
