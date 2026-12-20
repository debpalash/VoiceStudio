import type { Dispatch, SetStateAction } from 'react';
import { useTranslation } from 'react-i18next';
import {
  MarsIcon,
  VenusIcon,
  WandSparklesIcon,
  SparklesIcon,
  RotateCcwIcon,
  SlidersHorizontalIcon,
  ShuffleIcon,
  SaveIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Spinner } from '@/components/ui/spinner';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { CATEGORIES } from '@shared/utils/constants';
import { pickDesignSeed } from '@shared/utils/seed';
import { detailLabel } from './detail-labels';
import { DesignDisclosure, DesignHeading } from './design-section';
import { canResetToDescription, editVoice, pickDetail, type DesignDraft } from './design-draft';
import type { useDescription } from './use-description';

export function DesignControls({
  draft,
  setDraft,
  mapper,
  freeform,
  isGenerating,
  name,
  setName,
  saving,
  save,
  saveError,
}: {
  draft: DesignDraft;
  setDraft: Dispatch<SetStateAction<DesignDraft>>;
  mapper: ReturnType<typeof useDescription>;
  freeform: boolean;
  isGenerating: boolean;
  name: string;
  setName: (name: string) => void;
  saving: boolean;
  save: () => Promise<void>;
  saveError: string | null;
}) {
  const { t } = useTranslation();
  const description = draft.description;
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
  const identityRecipe =
    Object.entries(draft.attrs)
      .filter(([key]) => key !== 'Gender')
      .map(([, value]) => value)
      .filter((value) => value && value !== 'Auto')
      .map((value) => detailLabel(t, value))
      .join(' · ') || t('clone.identity_auto');
  return (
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
                disabled={isGenerating || mapper.pending}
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
            disabled={isGenerating}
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
      <fieldset disabled={isGenerating} className="min-w-0">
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
                <fieldset key={category} disabled={isGenerating} className="space-y-1.5">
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
                disabled={isGenerating}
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
                disabled={isGenerating}
                aria-label={t('clone.seed_reroll')}
                title={t('clone.seed_reroll')}
                onClick={() =>
                  setDraft((current) => editVoice(current, { seed: pickDesignSeed(false, null) }))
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
              [isGenerating, t('disabledReason.generating')],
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
                disabled={!name.trim() || saving || mapper.pending || isGenerating}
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
  );
}
