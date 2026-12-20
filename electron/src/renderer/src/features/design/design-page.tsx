import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { VoicesSidebar } from '@/features/clone/voices-sidebar';
import { WandSparklesIcon } from 'lucide-react';
import { SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { ProfileAvatar } from '@/components/profile-avatar';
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
  canResetToDescription,
  designInstruct,
  designProfileForm,
  designRecipe,
  designRequestSeed,
  editVoice,
  linkedDesignProfile,
  pickDetail,
  readDraft,
  replaceRecipe,
  restoreDesignProfile,
  type DesignDraft,
} from './design-draft';
import { useDescription } from './use-description';
import { useFollowLatestTake } from './use-follow-latest-take';
import { useProfiles } from '@/hooks/use-profiles';
import { useEngines } from '@/hooks/use-engines';
import { Spinner } from '@/components/ui/spinner';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { apiJson, describeError, profileAudioUrl } from '@/lib/api/client';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { DesignComposer } from './design-composer';
import {
  MarsIcon,
  VenusIcon,
  ChevronDownIcon,
  HistoryIcon,
  LightbulbIcon,
  PanelRightOpenIcon,
  PencilIcon,
  SaveIcon,
  ShuffleIcon,
  SlidersHorizontalIcon,
  SparklesIcon,
  RotateCcwIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useHistory } from '@/hooks/use-history';
import { DesignDisclosure, DesignHeading } from './design-section';
import { detailLabel, plainLabel } from './detail-labels';
import { useGenerateClone } from '@/hooks/use-generate';
import { SynthesisDock } from '@/components/synthesis-dock';
import { OutputPanel } from '@/features/clone/output-panel';
import { queryKeys } from '@/lib/query';
import { cloneSettingsStore } from '@/lib/store/clone-settings';
import type { Profile } from '@/lib/api/types';
import { CATEGORIES, PRESETS } from '@shared/utils/constants';
import { mergeDescribedAttrs } from '@shared/utils/voiceInstruct';
import { pickDesignSeed } from '@shared/utils/seed';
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
  const description = draft.description;
  const client = useQueryClient();
  const profiles = useProfiles();
  const [pickerOpen, setPickerOpen] = useState(false);
  const selectedVoice = useRef<HTMLButtonElement>(null);
  const designProfiles = profiles.data?.filter((profile) => profile.kind === 'design') ?? [];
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
  const change = (category: string, value: string) => {
    // A running mapping is left alone; its result is merged beneath this pick.
    setDraft((current) => pickDetail(current, category, value).draft);
    const reset = pickDetail(draft, category, value).clearedCategory;
    if (reset === null) return;
    toast.info(t('clone.vd_exclusive_cleared', { cleared: t('clone.cat_' + reset) }));
  };
  const showFeedback =
    freeform || mapper.pending || mapper.failed || !mapper.matched || mapper.unmatched.length > 0;
  const descriptionStatus = freeform
    ? t('clone.describe_freeform')
    : mapper.pending
      ? t('preferences.loading')
      : !mapper.matched
        ? t('clone.describe_no_match')
        : mapper.unmatched.length
          ? t('clone.describe_unmatched', { items: mapper.unmatched.join(', ') })
          : t('clone.describe_hint');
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
  const identityRecipe =
    Object.entries(draft.attrs)
      .filter(([key]) => key !== 'Gender')
      .map(([, value]) => value)
      .filter((value) => value && value !== 'Auto')
      .map((value) => detailLabel(t, value))
      .join(' · ') || t('clone.identity_auto');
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
          <div className="grid min-w-0 grid-cols-1 gap-3">
            <section className="space-y-2">
              <div className="rounded-panel border border-border/75 bg-card/60 p-3 transition-colors focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/10">
                <div className="flex min-h-7 items-center gap-2">
                  <DesignHeading icon={SparklesIcon} htmlFor="voice-description">
                    {t('clone.describe_label')}
                  </DesignHeading>
                  {canResetToDescription(draft) && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-xs"
                      title={t('clone.reset_to_description')}
                      aria-label={t('clone.reset_to_description')}
                      disabled={generation.isGenerating || mapper.pending}
                      onClick={() => {
                        setDraft((current) => ({ ...current, picks: {}, profileId: null }));
                        mapper.reset(description);
                      }}
                    >
                      <RotateCcwIcon />
                    </Button>
                  )}
                </div>
                <Textarea
                  id="voice-description"
                  rows={3}
                  maxLength={2000}
                  aria-describedby="voice-description-help"
                  className="mt-2 min-h-24 resize-y rounded-none border-0 bg-transparent px-0 py-1 text-sm leading-relaxed shadow-none focus-visible:ring-0 dark:bg-transparent"
                  disabled={generation.isGenerating}
                  value={description}
                  placeholder={t('clone.describe_placeholder')}
                  onChange={(event) => {
                    const value = event.target.value;
                    setDraft((current) => editVoice(current, { description: value }));
                    // Always map, even for a free-form engine, so the details stay
                    // in step for when the user switches back to OmniVoice.
                    mapper.describe(value);
                  }}
                />
              </div>
              <div className={showFeedback ? 'flex items-center gap-2' : 'sr-only'}>
                <p
                  id="voice-description-help"
                  role="status"
                  className="min-w-0 flex-1 text-xs text-muted-foreground"
                >
                  {!freeform && mapper.failed ? t('common.error') : descriptionStatus}
                </p>
                {!freeform && mapper.failed && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={() => mapper.describe(description)}
                  >
                    {t('backend.retry')}
                  </Button>
                )}
              </div>
            </section>
            <fieldset disabled={generation.isGenerating} className="min-w-0">
              <legend className="sr-only">{t('clone.cat_Gender')}</legend>
              <div className="flex gap-1 rounded-xl bg-muted/45 p-1">
                {CATEGORIES.Gender.map((value) => {
                  const Icon =
                    value === 'male' ? MarsIcon : value === 'female' ? VenusIcon : WandSparklesIcon;
                  const selected = (draft.attrs.Gender ?? 'Auto') === value;
                  const label = detailLabel(t, value);
                  return (
                    <Button
                      key={value}
                      type="button"
                      size="sm"
                      title={label}
                      variant={selected ? 'secondary' : 'ghost'}
                      className="min-w-0 flex-1 gap-1 px-1 text-xs text-muted-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm"
                      aria-pressed={selected}
                      onClick={() => change('Gender', value)}
                    >
                      <Icon aria-hidden="true" className="size-3.5 text-primary" />
                      <span className="truncate first-letter:uppercase">{label}</span>
                    </Button>
                  );
                })}
              </div>
            </fieldset>
            <div className="min-w-0">
              <DesignDisclosure
                icon={SlidersHorizontalIcon}
                title={t('clone.details')}
                meta={identityRecipe}
                className="border-0 bg-transparent shadow-none"
              >
                <div className="space-y-4">
                  {Object.entries(CATEGORIES)
                    .filter(([key]) => key !== 'Gender')
                    .map(([category, values]) => (
                      <fieldset
                        key={category}
                        disabled={generation.isGenerating}
                        className="space-y-1.5"
                      >
                        <legend className="mb-1.5 text-xs font-medium text-muted-foreground">
                          {t('clone.cat_' + category)}
                        </legend>
                        <div className="flex flex-wrap gap-1">
                          {values.map((value) => (
                            <Button
                              key={value}
                              size="xs"
                              variant={draft.attrs[category] === value ? 'secondary' : 'ghost'}
                              aria-pressed={draft.attrs[category] === value}
                              className="font-normal aria-pressed:font-medium"
                              onClick={() => change(category, value)}
                            >
                              {detailLabel(t, value)}
                            </Button>
                          ))}
                        </div>
                      </fieldset>
                    ))}
                  <div className="flex items-center gap-2">
                    <span className="text-xs text-muted-foreground">{t('clone.seed_label')}</span>
                    <Input
                      className="min-w-0"
                      type="number"
                      min={0}
                      max={2147483647}
                      aria-label={t('clone.seed_label')}
                      disabled={generation.isGenerating}
                      value={draft.seed}
                      onChange={(event) => {
                        const seed = Number(event.target.value);
                        if (Number.isInteger(seed) && seed >= 0 && seed <= 2147483647)
                          setDraft((current) => editVoice(current, { seed }));
                      }}
                    />
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      disabled={generation.isGenerating}
                      aria-label={t('clone.seed_reroll')}
                      title={t('clone.seed_reroll')}
                      onClick={() =>
                        setDraft((current) =>
                          editVoice(current, { seed: pickDesignSeed(false, null) }),
                        )
                      }
                    >
                      <ShuffleIcon />
                    </Button>
                  </div>
                </div>
              </DesignDisclosure>
            </div>
            <form
              className="space-y-2"
              onSubmit={(event) => {
                event.preventDefault();
                void save();
              }}
            >
              <div className="flex items-center gap-2">
                <Input
                  className="min-w-0 flex-1"
                  value={name}
                  disabled={saving}
                  onChange={(event) => setName(event.target.value)}
                  aria-label={t('clone.profile_name')}
                  placeholder={`${t('clone.profile_name')}…`}
                />
                <DisabledReason
                  className="shrink-0"
                  reason={firstReason([
                    [generation.isGenerating, t('disabledReason.generating')],
                    [!name.trim(), t('disabledReason.name_required')],
                  ])}
                >
                  {(describedBy) => (
                    <Button
                      type="submit"
                      size="sm"
                      variant={name.trim() ? 'default' : 'secondary'}
                      aria-label={t(saving ? 'common.saving' : 'clone.save_as_profile')}
                      title={t(saving ? 'common.saving' : 'clone.save_as_profile')}
                      aria-busy={saving}
                      disabled={!name.trim() || saving || mapper.pending || generation.isGenerating}
                      aria-describedby={describedBy}
                    >
                      {saving ? <Spinner aria-hidden="true" /> : <SaveIcon />}
                      {t('clone.save')}
                    </Button>
                  )}
                </DisabledReason>
              </div>
              {saveError && (
                <p role="alert" className="text-xs text-destructive">
                  {t('clone.save_failed', { message: saveError })}
                </p>
              )}
            </form>
          </div>
        </SecondarySidebar>
        <section className="flex min-w-0 flex-1 flex-col">
          <div className="mx-auto flex min-h-0 w-full max-w-4xl flex-1 flex-col studio-scrollbar gap-3 overflow-y-auto px-3 pt-4 pb-4 @lg:px-6">
            <div className="flex min-w-0 shrink-0 items-center justify-between gap-2">
              <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
                <PopoverTrigger
                  render={
                    <Button variant="ghost" className="h-10 min-w-0 justify-start gap-2 px-1.5" />
                  }
                  disabled={generation.isGenerating || designProfiles.length === 0}
                  aria-description={t('cloneFlow.change_voice')}
                >
                  {activeProfile ? (
                    <ProfileAvatar name={activeProfile.name} imageUrl={activeProfile.image_url} />
                  ) : (
                    <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/12 text-primary ring-1 ring-foreground/15">
                      <WandSparklesIcon className="size-4" />
                    </span>
                  )}
                  <span className="sr-only">{t('clone.voice_kicker')}</span>
                  <span className="max-w-60 truncate font-semibold">
                    {activeProfile?.name ?? t('nav.design')}
                  </span>
                  {designProfiles.length > 0 && (
                    <ChevronDownIcon className="text-muted-foreground" />
                  )}
                </PopoverTrigger>
                <PopoverContent
                  initialFocus={selectedVoice}
                  aria-label={t('clone.saved_profiles')}
                  className="studio-scrollbar max-h-[min(22rem,var(--available-height))] w-72 max-w-[90vw] overflow-y-auto bg-popover! p-2"
                >
                  <div className="space-y-0.5">
                    {designProfiles.map((profile) => (
                      <div key={profile.id} className="flex items-center gap-1">
                        <Button
                          className="min-w-0 flex-1 justify-start truncate font-normal"
                          ref={
                            activeProfile?.id === profile.id ||
                            (!activeProfile && profile === designProfiles[0])
                              ? selectedVoice
                              : undefined
                          }
                          variant={activeProfile?.id === profile.id ? 'secondary' : 'ghost'}
                          size="sm"
                          aria-pressed={activeProfile?.id === profile.id}
                          disabled={generation.isGenerating}
                          onClick={() => {
                            setPickerOpen(false);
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
                        >
                          {profile.name}
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          aria-label={t('paneActions.edit') + ': ' + profile.name}
                          onClick={() => {
                            setPickerOpen(false);
                            setEditingId(profile.id);
                          }}
                        >
                          <PencilIcon />
                        </Button>
                        <AudioPreviewButton
                          src={profileAudioUrl(profile.id, profile.audio_url)}
                          source={'design-profile-' + profile.id}
                          activity={!profile.ref_audio_path ? 'synthesis' : undefined}
                          disabled={!profile.ref_audio_path && Boolean(generation.designBlocker)}
                          disabledLabel={
                            generation.designBlocker === 'design'
                              ? t('designWorkspace.engine_cannot_design', {
                                  engine: activeEngine?.display_name ?? '',
                                })
                              : t('engines.none_ready_title')
                          }
                          onReady={
                            !profile.ref_audio_path
                              ? () =>
                                  void client.invalidateQueries({
                                    queryKey: queryKeys.profiles,
                                  })
                              : undefined
                          }
                        />
                      </div>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>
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
