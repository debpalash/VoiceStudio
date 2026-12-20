import { DesignControls } from './design-controls';
import { DesignVoicePicker } from './design-voice-picker';
import { VoicesSidebar } from '@/features/clone/voices-sidebar';
import { WandSparklesIcon } from 'lucide-react';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { DemoPresets } from './demo-presets';
import { setCloneSetting } from '@/lib/store/clone-settings';
import {
  PersonalityPresets,
  STARTING_POINT_CHIP,
  presetIcon,
  sameRecipe,
} from './personality-presets';
import { EditProfile } from '@/features/clone/edit-profile';
import { WorkspacePane } from '@/components/workspace-pane';
import { TakeDetails } from '@/features/clone/take-details';
import { openTake, useSelectedTake } from '@/lib/store/takes';
import {
  DESIGN_DRAFT_EVENT,
  STORAGE,
  applyDescription,
  designInstruct,
  designProfileForm,
  designRecipe,
  designRequestSeed,
  linkedDesignProfile,
  readDraft,
  replaceRecipe,
  restoreDesignProfile,
  type DesignDraft,
} from './design-draft';
import { useDescription } from './use-description';
import { useFollowLatestTake } from './use-follow-latest-take';
import { useProfiles } from '@/hooks/use-profiles';
import { useEngines } from '@/hooks/use-engines';
import { apiJson, describeError } from '@/lib/api/client';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { DesignComposer } from './design-composer';
import { HistoryIcon, LightbulbIcon, PanelRightOpenIcon, PencilIcon } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useHistory } from '@/hooks/use-history';
import { DesignDisclosure } from './design-section';
import { plainLabel } from './detail-labels';
import { useGenerateClone } from '@/hooks/use-generate';
import { SynthesisDock } from '@/components/synthesis-dock';
import { OutputPanel } from '@/features/clone/output-panel';
import { queryKeys } from '@/lib/query';
import { cloneSettingsStore } from '@/lib/store/clone-settings';
import type { Profile } from '@/lib/api/types';
import { PRESETS } from '@shared/utils/constants';
import { mergeDescribedAttrs } from '@shared/utils/voiceInstruct';
export function DesignPage() {
  const { t } = useTranslation();
  const selectedTake = useSelectedTake();
  useFollowLatestTake();
  const history = useHistory();
  const [draft, setDraft] = useState(readDraft);
  const [name, setName] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const scriptRef = useRef<HTMLTextAreaElement>(null);
  function closeStartingPoints() {
    setStartingOpen(false);
    scriptRef.current?.focus();
  }
  const [startingOpen, setStartingOpen] = useState(false);
  // Results are keyed by the text they were computed for; if the text has since
  // moved on (typed over, or swapped out elsewhere) the result is stale: ignore it.
  const mapper = useDescription((mapped, described) => {
    setDraft((current) => {
      if (current.description.trim() !== described) return current;
      return applyDescription(current, mapped, described);
    });
  });
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const generation = useGenerateClone();
  const activeEngine = useEngines().activeTts;
  const freeform = generation.instructVocabulary === 'freeform';
  const client = useQueryClient();
  const profiles = useProfiles();
  // The saved voice this draft still is; any edit turns it into a new design.
  const activeProfile = linkedDesignProfile(draft, profiles.data);
  // Re-rendering a saved sample is cloning, which any ready engine can do.
  const designBlocker = generation.designBlockerFor(activeProfile);
  const editingProfile = profiles.data?.find((profile) => profile.id === editingId);
  useEffect(() => {
    const restore = (event: Event) => {
      setDraft((event as CustomEvent<DesignDraft>).detail ?? readDraft());
    };
    window.addEventListener(DESIGN_DRAFT_EVENT, restore);
    return () => window.removeEventListener(DESIGN_DRAFT_EVENT, restore);
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => {
      try {
        localStorage.setItem(STORAGE, JSON.stringify(draft));
      } catch {
        /* Keep the in-memory draft. */
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [draft]);
  const save = async () => {
    if (!name.trim() || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      const body = designProfileForm(draft, {
        name,
        language: cloneSettingsStore.state.language,
        engineId: activeEngine?.id,
      });
      const created = await apiJson<Profile>('/profiles', {
        method: 'POST',
        body,
      });
      await client.invalidateQueries({ queryKey: queryKeys.profiles });
      setDraft((current) => ({ ...current, profileId: created.id }));
      setCloneSetting('language', created.language || 'Auto');
      setName('');
      toast.success(t('clone.saved_profile'));
    } catch (error) {
      setSaveError(describeError(error));
    } finally {
      setSaving(false);
    }
  };
  const latestDesignTake = history.data?.find((item) => item.mode === 'design') ?? null;
  // Below this width the takes pane overlays the script as a drawer instead of
  // squeezing it into a narrow column.
  const drawer =
    '@max-[76rem]:absolute @max-[76rem]:inset-y-0 @max-[76rem]:right-0 @max-[76rem]:z-30 @max-[76rem]:bg-background @max-[76rem]:shadow-2xl';
  const paneOpen = Boolean(editingProfile || selectedTake?.mode === 'design');
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('designWorkspace.title')}</h1>
      </WorkspaceHeader>
      <div className="relative flex min-h-0 flex-1 @max-[40rem]:flex-col">
        <SecondarySidebar
          title={t('nav.voice')}
          icon={WandSparklesIcon}
          size="wide"
          variant="controls"
          library={<VoicesSidebar />}
          libraryLabel={t('clone.savedTab')}
          tabsInHeader
        >
          <DesignControls
            draft={draft}
            setDraft={setDraft}
            mapper={mapper}
            freeform={freeform}
            isGenerating={generation.isGenerating}
            name={name}
            setName={setName}
            saving={saving}
            save={save}
            saveError={saveError}
          />
        </SecondarySidebar>
        <section className="flex min-w-0 flex-1 flex-col">
          <div className="mx-auto flex min-h-0 w-full max-w-4xl flex-1 flex-col studio-scrollbar gap-3 overflow-y-auto px-3 pt-4 pb-4 @lg:px-6">
            <div className="flex min-w-0 shrink-0 items-center justify-between gap-2">
              <DesignVoicePicker
                designProfiles={profiles.data?.filter((profile) => profile.kind === 'design') ?? []}
                activeProfile={activeProfile}
                isGenerating={generation.isGenerating}
                designBlocker={generation.designBlocker}
                engineName={activeEngine?.display_name ?? ''}
                onEdit={setEditingId}
                onSelect={(profile) => {
                  mapper.cancel();
                  const restored = restoreDesignProfile(profile, draft.seed);
                  setDraft((current) =>
                    replaceRecipe(current, {
                      attrs: restored.attrs,
                      seed: restored.seed,
                      profileId: restored.profileId,
                      description: restored.description,
                      picks: restored.picks,
                      mapped: restored.mapped,
                    }),
                  );
                  setCloneSetting('language', restored.language);
                }}
              />
              {!paneOpen && latestDesignTake && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="shrink-0 text-muted-foreground hover:text-foreground"
                  title={t('designWorkspace.takes_show')}
                  onClick={() => openTake(latestDesignTake)}
                >
                  <PanelRightOpenIcon />
                  <span className="@max-[48rem]:sr-only">{t('clone.history_title')}</span>
                </Button>
              )}
            </div>
            <DesignDisclosure
              className="shrink-0 border-0 bg-transparent px-1 py-0 shadow-none"
              icon={LightbulbIcon}
              title={t('clone.starting_points')}
              open={startingOpen}
              onToggle={setStartingOpen}
            >
              <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] gap-1.5">
                <PersonalityPresets
                  disabled={generation.isGenerating}
                  attrs={draft.attrs}
                  onSelect={(attrs) => {
                    closeStartingPoints();
                    mapper.cancel();
                    setDraft((current) =>
                      replaceRecipe(current, { attrs: mergeDescribedAttrs(attrs) }),
                    );
                  }}
                />
                {PRESETS.map((preset) => {
                  const Icon = presetIcon(preset.id);
                  const recipe = mergeDescribedAttrs(preset.attrs);
                  const active = sameRecipe(draft.attrs, recipe);
                  const label = plainLabel(t('clone.preset_' + preset.id));
                  return (
                    <Button
                      key={preset.id}
                      type="button"
                      size="sm"
                      variant="ghost"
                      className={STARTING_POINT_CHIP}
                      title={label}
                      aria-pressed={active}
                      disabled={generation.isGenerating}
                      onClick={() => {
                        closeStartingPoints();
                        mapper.cancel();
                        setDraft((current) => replaceRecipe(current, { attrs: recipe }));
                      }}
                    >
                      <Icon aria-hidden="true" />
                      <span>{label}</span>
                    </Button>
                  );
                })}
              </div>
            </DesignDisclosure>
            <div
              data-slot="design-script"
              className="flex min-h-52 flex-[1_0_auto] flex-col rounded-2xl border border-border/60 bg-card/45 p-3 focus-within:border-ring/60 @lg:p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-1">
                <label
                  htmlFor="design-script"
                  className="px-1 text-sm font-medium text-muted-foreground"
                >
                  {t('clone.text_label')}
                </label>
                <DemoPresets
                  disabled={generation.isGenerating}
                  onUse={(preset) => {
                    mapper.cancel();
                    setDraft((current) =>
                      replaceRecipe(current, {
                        text: preset.script || current.text,
                        attrs: mergeDescribedAttrs(preset.attrs),
                      }),
                    );
                    setCloneSetting('language', preset.language || 'Auto');
                  }}
                />
              </div>
              <textarea
                dir="auto"
                ref={scriptRef}
                id="design-script"
                className="mt-1 min-h-32 flex-1 resize-none rounded-lg bg-transparent px-1 py-2 text-lg leading-8 outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                value={draft.text}
                placeholder={t('clone.prompt_placeholder')}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    text: event.target.value,
                  }))
                }
              />
              <span className="border-t border-border/50 pt-2 text-end text-xs tabular-nums text-muted-foreground">
                {t('clone.characters', { count: draft.text.length })}
              </span>
            </div>
          </div>
          <SynthesisDock output={<OutputPanel />}>
            <DesignComposer
              generation={generation}
              blocker={designBlocker}
              // Free-form engines take the description itself, so a mapping still
              // in flight does not hold them back.
              ready={Boolean(draft.text.trim()) && (freeform || !mapper.pending)}
              engineName={activeEngine?.display_name ?? ''}
              text={draft.text}
              onSynthesize={() =>
                void generation.generateDesign({
                  text: draft.text,
                  instruct: designInstruct(draft, generation.instructVocabulary),
                  recipe: designRecipe(draft),
                  seed: designRequestSeed(draft, activeProfile),
                  profileId: activeProfile?.id ?? null,
                })
              }
            />
          </SynthesisDock>
        </section>
        {paneOpen && (
          // Drawer mode: a click beside the pane closes it, as with any overlay.
          <button
            type="button"
            tabIndex={-1}
            aria-hidden="true"
            className="absolute inset-0 z-20 hidden bg-background/45 @max-[76rem]:block"
            onClick={() => (editingProfile ? setEditingId(null) : openTake(null))}
          />
        )}
        {editingProfile && (
          <WorkspacePane
            className={drawer}
            layout="editor"
            title={t('paneActions.edit')}
            icon={PencilIcon}
            onClose={() => setEditingId(null)}
          >
            <EditProfile
              key={editingProfile.id}
              profile={editingProfile}
              onDone={() => setEditingId(null)}
            />
          </WorkspacePane>
        )}
        {!editingProfile && selectedTake?.mode === 'design' && (
          <WorkspacePane
            className={drawer}
            title={t('clone.history_title')}
            icon={HistoryIcon}
            onClose={() => openTake(null)}
          >
            <TakeDetails item={selectedTake} />
          </WorkspacePane>
        )}
      </div>
    </div>
  );
}
