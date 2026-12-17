import { ConnectMenu } from '@/components/app-shell/connect-menu';
import { SupportShortcut } from '@/components/app-shell/support-shortcut';
import { EditProfile } from './edit-profile';
import { ProfileAvatar } from '@/components/profile-avatar';
import { VoiceSetup } from './voice-setup';
import { useReferenceTranscript } from '@/hooks/use-reference-transcript';
import { syncCaramelSample } from '@/lib/store/caramel-sample';
import { isPresetOnly } from '@/hooks/use-tts-readiness';
import { useEngines } from '@/hooks/use-engines';
import { engineTrimsReference } from '@/lib/reference-usage';
import { setWorkspace, useWorkspace } from '@/lib/store/workspace';
import { openTake, useSelectedTake } from '@/lib/store/takes';
import { TakeDetails } from './take-details';
import { useEffect, useRef, useState } from 'react';
import { usePageTitleInset } from '@/hooks/use-traffic-light-inset';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from '@tanstack/react-router';
import {
  AudioLinesIcon,
  CaptionsIcon,
  ChevronDownIcon,
  HistoryIcon,
  PencilIcon,
  SearchIcon,
} from 'lucide-react';
import { isMac } from '@/components/bridge';
import { cn } from '@/lib/utils';
import { Button, buttonVariants } from '@/components/ui/button';
import { WorkspacePane } from '@/components/workspace-pane';
import { useProfiles } from '@/hooks/use-profiles';
import { setCloneSetting, useCloneSetting } from '@/lib/store/clone-settings';
import { useReference } from '@/lib/store/reference';
import { EngineSetupNotice, useEngineSetup } from '@/components/engine-notice';
import { useGenerateClone } from '@/hooks/use-generate';
import { ActionBar } from './action-bar';
import { OutputPanel } from './output-panel';
import { ReferencePanel, SaveProfileForm } from './reference-panel';
import { ScriptPanel } from './script-panel';
import { DEMO_PROFILE_ID, useCloneDemo } from '@/hooks/use-clone-demo';
import { runRendererTask } from '@/lib/global-error-recovery';
import { SynthesisDock } from '@/components/synthesis-dock';
import { isSynthesizeShortcut } from './synthesize-shortcut';

const DEMO_PROMPTED_KEY = 'omnivoice.demoClonePrompted';

export function ClonePage() {
  const { t } = useTranslation();
  const titleInset = usePageTitleInset();
  const navigate = useNavigate();
  const selectedTake = useSelectedTake();
  const { generate, isGenerating } = useGenerateClone();
  const demo = useCloneDemo();
  // One setup for the notice and the composer: choosing a voice swaps one for
  // the other, and a download must keep its progress and Cancel across that.
  const setup = useEngineSetup('clone');
  const { panel, editingProfileId, libraryTab } = useWorkspace();
  const setPanel = (panel: 'voice' | null) => setWorkspace({ panel });
  const setLibraryTab = (libraryTab: 'voices' | 'takes') => setWorkspace({ libraryTab });
  useEffect(() => {
    if (selectedTake) setWorkspace({ panel: null });
  }, [selectedTake]);

  const profiles = useProfiles();
  const editingProfile = profiles.data?.find((profile) => profile.id === editingProfileId);
  const selectedId = useCloneSetting('selectedProfileId');
  const text = useCloneSetting('text');
  const reference = useReference();
  const { activeTts } = useEngines();
  const presetOnly = isPresetOnly(activeTts);
  // Also handle an engine restored on startup or selected by a remote client.
  useEffect(() => {
    if (activeTts?.id) syncCaramelSample(activeTts.id);
  }, [activeTts?.id]);
  const transcription = useReferenceTranscript(presetOnly || selectedId ? null : reference.file, {
    skip: engineTrimsReference(activeTts, reference.durationSeconds),
  });
  const selectedVoice = profiles.data?.find(
    (profile) => profile.id === selectedId && profile.kind === 'clone' && profile.ref_audio_path,
  );
  const hasVoice = selectedId ? Boolean(selectedVoice) : Boolean(reference.file?.size);
  const [changingVoice, setChangingVoice] = useState(false);
  const [showDemoCoachmark, setShowDemoCoachmark] = useState(false);
  const [skippedFile, setSkippedFile] = useState<File | null>(null);
  const savingUpload =
    !presetOnly &&
    !selectedId &&
    Boolean(reference.file) &&
    reference.file !== skippedFile &&
    !changingVoice;
  const choosingVoice = !presetOnly && (!hasVoice || changingVoice);

  useEffect(() => {
    if (presetOnly || selectedId !== DEMO_PROFILE_ID) {
      setShowDemoCoachmark(false);
      return;
    }
    if (text || demoWasPrompted()) return;
    setCloneSetting('text', t('demo.clone_prompt'));
    setShowDemoCoachmark(true);
    try {
      localStorage.setItem(DEMO_PROMPTED_KEY, '1');
    } catch {
      // The current session still receives guidance when storage is unavailable.
    }
  }, [presetOnly, selectedId, t, text]);
  const previousVoice = useRef({
    id: selectedId,
    file: reference.file,
    ready: hasVoice,
  });
  const focusScript = () =>
    requestAnimationFrame(() =>
      document.querySelector<HTMLTextAreaElement>('[data-clone-script]')?.focus(),
    );
  const finishChoice = () => {
    setChangingVoice(false);
    setWorkspace({ panel: null });
    focusScript();
  };
  useEffect(() => {
    const previous = previousVoice.current;
    if (
      hasVoice &&
      (!previous.ready || previous.id !== selectedId || previous.file !== reference.file)
    ) {
      setChangingVoice(false);
      setWorkspace({ panel: null });
      if (selectedId) focusScript();
    }
    previousVoice.current = {
      id: selectedId,
      file: reference.file,
      ready: hasVoice,
    };
  }, [hasVoice, selectedId, reference.file]);
  const wasGenerating = useRef(false);
  if (isGenerating) wasGenerating.current = true;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.key === 'Escape' &&
        !event.defaultPrevented &&
        !(event.target instanceof HTMLElement && event.target.closest('[role=dialog], [role=menu]'))
      ) {
        openTake(null);
        setWorkspace({ panel: null, editingProfileId: null });
        return;
      }
      if (!isSynthesizeShortcut(event)) return;
      if (demo || event.defaultPrevented) return;
      if (event.target instanceof HTMLElement && event.target.closest('[role="dialog"], aside'))
        return;
      event.preventDefault();
      void generate();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [demo, generate, panel]);

  return (
    <div
      data-choosing-saved-voice={(choosingVoice && libraryTab === 'voices') || undefined}
      className="flex h-full min-h-0 overflow-hidden"
    >
      <div className="flex min-w-0 flex-1 rtl:flex-row-reverse">
        <section className="flex min-w-0 flex-1 flex-col">
          <header
            {...titleInset}
            className={cn(
              // A container: in a narrow pane the actions drop to icons so the title stays.
              '@container/clone-header workspace-titlebar flex shrink-0 items-center justify-between gap-3 px-5',
              !editingProfile &&
                !selectedTake &&
                (!panel || choosingVoice) &&
                !isMac() &&
                'native-controls-right',
            )}
          >
            <div className="flex min-w-0 items-center gap-2">
              <h1 className="truncate text-sm font-medium">{t('clone.title')}</h1>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <ConnectMenu labelClassName="@max-lg/clone-header:sr-only" />
              <SupportShortcut labelClassName="@max-lg/clone-header:sr-only" />
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={t('preferences.search')}
                title="Ctrl/Cmd + K"
                onClick={() => window.dispatchEvent(new Event('voicestudio:commands'))}
              >
                <SearchIcon />
              </Button>
              <Link
                to="/dub"
                title={t('dub.import_srt')}
                className={buttonVariants({ variant: 'ghost', size: 'sm' })}
              >
                <CaptionsIcon data-icon="inline-start" />
                <span className="@max-lg/clone-header:sr-only">{t('dub.import_srt')}</span>
              </Link>
              <Button
                variant="ghost"
                size="sm"
                title={t('clone.history_title')}
                onClick={() => {
                  setLibraryTab('takes');
                  setWorkspace({ libraryOpen: true });
                }}
              >
                <HistoryIcon data-icon="inline-start" />
                <span className="@max-lg/clone-header:sr-only">{t('clone.history_title')}</span>
              </Button>
            </div>
          </header>
          <div className="mx-auto flex min-h-0 w-full max-w-4xl flex-1 flex-col gap-5 overflow-y-auto px-6 pt-6 pb-4">
            {/* With the composer on screen, its primary action is the setup instead. */}
            {(choosingVoice || savingUpload || demo) && !isGenerating && (
              <EngineSetupNotice setup={setup} />
            )}
            {choosingVoice ? (
              <VoiceSetup
                onChosen={finishChoice}
                onBack={
                  hasVoice
                    ? finishChoice
                    : () => runRendererTask('Leave voice selection', () => navigate({ to: '/' }))
                }
              />
            ) : savingUpload && reference.file ? (
              <div className="w-full space-y-5">
                <SaveProfileForm
                  key={reference.file.name + reference.file.lastModified}
                  file={reference.file}
                  transcribing={transcription.state === 'busy'}
                  onDone={() => {
                    setSkippedFile(reference.file);
                    finishChoice();
                  }}
                />
                <ReferencePanel hideSave transcription={transcription} />
              </div>
            ) : (
              <>
                {!presetOnly && (
                  <div className="flex items-center justify-between gap-3">
                    <Button
                      variant="ghost"
                      aria-description={t('cloneFlow.change_voice')}
                      className="h-12 min-w-0 justify-start gap-2.5 px-0 hover:bg-transparent"
                      onClick={() => {
                        openTake(null);
                        setChangingVoice(true);
                        setPanel(null);
                      }}
                    >
                      <ProfileAvatar
                        name={selectedVoice?.name ?? ''}
                        imageUrl={selectedVoice?.image_url}
                      />
                      <span className="shrink-0 font-normal text-muted-foreground">
                        {t('clone.voice_kicker')} <span aria-hidden="true">·</span>
                      </span>
                      <span className="max-w-60 truncate font-semibold">
                        {selectedVoice?.name ?? t('cloneFlow.voice_sample')}
                      </span>
                      <ChevronDownIcon className="text-muted-foreground" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="font-normal text-muted-foreground hover:text-foreground"
                      aria-expanded={panel === 'voice'}
                      onClick={() => {
                        openTake(null);
                        setWorkspace({ editingProfileId: null });
                        setPanel(panel === 'voice' ? null : 'voice');
                      }}
                    >
                      <AudioLinesIcon />
                      {t('cloneFlow.voice_sample')}
                    </Button>
                  </div>
                )}
                <ScriptPanel
                  voiceName={presetOnly ? undefined : selectedVoice?.name}
                  coachmark={showDemoCoachmark ? t('demo.clone_coachmark') : undefined}
                  onUserEdit={() => setShowDemoCoachmark(false)}
                />
              </>
            )}
          </div>
          {((!choosingVoice && !savingUpload) || isGenerating) && (
            <SynthesisDock output={<OutputPanel />}>
              <ActionBar setup={setup} />
            </SynthesisDock>
          )}
        </section>
        {editingProfile && (
          <WorkspacePane
            layout="editor"
            title={t('paneActions.edit')}
            icon={PencilIcon}
            onClose={() => setWorkspace({ editingProfileId: null })}
          >
            <EditProfile
              key={editingProfile.id}
              profile={editingProfile}
              onDone={() => setWorkspace({ editingProfileId: null })}
            />
          </WorkspacePane>
        )}
        {!editingProfile && selectedTake && (
          <WorkspacePane
            title={t('clone.history_title')}
            icon={HistoryIcon}
            onClose={() => openTake(null)}
          >
            <TakeDetails item={selectedTake} />
          </WorkspacePane>
        )}
        {!presetOnly && !editingProfile && panel && !choosingVoice && !savingUpload && (
          <WorkspacePane
            collapsible
            title={t('cloneFlow.voice_sample')}
            icon={AudioLinesIcon}
            onClose={() => setPanel(null)}
          >
            <ReferencePanel transcription={transcription} />
          </WorkspacePane>
        )}
      </div>
      <div className="sr-only" role="status" aria-live="polite">
        {isGenerating
          ? t('clone.generating_status')
          : wasGenerating.current
            ? t('clone.generating_done_status')
            : null}
      </div>
    </div>
  );
}

function demoWasPrompted(): boolean {
  try {
    return localStorage.getItem(DEMO_PROMPTED_KEY) === '1';
  } catch {
    return false;
  }
}
