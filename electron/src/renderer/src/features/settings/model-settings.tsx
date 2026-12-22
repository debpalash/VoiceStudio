import { ChevronRightIcon, CpuIcon } from 'lucide-react';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { useModelCatalogue } from './model-catalogue-query';
import { ModelSearch } from './model-list/model-search';
import { matchesQuery, normalizeQuery, modelSearchText, sortByRank } from './model-list/linking';
import { FamilyRow } from './model-list/family-row';
import { modelFamilyItem } from './model-list/model-line';
import { useModelOps } from './model-list/model-ops';
import { ShortcutSettings } from './shortcut-settings';
import { RefinementSettings } from './refinement-settings';
import { DictationCleanupSettings } from './dictation-cleanup-settings';
import { WordReplacementsSettings } from './word-replacements-settings';
import { LlmSkills } from './llm-skills';
import { LlmProviders } from './llm-providers';
import { TranslationSettings } from './translation-settings';
import { MirrorSettings } from './mirror-settings';
import { PerformanceModelPacks } from './model-library';
import { familyIcons, modelFamilies, type ModelFamily } from './model-family';
import { SettingsSection } from './settings-layout';
import { VoicePreviewsSettings } from './voice-previews-settings';
import { AsrOpenAiCompatSettings } from './asr-openai-compat-settings';
import { AecSettings } from './aec-settings';
import { SystemAudioSettings } from './system-audio-settings';
import { CompactOverlaySettings } from './compact-overlay-settings';
import { DiarisationSettings } from './model-list/diarisation-list';
import { DictationList } from './model-list/dictation-list';
import { EngineFamilyList } from './model-list/engine-family-list';

export { DiarisationSettings };

function FamilyIndex() {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const catalogue = useModelCatalogue();
  const ops = useModelOps();
  const needle = normalizeQuery(query);
  const matches = needle
    ? sortByRank(
        (catalogue.data?.models ?? [])
          .filter((model) =>
            matchesQuery(
              [
                ...modelSearchText(model),
                ...modelFamilies
                  .filter(
                    (family) =>
                      model.families?.includes(family) ||
                      model.role.toLowerCase() === family ||
                      (family === 'dictation' && model.dictation_id),
                  )
                  .map((family) => t('engineSidebar.' + family)),
              ],
              needle,
            ),
          )
          .map((model) => modelFamilyItem({ model, ops, summary: model.repo_id })),
      )
    : [];
  return (
    <>
      <SettingsSection icon={CpuIcon} title={t('modelSettings.models')}>
        <div className="p-3">
          <ModelSearch value={query} onChange={setQuery} />
        </div>
        {needle ? (
          <div className="divide-y divide-border/50">
            {catalogue.isError ? (
              <div role="alert" className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                {t('modelSettings.failed')}
                <Button size="sm" variant="outline" onClick={() => void catalogue.refetch()}>
                  {t('backend.retry')}
                </Button>
              </div>
            ) : !catalogue.data ? (
              <p role="status" className="p-4 text-sm">
                {t('common.loading')}
              </p>
            ) : matches.length ? (
              matches.map((item) => <FamilyRow key={item.key} item={item} />)
            ) : (
              <p role="status" className="p-4 text-center text-sm text-muted-foreground">
                {t('preferences.no_matches')}
              </p>
            )}
          </div>
        ) : (
          <div className="grid gap-2 p-3 @md:grid-cols-2 @3xl:grid-cols-3">
            {modelFamilies.map((family) => {
              const Icon = familyIcons[family];
              return (
                <Link
                  key={family}
                  to="/settings/models/$family"
                  params={{ family }}
                  className="group flex min-w-0 items-center gap-2.5 rounded-xl border border-border/50 bg-muted/20 p-3 text-sm font-medium transition-colors hover:border-primary/30 hover:bg-primary/5 focus-visible:outline-ring"
                >
                  <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary">
                    <Icon aria-hidden="true" className="size-4" />
                  </span>
                  <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{t('engineSidebar.' + family)}</span>
                  <ChevronRightIcon
                    aria-hidden="true"
                    className="size-3.5 shrink-0 text-muted-foreground group-hover:text-primary rtl:rotate-180"
                  />
                </Link>
              );
            })}
          </div>
        )}
      </SettingsSection>
      <div hidden={Boolean(needle)} className="space-y-1">
        <PerformanceModelPacks />
        <VoicePreviewsSettings />
        <MirrorSettings />
      </div>
      {ops.confirmDialog}
    </>
  );
}

/**
 * Settings -> Models. Each family page is ONE list: every engine (and any
 * model no engine claims) with its install and select actions on the row.
 */
export function ModelSettings({ family }: { family?: ModelFamily }) {
  switch (family) {
    case undefined:
      return <FamilyIndex />;
    case 'llm':
      return (
        <>
          <LlmProviders />
          <LlmSkills />
        </>
      );
    case 'translation':
      return <TranslationSettings />;
    case 'diarisation':
      return <DiarisationSettings />;
    case 'dictation':
      return (
        <>
          <DictationList />
          <ShortcutSettings />
          <CompactOverlaySettings />
          <DictationCleanupSettings />
          <WordReplacementsSettings />
          <RefinementSettings />
          <AecSettings />
          <SystemAudioSettings />
        </>
      );
    case 'asr':
      return (
        <>
          <EngineFamilyList family="asr" />
          <WordReplacementsSettings />
          <AsrOpenAiCompatSettings />
        </>
      );
    case 'tts':
      return <EngineFamilyList family="tts" />;
  }
}
