import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from '@tanstack/react-router';
import {
  LanguagesIcon,
  LoaderCircleIcon,
  RotateCcwIcon,
  TriangleAlertIcon,
  XIcon,
} from 'lucide-react';
import { PipelineFailure } from '@/components/pipeline-failure';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { LanguagePicker } from '@/features/clone/language-picker';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import { describeError } from '@/lib/api/client';
import {
  LANGUAGE_VARIANTS,
  hasVariantChoices,
  languageTagName,
  variantChoice,
  withVariantChoices,
} from '@/lib/language-variants';
import { TRANSLATION_TARGET_LABELS, translationTargetCode } from '@/lib/translation-targets';
import { dialectLabel, dialectMatchesLang, dialectOptionsFor } from '@shared/api/dialects';
import { DubFieldRow } from './dub-section';
import { DubInspectorSection } from './dub-inspector';
import { DubInfoTip } from './dub-info-tip';
import { DubMore } from './dub-more';
import {
  setDubMultiTargets,
  setDubTarget,
  setDubTranslationOptions,
  type DubSession,
} from './dub-session';

// Targets include translate-and-speak-only languages (Kabyle, Uyghur).
const targetOptions = TRANSLATION_TARGET_LABELS;
// #3143: Brazilian and European Portuguese are separate target choices; each
// maps to the "Portuguese" track plus its dialect.
const targetChoices = withVariantChoices(targetOptions);
const DEFAULT_DIALECT = '__default__';

/** "NLLB-200 (Local, Heavy)" → ["NLLB-200", "Local, Heavy"]: a name, and details to show small. */
export function splitEngineName(name: string): [string, string | undefined] {
  const match = /^(.+?)\s*\((.+)\)$/.exec(name);
  return match ? [match[1], match[2]] : [name, undefined];
}

export interface DubTranslationPanelProps {
  session: DubSession;
  locked: boolean;
  provider?: TranslationEngine;
  /** The merge-into-sentences row, folded with the other translation options. */
  script?: ReactNode;
  argos: {
    error: unknown;
    missing: Array<{ source_lang: string; target_lang: string }>;
    installing: boolean;
    retry: () => void;
    install: () => void;
  };
}

export function DubTranslationPanel({
  session,
  locked,
  provider,
  script,
  argos,
}: DubTranslationPanelProps) {
  const { t, i18n } = useTranslation();
  const target = session.target;
  const code = translationTargetCode(target);
  const extra = (session.multiTargets || []).filter((item) => item.code !== code);
  const addable = targetOptions.filter(
    (language) => language !== target && !extra.some((item) => item.lang === language),
  );
  const dialects = code && !hasVariantChoices(code) ? dialectOptionsFor(code) : [];
  const agent = session.quality === 'agent';
  return (
    <DubInspectorSection title={t('dub.target_language')}>
      <div className="space-y-2">
        {/* A narrow inspector stacks the pickers so the language name is not cut off. */}
        <div className="flex min-w-0 items-center gap-1.5 @max-[24rem]/inspector:flex-col @max-[24rem]/inspector:items-stretch">
          <LanguagePicker
            ariaLabel={t('dub.target_language')}
            value={hasVariantChoices(target) ? variantChoice(target, session.dialect) : target}
            onValueChange={(choice) => {
              const variant = LANGUAGE_VARIANTS[choice];
              const language = variant?.base ?? choice;
              const selectedCode = translationTargetCode(language);
              setDubTarget(language, selectedCode);
              if (variant) setDubTranslationOptions({ dialect: variant.dialect });
              else if (!dialectMatchesLang(session.dialect, selectedCode))
                setDubTranslationOptions({ dialect: undefined });
              if (selectedCode)
                setDubMultiTargets(
                  (session.multiTargets || []).filter((item) => item.code !== selectedCode),
                );
            }}
            options={targetChoices}
            disabled={locked}
            className="min-w-0 flex-1 border border-border/50 bg-background/40"
          />
          {addable.length > 0 && (
            <LanguagePicker
              ariaLabel={t('dub.manage_languages')}
              value={t('dub.add_language')}
              options={addable}
              recentsScope="dub"
              disabled={locked}
              className="shrink-0 border border-border/50 bg-background/40 text-xs @max-[24rem]/inspector:self-start"
              onValueChange={(language) => {
                const itemCode = translationTargetCode(language);
                if (itemCode) setDubMultiTargets([...extra, { lang: language, code: itemCode }]);
              }}
            />
          )}
        </div>
        {extra.length > 0 && (
          <ul className="flex flex-wrap gap-1.5" aria-label={t('dub.manage_languages')}>
            {extra.map((item) => (
              <li
                key={item.code}
                className="inline-flex h-7 max-w-full items-center gap-1 rounded-full bg-primary/10 pl-2.5 pr-0.5 text-xs font-medium text-primary"
              >
                <span className="truncate">{item.lang}</span>
                <button
                  type="button"
                  disabled={locked}
                  aria-label={`${t('common.delete')} ${item.lang}`}
                  className="flex size-6 shrink-0 items-center justify-center rounded-full hover:bg-primary/15 focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                  onClick={() =>
                    setDubMultiTargets(extra.filter((other) => other.code !== item.code))
                  }
                >
                  <XIcon className="size-3" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {/* The language is the choice; how it is translated folds under Advanced. */}
      <div className="space-y-3">
        {(dialects.length > 0 || agent || script) && (
          <DubMore
            // A project opened later decides again whether its options are in use.
            key={session.jobId}
            open={Boolean(
              session.dialect ||
              session.translationInstructions?.trim() ||
              session.narration?.enabled ||
              session.narrationWanted,
            )}
          >
            {dialects.length > 0 && (
              <DubFieldRow label={t('dub.dialect_label')} hint={t('dub.dialect_title')}>
                <Select
                  items={[
                    { value: DEFAULT_DIALECT, label: t('dub.dialect_default') },
                    ...dialects.map((dialect) => ({
                      value: dialect,
                      label: dialectLabel(dialect, i18n.language),
                    })),
                  ]}
                  value={
                    session.dialect && dialects.includes(session.dialect)
                      ? session.dialect
                      : DEFAULT_DIALECT
                  }
                  disabled={locked}
                  onValueChange={(value) =>
                    setDubTranslationOptions({
                      dialect: !value || value === DEFAULT_DIALECT ? undefined : String(value),
                    })
                  }
                >
                  <SelectTrigger
                    aria-label={t('dub.dialect_label')}
                    // The same quiet outline as the language picker above it.
                    className="max-w-[60%] border-border/50 bg-background/40 dark:bg-background/40"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={DEFAULT_DIALECT}>{t('dub.dialect_default')}</SelectItem>
                    {dialects.map((dialect) => (
                      <SelectItem key={dialect} value={dialect}>
                        {dialectLabel(dialect, i18n.language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </DubFieldRow>
            )}
            {agent && (
              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5">
                  <label htmlFor="dub-translation-instructions" className="text-xs font-medium">
                    {t('dubStyle.label')}
                  </label>
                  <DubInfoTip text={t('dubStyle.help')} />
                </div>
                <textarea
                  dir="auto"
                  id="dub-translation-instructions"
                  aria-describedby="dub-translation-instructions-help"
                  // One line until there is something in it; it grows with the text.
                  rows={1}
                  maxLength={5000}
                  value={session.translationInstructions || ''}
                  disabled={locked}
                  onChange={(event) =>
                    setDubTranslationOptions({ translationInstructions: event.target.value })
                  }
                  className="max-h-40 min-h-9 w-full resize-y rounded-lg border border-input bg-background/40 px-3 py-2 text-sm outline-none [field-sizing:content] focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                />
                <span id="dub-translation-instructions-help" className="sr-only">
                  {t('dubStyle.help')}
                </span>
              </div>
            )}
            {script}
          </DubMore>
        )}
        {session.translationFallback && (
          <div role="status" className="flex min-w-0 items-start gap-1.5 text-xs text-warning">
            <TriangleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 break-words">{t('dub_workflow.cinematic_no_llm')}</span>
            <Link
              to="/settings/models/$family"
              params={{ family: 'llm' }}
              className="shrink-0 underline underline-offset-2"
            >
              {t('engineSidebar.llm')}
            </Link>
          </div>
        )}
        {/* #2752: the engine could not honour the chosen dialect. Without
          this the pick looked applied and the output looked simply wrong. */}
        {session.dialectIgnored && (
          <div role="status" className="flex min-w-0 items-start gap-1.5 text-xs text-warning">
            <TriangleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            {(() => {
              const note = session.dialectUsed
                ? t('dub_workflow.dialect_used', {
                    variant: languageTagName(session.dialectUsed, i18n.language),
                  })
                : t('dub_workflow.dialect_not_applied');
              return <span className="min-w-0 break-words">{note}</span>;
            })()}
            <Link
              to="/settings/models/$family"
              params={{ family: 'llm' }}
              className="shrink-0 underline underline-offset-2"
            >
              {t('engineSidebar.llm')}
            </Link>
          </div>
        )}
        {provider?.id === 'argos' && Boolean(argos.error) && (
          <PipelineFailure
            className="text-xs"
            fallback={describeError(argos.error)}
            action={
              <Button size="xs" variant="ghost" onClick={argos.retry}>
                <RotateCcwIcon />
                {t('backend.retry')}
              </Button>
            }
          />
        )}
        {provider?.id === 'argos' && argos.missing.length > 0 && (
          <PipelineFailure
            className="text-xs"
            fallback={`${t('modelMaintenance.install')} · ${provider.display_name} · ${argos.missing
              .map((pair) => `${pair.source_lang} → ${pair.target_lang}`)
              .join(', ')}`}
            action={
              <Button
                size="xs"
                variant="outline"
                disabled={argos.installing}
                onClick={argos.install}
              >
                {argos.installing ? (
                  <LoaderCircleIcon className="animate-spin" />
                ) : (
                  <LanguagesIcon />
                )}
                {t(argos.installing ? 'common.loading' : 'modelMaintenance.install')}
              </Button>
            }
          />
        )}
        {provider && !(provider.ready ?? provider.installed) && (
          <PipelineFailure
            className="text-xs"
            fallback={provider.availability_reason || t('modelSettings.unavailable')}
          />
        )}
      </div>
    </DubInspectorSection>
  );
}
