import { useTranslation } from 'react-i18next';
import { Link } from '@tanstack/react-router';
import {
  GaugeIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  RotateCcwIcon,
  Settings2Icon,
  TriangleAlertIcon,
  WandSparklesIcon,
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
import { cn } from '@/lib/utils';
import { dialectLabel, dialectMatchesLang, dialectOptionsFor } from '@shared/api/dialects';
import { DubFieldRow } from './dub-section';
import { DubInspectorSection } from './dub-inspector';
import { DubInfoTip } from './dub-info-tip';
import {
  setDubMultiTargets,
  setDubQuality,
  setDubTarget,
  setDubTranslationOptions,
  type DubSession,
} from './dub-session';
import { DubTranslationToggles } from './dub-translation-toggles';

// Targets include translate-and-speak-only languages (Kabyle, Uyghur).
const targetOptions = TRANSLATION_TARGET_LABELS;
// #3143: Brazilian and European Portuguese are separate target choices; each
// maps to the "Portuguese" track plus its dialect.
const targetChoices = withVariantChoices(targetOptions);
const DEFAULT_DIALECT = '__default__';
const SEGMENTS = 'grid gap-1 rounded-lg bg-muted/30 p-1';
const SEGMENT = 'h-auto min-h-8 min-w-0 whitespace-normal px-2 py-1.5 text-center leading-tight';

/** "NLLB-200 (Local, Heavy)" → ["NLLB-200", "Local, Heavy"]: a name, and details to show small. */
export function splitEngineName(name: string): [string, string | undefined] {
  const match = /^(.+?)\s*\((.+)\)$/.exec(name);
  return match ? [match[1], match[2]] : [name, undefined];
}

export interface DubTranslationPanelProps {
  session: DubSession;
  locked: boolean;
  provider?: TranslationEngine;
  agentLabel?: string;
  agentAvailable: boolean;
  engineQuality: Exclude<DubSession['quality'], 'agent'>;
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
  agentLabel,
  agentAvailable,
  engineQuality,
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
  const agentDescription = agentLabel
    ? t('dub.agent_cli_desc', { agent: agentLabel })
    : t('dub.agent_quality_desc');
  const engineName = provider?.display_name || t('engineSidebar.translation');
  const [engineShort, engineDetail] = splitEngineName(engineName);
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
              className="shrink-0 text-xs text-muted-foreground @max-[24rem]/inspector:self-start"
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
      {/* Every option stays in view: an inspector sheet, not an accordion. */}
      <div className="space-y-3">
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
              <SelectTrigger aria-label={t('dub.dialect_label')} className="max-w-[60%]">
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
        <div className="space-y-2 border-t border-border/40 pt-2">
          <p className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
            <LanguagesIcon className="size-3.5" aria-hidden="true" />
            {t('about.translator')}
            {agent && <DubInfoTip text={agentDescription} />}
          </p>
          <div
            role="group"
            aria-label={t('about.translator')}
            className={cn(SEGMENTS, 'grid-cols-2')}
          >
            <Button
              size="sm"
              variant={agent ? 'secondary' : 'ghost'}
              aria-pressed={agent}
              disabled={locked || !agentAvailable}
              className={SEGMENT}
              title={`${t('dub.translate_with_agent')} · ${agentDescription}`}
              onClick={() => setDubQuality('agent')}
            >
              <WandSparklesIcon className="shrink-0" />
              {t('dub.translator_agent')}
            </Button>
            <Button
              size="sm"
              variant={!agent ? 'secondary' : 'ghost'}
              aria-pressed={!agent}
              disabled={locked || !provider}
              className={SEGMENT}
              title={engineName}
              aria-label={engineName}
              onClick={() => setDubQuality(engineQuality)}
            >
              <LanguagesIcon className="shrink-0" />
              {/* "NLLB-200 (Local, Heavy)": the name, its details small beneath. */}
              <span className="flex min-w-0 flex-col leading-tight">
                <span className="truncate">{engineShort}</span>
                {engineDetail && (
                  <span className="truncate text-[10px] font-normal text-muted-foreground">
                    {engineDetail}
                  </span>
                )}
              </span>
            </Button>
          </div>
        </div>
        {agent ? (
          <div className="space-y-2 border-t border-border/40 pt-2">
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
              rows={3}
              maxLength={5000}
              value={session.translationInstructions || ''}
              disabled={locked}
              onChange={(event) =>
                setDubTranslationOptions({ translationInstructions: event.target.value })
              }
              className="w-full resize-y rounded-lg border border-input bg-background/40 px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
            />
            <span id="dub-translation-instructions-help" className="sr-only">
              {t('dubStyle.help')}
            </span>
          </div>
        ) : (
          <div className="space-y-2 border-t border-border/40 pt-2">
            <p className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
              <GaugeIcon className="size-3.5" aria-hidden="true" />
              {t('settings.translate_quality')}
              <DubInfoTip text={t('settings.translate_quality_desc')} />
            </p>
            <div
              role="group"
              aria-label={t('settings.translate_quality')}
              aria-describedby="dub-translate-quality-help"
              className={cn(SEGMENTS, 'grid-cols-3')}
            >
              {(['fast', 'autofit', 'cinematic'] as const).map((quality) => (
                <Button
                  key={quality}
                  size="sm"
                  variant={session.quality === quality ? 'secondary' : 'ghost'}
                  aria-pressed={session.quality === quality}
                  disabled={locked}
                  className={SEGMENT}
                  onClick={() => setDubQuality(quality)}
                >
                  {t('settings.translate_' + quality)}
                </Button>
              ))}
            </div>
            <span id="dub-translate-quality-help" className="sr-only">
              {t('settings.translate_quality_desc')}
            </span>
            <DubTranslationToggles session={session} locked={locked} provider={provider} />
          </div>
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
        <Link
          to="/settings/models/$family"
          params={{ family: 'translation' }}
          className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground hover:text-foreground"
        >
          <Settings2Icon className="size-3.5 shrink-0" />
          <span className="truncate" title={engineName}>
            {engineName}
            {provider ? ` · ${t('modelMaintenance.' + provider.category)}` : ''}
          </span>
        </Link>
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
